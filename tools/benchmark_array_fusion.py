#!/usr/bin/env python3
"""Measure fused and unfused execution of identical numerical-array source/C."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter
from benchmark_rewrite_escape import digest, run
from benchmark_rewrite_memory import MEMORY, checked_profile
from benchmark_rewrite_static_literals import PROFILE
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C
from soa_scalar_reference import scalar_reference, exclusion_counts


def signed(v):
    return ((v + 2**63) % 2**64) - 2**63


def program(n, passes, singleton, region=None, cell='i64', fma=False):
    three, one, two = ('3.0', '1.0', '2.0') if cell == 'f64' else ('3', '1', '2')
    b = f'[{two}]' if singleton else f'build({n}, 2)'
    value = 'f64(base + i)' if cell == 'f64' else 'base + i'
    row = 'f64(i + 1)' if cell == 'f64' else 'i + 1'
    builder = f'''def build(n: i64, base: i64) -> Array[{cell}]
\tvar a = Array[{cell}]()
\tfor i in 0..n
\t\ta = a.append({value})
\treturn a
'''
    expression = f'fma(a, {three}, b) - {one}' if fma else f'a * {three} + b - {one}'
    column_expression = expression.replace('a,', 'a.mass,') if fma else expression.replace('a *', 'a.mass *')
    if region == 'soa':
        return f'''rec Particle(mass: {cell}, id: i64)
{builder}def build_rows(n: i64) -> SoA[Particle]
\tvar rows = SoA[Particle]()
\tfor i in 0..n
\t\trows = rows.append(Particle({row}, i))
\treturn rows
def main() -> i64
\tvar a = build_rows({n})
\tlet b = {b}
\tlet snapshot = a
\tfor pass in 0..{passes}
\t\ta.mass = {column_expression}
\tprint(a.mass[!0])
\tprint(a.mass[!-1])
\tprint(snapshot.mass[!-1])
\treturn 0
'''
    if region == 'record':
        return f'''rec Columns(mass: Array[{cell}], id: Array[i64])
{builder}def main() -> i64
	var a = Columns(build({n}, 1), [42])
	let b = {b}
	let snapshot = a
	for pass in 0..{passes}
		a.mass = {column_expression}
	print(a.mass[!0])
	print(a.mass[!-1])
	print(snapshot.mass[!-1])
	return 0
'''
    helper = '' if region == 'array' else f'def step(a: Array[{cell}], b: Array[{cell}]) -> Array[{cell}]\n\treturn {expression}\n'
    expression = expression if region == 'array' else 'step(a, b)'
    return f'''{builder}{helper}def main() -> i64
\tvar a = build({n}, 1)
\tlet b = {b}
\tlet snapshot = a
\tfor pass in 0..{passes}
\t\ta = {expression}
\tprint(a[!0])
\tprint(a[!-1])
\tprint(snapshot[!-1])
\treturn 0
'''


def expected(n, passes, singleton, cell='i64', fma=False):
    if cell == 'f64':
        first, last = 1.0, float(n)
        def step(value, addend):
            if fma:
                return float(Fraction(value) * 3 + Fraction(addend)) - 1.0
            return (value * 3.0 + addend) - 1.0
        for _ in range(passes):
            first = step(first, 2.0)
            last = step(last, 2.0 if singleton else float(n+1))
        return ''.join(format(x, '.17g')+'\n' for x in (first,last,float(n))).encode()
    first, last = 1, n
    for _ in range(passes):
        first = signed(first*3+1)
        last = signed(last*3+(1 if singleton else n))
    return f'{first}\n{last}\n{n}\n'.encode()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--cell', choices=('i64','f64'), default='i64')
    p.add_argument('--fma', action='store_true', help='use explicit fma followed by subtraction (f64 only)')
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--native', action='store_true')
    p.add_argument('--region', choices=('array', 'soa', 'record'), help='inline the expression in an array or aggregate-field update loop')
    p.add_argument('--compiler', type=Path, help='use an existing current compiler')
    p.add_argument('--baseline-compiler', type=Path, help='optional preceding compiler without region outlining')
    p.add_argument('--compare-reuse', action='store_true', help='also measure fused kernels forced to allocate a fresh result')
    p.add_argument('--previous-fused-compiler', type=Path, help='optional preceding compiler with fusion but without reuse')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if not 1 <= args.size <= 2**26 or not 1 <= args.passes <= 127 or args.repeats < 1:
        p.error('invalid dimensions')
    if args.fma and args.cell != 'f64':
        p.error('--fma requires --cell f64')
    if args.fma and (args.previous_fused_compiler or args.baseline_compiler):
        p.error('older compilers do not support explicit fma')
    cc = require_cc(args.cc)
    version = run([cc,'--version']).stdout.decode().splitlines()[0]
    clang = 'clang' in version.lower()
    disable = ['-fno-vectorize','-fno-slp-vectorize'] if clang else ['-fno-tree-vectorize','-fno-tree-slp-vectorize']
    remarks = ['-Rpass=loop-vectorize'] if clang else ['-fopt-info-vec-optimized']
    isa = ['-march=native'] if args.native else []
    common = [cc,'-std=c11','-O2',*isa,'-I',RUNTIME]
    if args.cell == 'f64':
        common.append('-ffp-contract=off')
    compiler = args.compiler.resolve() if args.compiler else BuildCache(cc).rewrite_compiler()
    if args.baseline_compiler and not args.region and args.cell == 'i64':
        p.error('--baseline-compiler requires --region')
    report = dict(schema=1, cc=version, platform=platform.platform(), native=args.native,
                  size=args.size, passes=args.passes, repeats=args.repeats, region=args.region, cell=args.cell, fma=args.fma,
                  baseline_compiler_sha256=digest(args.baseline_compiler) if args.baseline_compiler else None,
                  previous_fused_compiler_sha256=digest(args.previous_fused_compiler) if args.previous_fused_compiler else None,
                  compare_reuse=args.compare_reuse,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='array-fusion-') as td:
        root = Path(td)
        for singleton in (False, True):
            workload = 'singleton' if singleton else 'equal-length'
            source, generated = root/'workload.sirius', root/'workload.c'
            source.write_text(program(args.size, args.passes, singleton, args.region, args.cell, args.fma), encoding='utf-8')
            run([compiler,source,generated])
            assert exclusion_counts(generated.read_text())['excluded_fused_kernels'] == 1
            assert scalar_reference(generated.read_text())[1] == (2 if args.region in ('soa', 'record') and args.cell == 'i64' else 1)
            wanted = expected(args.size,args.passes,singleton,args.cell,args.fma)
            variants = []
            configurations = [('unfused-auto',generated,['-DSIRIUS_ARRAY_UNFUSED_REFERENCE',*remarks]),
                              ('fused-scalar',generated,disable),('fused-auto',generated,remarks)]
            if args.compare_reuse:
                configurations.append(('fused-fresh',generated,['-DSIRIUS_ARRAY_FRESH_RESULT',*remarks]))
                if args.region in ('soa', 'record') and args.cell == 'i64':
                    configurations.append(('column-retain', generated, ['-DSIRIUS_COLUMN_RETAIN_REFERENCE', *remarks]))
            if args.previous_fused_compiler:
                previous = root/'previous-fused.c'
                run([args.previous_fused_compiler.resolve(),source,previous])
                assert exclusion_counts(previous.read_text())['excluded_fused_kernels'] == 1
                scalar_reference(previous.read_text())
                configurations.insert(0, ('previous-fused',previous,remarks))
            if args.baseline_compiler:
                baseline = root/'baseline.c'
                run([args.baseline_compiler.resolve(),source,baseline])
                assert scalar_reference(baseline.read_text())[1] == 0
                configurations.insert(0, ('previous-unoutlined',baseline,remarks))
            for name, code, flags in configurations:
                binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
                compiled = run([*common,*flags,code,RUNTIME_C,*link_flags(cc),'-o',binary])
                run([*common,*flags,*PROFILE,*MEMORY,code,RUNTIME_C,*link_flags(cc),'-o',profile])
                measured = run([profile])
                assert normalize_newlines(measured.stdout) == wanted, measured.stdout
                row = dict(workload=workload,variant=name,flags=flags+isa+(['-ffp-contract=off'] if args.cell == 'f64' else []),source_sha256=digest(source),
                           generated_sha256=digest(code),vectorization_remarks=compiled.stderr.decode().replace(str(root)+'/', ''),
                           seconds=[],**checked_profile(measured.stderr))
                variants.append((binary,row))
                report['rows'].append(row)
            for i in range(args.repeats):
                offset = i % len(variants)
                for binary,row in variants[offset:]+variants[:offset]:
                    start = perf_counter()
                    result = run([binary])
                    row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(result.stdout) == wanted and not result.stderr, result
            for _,row in variants:
                row['median_seconds']=statistics.median(row['seconds'])
                print(workload,row['variant'],row['median_seconds'],row['memory']['peak'],row['ownership']['i64_new' if args.cell == 'i64' else 'array_new'],flush=True)
    args.json.parent.mkdir(parents=True,exist_ok=True)
    args.json.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    main()
