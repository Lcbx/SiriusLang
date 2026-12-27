#!/usr/bin/env python3
"""Compare standalone FMA to an equivalent named C scalar map (no fusion)."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_array_fusion import program
from benchmark_escape import digest, run
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--native', action='store_true')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or not 1 <= args.passes <= 127 or args.repeats < 1:
        p.error('invalid dimensions')
    cc = require_cc(args.cc)
    compiler = args.compiler.resolve() if args.compiler else BuildCache(cc).rewrite_compiler()
    flags = ['-std=c11', '-O2', '-ffp-contract=off'] + (['-march=native'] if args.native else [])
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), flags=flags, size=args.size, passes=args.passes,
                  repeats=args.repeats, compiler_sha256=digest(compiler),
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='scalar-map-') as td:
        root = Path(td)
        for singleton in (False, True):
            workload = 'singleton' if singleton else 'equal-length'
            base = program(args.size, args.passes, singleton, cell='f64', fma=True).replace('fma(a, 3.0, b) - 1.0', 'fma(a, 3.0, b)')
            first, last = 1.0, float(args.size)
            for _ in range(args.passes):
                first = float(Fraction(first) * 3 + 2)
                last = float(Fraction(last) * 3 + (2 if singleton else args.size+1))
            wanted = ''.join(format(x, '.17g')+'\n' for x in (first, last, float(args.size))).encode()
            variants = []
            for name in ('intrinsic', 'foreign-map'):
                source, generated = root/(name+'.sirius'), root/(name+'.c')
                text = base
                if name == 'foreign-map':
                    text = '''inline C """
    #include <math.h>
    static double multiply_add(double a, double b, double c) { return fma(a, b, c); }
"""
extern C def multiply_add(a: f64, b: f64, c: f64) -> f64
''' + base.replace('fma(a, 3.0, b)', 'map_intrinsic(multiply_add, a, 3.0, b)')
                source.write_text(text)
                run([compiler, source, generated])
                binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
                common = [cc, *flags, '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc)]
                run([*common, '-o', binary])
                run([*common, *PROFILE, *MEMORY, '-o', profile])
                measured = run([profile])
                assert normalize_newlines(measured.stdout) == wanted, measured.stdout
                row = dict(workload=workload, variant=name, source_sha256=digest(source),
                           generated_sha256=digest(generated), seconds=[], **checked_profile(measured.stderr))
                variants.append((binary, row))
                report['rows'].append(row)
            for i in range(args.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary])
                    row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(result.stdout) == wanted and not result.stderr
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(workload, row['variant'], row['median_seconds'], row['memory']['peak'], row['ownership']['array_new'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
