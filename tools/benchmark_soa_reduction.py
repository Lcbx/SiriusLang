#!/usr/bin/env python3
"""Compare emitted Sirius reduction kernels with scalar and AoS references."""
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter

from benchmark_rewrite_escape import digest, run
from benchmark_rewrite_soa import program
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--native', action='store_true')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or not 1 <= args.passes <= 127 or args.repeats < 1:
        p.error('invalid size, passes or repeats')
    cc = require_cc(args.cc)
    version = run([cc, '--version']).stdout.decode().splitlines()[0]
    clang = 'clang' in version.lower()
    disable = ['-fno-vectorize', '-fno-slp-vectorize'] if clang else ['-fno-tree-vectorize', '-fno-tree-slp-vectorize']
    remarks = ['-Rpass=loop-vectorize'] if clang else ['-fopt-info-vec-optimized']
    isa = ['-march=native'] if args.native else []
    compiler = BuildCache(cc).rewrite_compiler()
    common = [cc, '-std=c11', '-O2', *isa, '-I', RUNTIME, '-DSIRIUS_EXPERIMENTAL_SOA']
    report = dict(schema=1, cc=version, platform=platform.platform(), native=args.native,
                  size=args.size, passes=args.passes, repeats=args.repeats,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), rows=[])
    expected = f'{args.passes * (args.size * (args.size - 1) + 1)}\n'.encode()
    with tempfile.TemporaryDirectory(prefix='soa-reduction-') as td:
        root = Path(td)
        runtime = root / 'runtime.o'
        run([*common, '-c', RUNTIME_C, '-o', runtime])
        for padded in (True, False):
            source = root / 'source.sirius'
            source.write_text(program(args.size, padded, args.passes), encoding='utf-8')
            aos, soa = root / 'aos.c', root / 'soa.c'
            run([compiler, source, aos])
            run([compiler, '--experimental-soa', source, soa])
            text = soa.read_text()
            assert text.count('/* S_SOA_SUM_KERNEL */') == 1
            kernel_line = next(i for i, line in enumerate(text.splitlines(), 1) if 'i < column.length' in line)
            variants = []
            for name, generated, flags in (
                ('aos', aos, []),
                ('soa-reference', soa, ['-DSIRIUS_SOA_SCALAR_REFERENCE']),
                ('soa-kernel-scalar', soa, disable),
                ('soa-kernel-auto', soa, remarks),
            ):
                binary = executable_path(root / name)
                result = run([*common, *flags, generated, runtime, *link_flags(cc), '-o', binary])
                row = dict(case='padded' if padded else 'words', variant=name,
                           flags=flags+isa, generated_sha256=digest(generated),
                           source_sha256=digest(source), kernel_line=kernel_line,
                           vectorization_remarks=result.stderr.decode().replace(str(root) + '/', ''), seconds=[])
                report['rows'].append(row)
                variants.append((binary, row))
            for i in range(args.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary])
                    row['seconds'].append(perf_counter() - start)
                    assert result.stdout.replace(b'\r\n', b'\n') == expected and not result.stderr, result
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(row['case'], row['variant'], row['median_seconds'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
