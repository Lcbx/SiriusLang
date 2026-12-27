#!/usr/bin/env python3
"""Measure C kernel candidates over actual runtime AoS and ordinary typed array columns.

This does not measure Sirius loop lowering. Setup, allocation, column extraction,
and correctness checks are excluded from the kernel CPU time.
"""
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import digest, run
from build_support import require_cc, link_flags
from project_paths import ROOT, executable_path
from rewrite_paths import RUNTIME, RUNTIME_C


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=100)
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--native', action='store_true', help='use local ISA (-march=native)')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or args.passes < 1 or args.repeats < 1:
        p.error('invalid size, passes or repeats')
    cc = require_cc(args.cc)
    version = run([cc, '--version']).stdout.decode().splitlines()[0]
    clang = 'clang' in version.lower()
    # The supported toolchains are Clang and GCC. Keep scalar/vector settings
    # confined to the kernel translation unit; the driver/runtime are identical.
    disable = ['-fno-vectorize', '-fno-slp-vectorize'] if clang else ['-fno-tree-vectorize', '-fno-tree-slp-vectorize']
    remarks = ['-Rpass=loop-vectorize'] if clang else ['-fopt-info-vec-optimized']
    source = ROOT / 'benchmarks/numerics'
    kernel = source / 'soa_kernels.c'
    driver = source / 'soa_kernel_driver.c'
    common = [cc, '-std=c11', '-O2', '-I', RUNTIME]
    isa = ['-march=native'] if args.native else []
    report = dict(schema=1, cc=version, platform=platform.platform(), native=args.native,
                  size=args.size, passes=args.passes, repeats=args.repeats,
                  kernel_sha256=digest(kernel), driver_sha256=digest(driver), header_sha256=digest(source / 'soa_kernels.h'),
                  runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), variants=[])
    with tempfile.TemporaryDirectory(prefix='soa-kernels-') as td:
        root = Path(td)
        variants = []
        for name, flags in [('scalar', disable), ('auto', remarks)]:
            obj = root / f'{name}.o'
            output = run([*common, *isa, *flags, '-c', kernel, '-o', obj])
            binary = executable_path(root / name)
            run([*common, *isa, driver, RUNTIME_C, obj, *link_flags(cc), '-o', binary])
            row = dict(mode=name, flags=flags+isa, vectorization_remarks=output.stderr.decode().replace(str(ROOT) + '/', ''), layouts={})
            report['variants'].append(row)
            variants.append((binary, row))
        checksum = None
        for i in range(args.repeats):
            for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                result = run([binary, str(args.size), str(args.passes), str(i % 2)])
                assert not result.stderr, result.stderr
                for line in result.stdout.decode().splitlines():
                    layout, add, dot, check = line.split()
                    if checksum is None:
                        checksum = check
                    assert check == checksum
                    samples = row['layouts'].setdefault(layout, dict(add=[], dot=[]))
                    samples['add'].append(float(add))
                    samples['dot'].append(float(dot))
        for _, row in variants:
            for layout, samples in row['layouts'].items():
                for operation in ('add', 'dot'):
                    samples[operation + '_median'] = statistics.median(samples[operation])
                print(row['mode'], layout, samples['add_median'], samples['dot_median'])
    report['checksum'] = checksum
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
