#!/usr/bin/env python3
"""Matched indexed-parent field update benchmark with ARC and memory counts."""
import argparse
import json
from pathlib import Path
import statistics
import tempfile
from time import perf_counter

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import digest, run
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE
from build_support import BuildCache, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import RUNTIME, RUNTIME_C


def program(n, shared, child_size=4):
    snapshot = '\tlet saved = s\n' if shared else ''
    verify = '\tprint(saved.groups[!0].part.values[!1])\n' if shared else ''
    values = "[1, 2, 3, 4]"
    helper = ""
    if child_size != 4:
        helper = f"def make_values() -> Array[i64]\n\tvar values = {values}\n\tfor j in 4..{child_size}\n\t\tvalues = values.append(j)\n\treturn values\n"
        values = "make_values()"
    return f'''rec Part(values: Array[i64], texts: Array[string])
rec Group(part: Part, tag: string)
rec State(groups: Array[Group])
{helper}def main() -> i64
\tvar s = State([Group(Part({values}, [str(7)]), str(8))])
{snapshot}\tfor k in 0..{n}
\t\ts.groups[!0].part.values[!1] += 1
\tprint(s.groups[!0].part.values[!1])
\tprint(s.groups[!0].part.texts[!0])
\tprint(s.groups[!0].tag)
{verify}\treturn 0
'''


