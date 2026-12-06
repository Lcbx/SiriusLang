#!/usr/bin/env python3
"""Compare grouped SoA with ordinary AoS for identical Sirius programs."""
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter

from benchmark_rewrite_escape import digest, run
from benchmark_rewrite_memory import MEMORY, checked_profile
from benchmark_rewrite_static_literals import PROFILE
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def program(n, padded, scans=8):
    fields = 'a: bool, b: i64, c: bool' if padded else 'a: i64, b: i64, c: i64'
    row = 'Row(i % 2 == 0, i, i % 3 == 0)' if padded else 'Row(i, i, -i)'
    return f'''rec Row({fields})
def build(n: i64) -> Array[Row]
	var a = Array[Row]()
	for i in 0..n
		a = a.append({row})
	return a
def sum_b(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += a[!i].b
	return result
def main() -> i64
	var a = build({n})
	let old = a
	a[!0].b += 1
	var total = 0
	for i in 0..{scans}
		total += sum_b(a) + sum_b(old)
	print(total)
	return 0
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--size', type=int, default=262144)
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--scan-passes', type=int, default=8, help='0 isolates construction and snapshot replacement')
    p.add_argument('--before-compiler', type=Path, help='also time full-row SoA from the preceding compiler, linked to the same runtime')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**28 or args.repeats < 0 or not 0 <= args.scan_passes <= 127:
        p.error('invalid size/repetitions')
    cc = require_cc(args.cc)
    compiler = BuildCache(cc).rewrite_compiler()
    common = [cc, *C_FLAGS, '-O2', '-I', RUNTIME]
    if 'clang' in Path(cc).name:
        common += ['-Wno-unused-function']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), size=args.size, repeats=args.repeats, scan_passes=args.scan_passes,
                  before_compiler_sha256=digest(args.before_compiler) if args.before_compiler else None,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), rows=[])
    expected = f'{args.scan_passes * (args.size * (args.size - 1) + 1)}\n'.encode()
    with tempfile.TemporaryDirectory(prefix='rewrite-soa-') as td:
        root = Path(td)
        for padded in (True, False):
            case = 'padded' if padded else 'words'
            source = root / 'source.sirius'
            source.write_text(program(args.size, padded, args.scan_passes), encoding='utf-8')
            variants = []
            layouts = [('aos', compiler, False), ('soa', compiler, True)]
            if args.before_compiler:
                layouts.insert(1, ('soa-before', args.before_compiler.resolve(), True))
                # Verify the ordinary emitter has not changed on this workload.
                prior = root / 'aos-before.c'
                run([args.before_compiler.resolve(), source, prior])
            for name, emitter, soa in layouts:
                flags = ['-DSIRIUS_EXPERIMENTAL_SOA'] if soa else []
                generated = root / f'{name}.c'
                run([emitter, *(['--experimental-soa'] if soa else []), source, generated])
                if args.before_compiler and not soa:
                    assert generated.read_bytes() == prior.read_bytes(), case
                profile = executable_path(root / f'{name}-profile')
                binary = executable_path(root / name)
                for path, defs in ((profile, [*PROFILE, *MEMORY]), (binary, [])):
                    run([*common, *flags, *defs, generated, RUNTIME_C, *link_flags(cc), '-o', path])
                result = run([profile])
                assert normalize_newlines(result.stdout) == expected, (case, name, result.stdout, expected)
                row = dict(case=case, layout=name, source_sha256=digest(source),
                           generated_sha256=digest(generated), seconds=[], **checked_profile(result.stderr))
                report['rows'].append(row)
                variants.append((binary, row))
                print(f'{case}/{name}: {row["memory"]["peak"]:,} peak bytes', flush=True)
            for i in range(args.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary])
                    elapsed = perf_counter() - start
                    assert normalize_newlines(result.stdout) == expected and not result.stderr
                    row['seconds'].append(elapsed)
            for _, row in variants:
                if row['seconds']:
                    row['median_seconds'] = statistics.median(row['seconds'])
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
