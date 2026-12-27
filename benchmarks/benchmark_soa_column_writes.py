#!/usr/bin/env python3
"""Compare row and column updates, optionally linking a matched baseline runtime."""
import argparse
import json
from pathlib import Path
import platform
import re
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
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def program(n, passes, variant):
    type_ = 'Array[Row]' if variant == 'aos-row' else 'SoA[Row]'
    access = 'a.mass[!i]' if variant == 'soa-column' else 'a[!i].mass'
    update = ('a[!i] = Row(i, i + 3 * (pass + 1), 2 * i)' if variant == 'soa-scatter'
              else f'{access} += 3')
    # Retain exactly one original snapshot and traverse a mutated copy. The
    # same checksum checks all fields, including unchanged sibling columns.
    return f'''rec Row(x: i64, mass: i64, z: i64)
def build(n: i64) -> {type_}
	var a = {type_}()
	for i in 0..n
		a = a.append(Row(i, i, 2 * i))
	return a
def main() -> i64
	var a = build({n})
	let saved = a
	for pass in 0..{passes}
		for i in 0..len(a)
			{update}
	let first = a[!0]
	let last = a[!-1]
	let old = saved[!-1]
	print(first.x + first.mass + first.z + last.x + last.mass + last.z + old.x + old.mass + old.z)
	return 0
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=8)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--include-scatter', action='store_true', help='also replace complete rows without reading the old row')
    p.add_argument('--baseline-runtime', type=Path, help='directory containing the previous C runtime')
    p.add_argument('--baseline-compiler', type=Path, help='compiler matching the baseline runtime')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or not 0 <= args.passes <= 127 or args.repeats < 1:
        p.error('invalid benchmark dimensions')
    cc = require_cc(args.cc)
    compiler = BuildCache(cc).rewrite_compiler()
    if bool(args.baseline_runtime) != bool(args.baseline_compiler):
        p.error('supply both baseline compiler and runtime')
    runtimes = [('current', RUNTIME, compiler)]
    if args.baseline_runtime:
        runtimes.insert(0, ('baseline', args.baseline_runtime.resolve(), args.baseline_compiler.resolve()))
    common = [cc, '-std=c11', '-O2']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), size=args.size, passes=args.passes, repeats=args.repeats,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), rows=[],
                  runtimes={name: {'runtime_sha256': digest(path / RUNTIME_C.name),
                                   'header_sha256': digest(path / 'sirius_rewrite_runtime.h'),
                                   'compiler_sha256': digest(binary)}
                            for name, path, binary in runtimes})
    expected = f'{8*(args.size-1)+6*args.passes}\n'.encode()
    with tempfile.TemporaryDirectory(prefix='soa-column-writes-') as td:
        root = Path(td)
        variants = []
        workloads = ('aos-row', 'soa-row', 'soa-column')
        if args.include_scatter:
            workloads += ('soa-scatter',)
        for variant in workloads:
            source = root / f'{variant}.sirius'
            source.write_text(program(args.size, args.passes, variant), encoding='utf-8')
            for name, runtime, translator in runtimes:
                generated = root / f'{variant}-{name}.c'
                run([translator, source, generated])
                text = generated.read_text()
                # A helper definition alone is not proof of selection.
                direct = re.search(r's_array_i64_write_(?:cell|proven|guarded(?:_update)?)\(&\w+\[\d+\]\.f\d+', text)
                legacy = re.search(r'^array_set_column_\d+_explicit_field_\d+\(&', text, re.M)
                scatter = re.search(r'^soa_set_R\d+\(&', text, re.M)
                if variant == 'soa-column':
                    assert (direct or legacy) and not scatter, (name, variant)
                elif variant == 'aos-row':
                    assert not (direct or legacy or scatter), (name, variant)
                else:
                    # Earlier compilers use an opaque scatter; source-lowered
                    # rows now legitimately use direct column writes too.
                    assert direct or scatter, (name, variant)
                binary = executable_path(root / (variant + '-' + name))
                profile = executable_path(root / (variant + '-' + name + '-profile'))
                for path, defs in ((binary, []), (profile, [*PROFILE, *MEMORY])):
                    run([*common, '-I', runtime, *defs, generated, runtime / RUNTIME_C.name, *link_flags(cc), '-o', path])
                result = run([profile])
                assert normalize_newlines(result.stdout) == expected, (variant, result.stdout, expected)
                row = dict(variant=variant, runtime=name, source_sha256=digest(source), generated_sha256=digest(generated),
                           seconds=[], **checked_profile(result.stderr))
                variants.append((binary, row))
                report['rows'].append(row)
        for j in range(args.repeats):
            # Rotate ordering rather than always putting one variant last.
            offset = j % len(variants)
            for binary, row in variants[offset:] + variants[:offset]:
                start = perf_counter()
                r = run([binary])
                row['seconds'].append(perf_counter() - start)
                assert normalize_newlines(r.stdout) == expected and not r.stderr
        for _, row in variants:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(row['runtime'], row['variant'], row['median_seconds'], row['memory']['peak'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')

if __name__ == '__main__':
    main()