def variant_program(n, shared, child_size, kind):
    if kind == 'record':
        return program(n, shared, child_size), f'{n + 2}\n7\n8\n'.encode() + (b'2\n' if shared else b'')
    snapshot = '\tlet saved = a\n' if shared else ''
    if kind == 'managed-scatter':
        text, _ = variant_program(n, shared, child_size, 'scatter')
        text = text.replace('y: i64', 'y: string').replace('Row(j, j+1)', 'Row(j, "old")').replace('Row(k, k+1)', 'Row(k, "new")')
        return text, f'{n-1}\nnew\n'.encode() + (b'1\nold\n' if shared else b'')
    if kind == 'scatter':
        verify = '\tprint(saved[!0].rows[!1].x)\n\tprint(saved[!0].rows[!1].y)\n' if shared else ''
        text = f'''rec Row(x: i64, y: i64)
rec Box(rows: SoA[Row])
def make_rows() -> SoA[Row]
	var rows = SoA[Row]()
	for j in 0..{child_size}
		rows = rows.append(Row(j, j+1))
	return rows
def main() -> i64
	var a = [Box(make_rows())]
{snapshot}	for k in 0..{n}
		a[!0].rows[!1] = Row(k, k+1)
	print(a[!0].rows[!1].x)
	print(a[!0].rows[!1].y)
{verify}	return 0
'''
        return text, f'{n-1}\n{n}\n'.encode() + (b'1\n2\n' if shared else b'')
    if kind in ('field-append', 'field-insert'):
        field = 'values' if kind == 'field-append' else 'mapping'
        value_type = 'Array[i64]' if field == 'values' else 'Dict[i64, i64]'
        text, expected = variant_program(n, shared, child_size, 'direct-' + kind.removeprefix('field-'))
        text = f'rec State(cells: Array[{value_type}])\n' + text.replace(f'var a = [{field}]', f'var a = State([{field}])').replace('a[!0]', 'a.cells[!0]').replace('saved[!0]', 'saved.cells[!0]')
        return text, expected
    if kind in ('direct-append', 'direct-insert'):
        field = 'values' if kind == 'direct-append' else 'mapping'
        text, expected = variant_program(n, shared, child_size, kind.removeprefix('direct-'))
        text = text.split('\n', 1)[1].replace(f'[Item({field})]', f'[{field}]').replace(f'[!0].{field}', '[!0]')
        return text, expected
    if kind == 'append':
        verify = '\tprint(len(saved[!0].values))\n' if shared else ''
        text = f'''rec Item(values: Array[i64])
def main() -> i64
	var values = Array[i64]()
	for j in 0..{child_size}
		values = values.append(j)
	var a = [Item(values)]
{snapshot}	for k in 0..{n}
		a[!0].values = a[!0].values.append(k)
	print(len(a[!0].values))
	print(a[!0].values[!-1])
{verify}	return 0
'''
        return text, f'{child_size+n}\n{n-1}\n'.encode() + (f'{child_size}\n'.encode() if shared else b'')
    if kind == 'insert':
        verify = '\tprint(len(saved[!0].mapping))\n' if shared else ''
        text = f'''rec Item(mapping: Dict[i64, i64])
def main() -> i64
	var mapping = Dict[i64, i64]()
	for j in 0..{child_size}
		mapping = mapping.insert(j, j+1)
	var a = [Item(mapping)]
{snapshot}	for k in {child_size}..{child_size+n}
		a[!0].mapping = a[!0].mapping.insert(k, k+1)
	print(len(a[!0].mapping))
	print(a[!0].mapping[!{child_size+n-1}])
{verify}	return 0
'''
        return text, f'{child_size+n}\n{child_size+n}\n'.encode() + (f'{child_size}\n'.encode() if shared else b'')
    if kind == 'deep':
        verify = '\tprint(saved[!0][!0][!1])\n' if shared else ''
        text = f'''def make_values() -> Array[i64]
	var values = [1, 2, 3, 4]
	for j in 4..{child_size}
		values = values.append(j)
	return values
def main() -> i64
	var a = [[make_values()]]
{snapshot}	for k in 0..{n}
		a[!0][!0][!1] += 1
	print(a[!0][!0][!1])
{verify}	return 0
'''
        return text, f'{n + 2}\n'.encode() + (b'2\n' if shared else b'')
    if kind == 'mixed':
        verify = '\tprint(saved.groups[!0].part.children[!0].values[!1])\n' if shared else ''
        text = f'''rec Child(values: Array[i64], label: string)
rec Part(children: Array[Child])
rec Group(part: Part, label: string)
rec State(groups: Array[Group])
def make_values() -> Array[i64]
	var values = [1, 2, 3, 4]
	for j in 4..{child_size}
		values = values.append(j)
	return values
def main() -> i64
	var a = State([Group(Part([Child(make_values(), str(7))]), str(8))])
{snapshot}	for k in 0..{n}
		a.groups[!0].part.children[!0].values[!1] += 1
	print(a.groups[!0].part.children[!0].values[!1])
	print(a.groups[!0].part.children[!0].label)
	print(a.groups[!0].label)
{verify}	return 0
'''
        return text, f'{n + 2}\n7\n8\n'.encode() + (b'2\n' if shared else b'')
    # Fixed-length replacement avoids measuring quadratic string growth.
    verify = '\tprint(saved[!0].names[!1])\n' if shared else ''
    text = f'''rec Item(names: Array[string])
def make_names() -> Array[string]
	var names = Array[string]()
	for j in 0..{child_size}
		names = names.append(str(j))
	return names
def main() -> i64
	var a = [Item(make_names())]
{snapshot}	for k in 0..{n}
		a[!0].names[!1] = "changed"
	print(a[!0].names[!1])
{verify}	return 0
'''
    return text, b'changed\n' + (b'1\n' if shared else b'')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', default='clang')
    parser.add_argument('--compiler', type=Path)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--size', type=int, default=1000000)
    parser.add_argument('--repeats', type=int, default=9)
    parser.add_argument('--child-size', type=int, default=4, help='number of cells in the updated inner array')
    parser.add_argument('--kind', choices=('record', 'deep', 'managed', 'mixed', 'append', 'insert', 'direct-append', 'direct-insert', 'field-append', 'field-insert', 'scatter', 'managed-scatter'), default='record')
    parser.add_argument('--json', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.size <= 2**31 or args.repeats < 1 or not 4 <= args.child_size <= 2**31:
        parser.error('positive, representable size and repeats required; child-size must be at least four')
    cc = require_cc(args.cc)
    current = args.compiler.resolve() if args.compiler else BuildCache(cc).rewrite_compiler()
    compilers = [('reference', args.reference.resolve()), ('current', current)]
    common = [cc, '-std=c11', '-O2', '-I', RUNTIME]
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  size=args.size, child_size=args.child_size, kind=args.kind, repeats=args.repeats, runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'),
                  compilers={name: digest(path) for name, path in compilers}, rows=[])
    with tempfile.TemporaryDirectory(prefix='indexed-field-updates-') as td:
        root = Path(td)
        variants = []
        for shared in (False, True):
            label = 'shared' if shared else 'unique'
            source = root / f'{label}.sirius'
            text, expected = variant_program(args.size, shared, args.child_size, args.kind)
            source.write_text(text, encoding='utf-8')
            for name, compiler in compilers:
                generated = root / f'{label}-{name}.c'
                run([compiler, source, generated])
                binary = executable_path(root / f'{label}-{name}')
                profile = executable_path(root / f'{label}-{name}-profile')
                for exe, defs in ((binary, []), (profile, [*PROFILE, *MEMORY])):
                    run([*common, *defs, generated, RUNTIME_C, *link_flags(cc), '-o', exe])
                result = run([profile])
                assert normalize_newlines(result.stdout) == expected, result
                row = dict(workload=label, compiler=name, source_sha256=digest(source),
                           generated_sha256=digest(generated), seconds=[], **checked_profile(result.stderr))
                report['rows'].append(row)
                variants.append((binary, row, expected))
        for j in range(args.repeats):
            for binary, row, expected in (variants if j % 2 == 0 else variants[::-1]):
                start = perf_counter()
                result = run([binary])
                row['seconds'].append(perf_counter() - start)
                assert normalize_newlines(result.stdout) == expected and not result.stderr, result
        for _, row, _ in variants:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(row['workload'], row['compiler'], row['median_seconds'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
