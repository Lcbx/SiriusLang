#!/usr/bin/env python3
"""Compare explicit row operations and column scans against ordinary Array."""
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter

from benchmark_rewrite_escape import digest, run
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def program(size, passes, soa, workload):
    collection = 'SoA[Row]' if soa else 'Array[Row]'
    access = 'a.mass[!i]' if soa else 'a[!i].mass'
    bounds = '0..len(a)'
    if workload == 'optional-row-scan':
        # Two valid traversals (negative and nonnegative indices), then misses.
        bounds = '-len(a)..2 * len(a)'
        loop = '\t\tlet row = a[?i] or Row(0, 0, 0)\n\t\tresult += row.x + row.mass + row.z'
    elif workload == 'row-scan':
        loop = '\t\tlet row = a[!i]\n\t\tresult += row.x + row.mass + row.z'
    else:
        loop = f'\t\tresult += {access}'
    main = ('\tprint(len(a))' if workload == 'build' else
            f'\tvar result = 0\n\tfor j in 0..{passes}\n\t\tresult += scan(a)\n\tprint(result)')
    return f'''rec Row(x: i64, mass: i64, z: i64)
def build(n: i64) -> {collection}
	var a = {collection}()
	for i in 0..n
		a = a.append(Row(i, i, 2 * i))
	return a
def scan(a: {collection}) -> i64
	var result = 0
	for i in {bounds}
{loop}
	return result
def main() -> i64
	let a = build({size})
{main}
	return 0
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--include-optional', action='store_true', help='also measure optional row reads with negative, positive and missing indices')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or not 1 <= args.passes <= 127 or args.repeats < 1:
        p.error('invalid benchmark dimensions')
    cc = require_cc(args.cc)
    compiler = args.compiler.resolve() if args.compiler else BuildCache(cc).rewrite_compiler()
    common = [cc, '-std=c11', '-O2', '-I', RUNTIME, '-DSIRIUS_EXPERIMENTAL_SOA']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), size=args.size, passes=args.passes, repeats=args.repeats,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='explicit-soa-') as td:
        root = Path(td)
        runtime = root / 'runtime.o'
        run([*common, '-c', RUNTIME_C, '-o', runtime])
        workloads = ('build', 'row-scan', 'column-scan')
        if args.include_optional:
            workloads += ('optional-row-scan',)
        for workload in workloads:
            total = args.size * (args.size - 1) // 2
            wanted = args.size if workload == 'build' else args.passes * total * ({'row-scan': 4, 'optional-row-scan': 8}.get(workload, 1))
            variants = []
            for soa in (False, True):
                name = 'soa' if soa else 'aos'
                source, generated = root / f'{name}.sirius', root / f'{name}.c'
                source.write_text(program(args.size, args.passes, soa, workload), encoding='utf-8')
                run([compiler, source, generated])
                text = generated.read_text()
                if workload != 'build':
                    assert text.count('/* S_SOA_SUM_KERNEL */') == int(soa and workload == 'column-scan')
                binary = executable_path(root / name)
                result = run([*common, generated, runtime, *link_flags(cc), '-o', binary])
                row = dict(workload=workload, layout=name, source_sha256=digest(source),
                           generated_sha256=digest(generated), seconds=[])
                report['rows'].append(row)
                variants.append((binary, row))
            for i in range(args.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary])
                    row['seconds'].append(perf_counter() - start)
                    assert result.stdout.replace(b'\r\n', b'\n') == f'{wanted}\n'.encode() and not result.stderr
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(workload, row['layout'], row['median_seconds'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
