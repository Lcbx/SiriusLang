#!/usr/bin/env python3
"""Matched explicit SoA append benchmarks with independent ownership profiles."""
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
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path, normalize_newlines
from rewrite_paths import RUNTIME, RUNTIME_C


def program(n, managed, shared, nested=False):
    fields = 'a: i64, b: string, c: Array[i64]' if managed else 'a: i64, b: i64, c: i64'
    row = 'Row(i, str(i), [i])' if managed else 'Row(i, i, 2 * i)'
    # Keep one snapshot across the second half (or none). The nested
    # variant measures complete enclosing-record ownership reconstruction.
    declarations = ('rec Inner(rows: SoA[Row], tag: string)\n'
                    'rec State(inner: Inner, history: Array[i64], flag: bool)\n') if nested else ''
    owner = 'state' if nested else 'a'
    value = 'state.inner.rows' if nested else 'a'
    saved = 'saved.inner.rows' if nested else 'saved'
    initial = 'State(Inner(SoA[Row](), str(42)), [9], true)' if nested else 'SoA[Row]()'
    snapshot = f'\tlet saved = {owner}\n' if shared else ''
    verify = f'\tprint(len({saved}))\n\tprint({saved}[!-1].a)\n' if shared else ''
    if nested:
        verify += '\tprint(state.inner.tag)\n\tprint(state.history[!0])\n\tprint(state.flag)\n'
    return f'''rec Row({fields})
{declarations}def main() -> i64
	var {owner} = {initial}
	for i in 0..{n}
		{value} = {value}.append({row})
{snapshot}	for i in {n}..{2*n}
		{value} = {value}.append({row})
	print(len({value}))
	print({value}[!-1].a)
{verify}	return 0
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--reference', type=Path, required=True)
    p.add_argument('--nested', action='store_true', help='append within two enclosing records')
    p.add_argument('--size', type=int, default=262147, help='rows per half')
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.size < 1 or args.repeats < 1:
        p.error('positive size and repeats required')
    cc = require_cc(args.cc)
    current = args.compiler.resolve() if args.compiler else BuildCache(cc).rewrite_compiler()
    compilers = [('reference', args.reference.resolve()), ('current', current)]
    common = [cc, '-std=c11', '-O2', '-I', RUNTIME]
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  size=args.size, repeats=args.repeats, nested=args.nested, runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'),
                  compilers={name: digest(path) for name, path in compilers}, rows=[])
    with tempfile.TemporaryDirectory(prefix='soa-append-') as td:
        root = Path(td)
        variants = []
        for managed in (False, True):
            for shared in (False, True):
                label = f'{"managed" if managed else "numeric"}-{"shared" if shared else "unique"}'
                source = root/f'{label}.sirius'
                source.write_text(program(args.size, managed, shared, args.nested))
                n = args.size
                expected = f'{2*n}\n{2*n-1}\n' + (f'{n}\n{n-1}\n' if shared else '')
                if args.nested:
                    expected += '42\n9\ntrue\n'
                for name, compiler in compilers:
                    generated = root/f'{label}-{name}.c'
                    run([compiler, source, generated])
                    binary = executable_path(root/f'{label}-{name}')
                    profile = executable_path(root/f'{label}-{name}-profile')
                    for exe, defs in ((binary, []), (profile, [*PROFILE, *MEMORY])):
                        run([*common, *defs, generated, RUNTIME_C, *link_flags(cc), '-o', exe])
                    result = run([profile])
                    assert normalize_newlines(result.stdout) == expected.encode()
                    row = dict(workload=label, compiler=name, source_sha256=digest(source),
                               generated_sha256=digest(generated), seconds=[], **checked_profile(result.stderr))
                    report['rows'].append(row)
                    variants.append((binary, row, expected.encode()))
        for j in range(args.repeats):
            for binary, row, expected in (variants if j % 2 == 0 else variants[::-1]):
                start = perf_counter()
                r = run([binary])
                row['seconds'].append(perf_counter() - start)
                assert normalize_newlines(r.stdout) == expected and not r.stderr
        for _, row, _ in variants:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(row['workload'], row['compiler'], row['median_seconds'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
