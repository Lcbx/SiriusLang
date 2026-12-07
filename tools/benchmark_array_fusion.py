#!/usr/bin/env python3
"""Measure fused and unfused execution of identical integer-array source/C."""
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
from build_support import BuildCache, require_cc, link_flags
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C
from soa_scalar_reference import scalar_reference


def signed(v):
    return ((v + 2**63) % 2**64) - 2**63


def program(n, passes, singleton):
    b = '[2]' if singleton else f'build({n}, 2)'
    return f'''def build(n: i64, base: i64) -> Array[i64]
\tvar a = Array[i64]()
\tfor i in 0..n
\t\ta = a.append(base + i)
\treturn a
def step(a: Array[i64], b: Array[i64]) -> Array[i64]
\treturn a * 3 + b - 1
def main() -> i64
\tvar a = build({n}, 1)
\tlet b = {b}
\tlet snapshot = a
\tfor pass in 0..{passes}
\t\ta = step(a, b)
\tprint(a[!0])
\tprint(a[!-1])
\tprint(snapshot[!-1])
\treturn 0
'''


def expected(n, passes, singleton):
    first, last = 1, n
    for _ in range(passes):
        first = signed(first*3+1)
        last = signed(last*3+(1 if singleton else n))
    return f'{first}\n{last}\n{n}\n'.encode()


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
        p.error('invalid dimensions')
    cc = require_cc(args.cc)
    version = run([cc,'--version']).stdout.decode().splitlines()[0]
    clang = 'clang' in version.lower()
    disable = ['-fno-vectorize','-fno-slp-vectorize'] if clang else ['-fno-tree-vectorize','-fno-tree-slp-vectorize']
    remarks = ['-Rpass=loop-vectorize'] if clang else ['-fopt-info-vec-optimized']
    isa = ['-march=native'] if args.native else []
    common = [cc,'-std=c11','-O2',*isa,'-I',RUNTIME]
    compiler = BuildCache(cc).rewrite_compiler()
    report = dict(schema=1, cc=version, platform=platform.platform(), native=args.native,
                  size=args.size, passes=args.passes, repeats=args.repeats,
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='array-fusion-') as td:
        root = Path(td)
        for singleton in (False, True):
            workload = 'singleton' if singleton else 'equal-length'
            source, generated = root/'workload.sirius', root/'workload.c'
            source.write_text(program(args.size, args.passes, singleton), encoding='utf-8')
            run([compiler,source,generated])
            assert scalar_reference(generated.read_text())[1] == 1
            wanted = expected(args.size,args.passes,singleton)
            variants = []
            for name, flags in (('unfused-auto',['-DSIRIUS_ARRAY_UNFUSED_REFERENCE',*remarks]),
                                ('fused-scalar',disable),('fused-auto',remarks)):
                binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
                compiled = run([*common,*flags,generated,RUNTIME_C,*link_flags(cc),'-o',binary])
                run([*common,*flags,*PROFILE,*MEMORY,generated,RUNTIME_C,*link_flags(cc),'-o',profile])
                measured = run([profile])
                assert normalize_newlines(measured.stdout) == wanted, measured.stdout
                row = dict(workload=workload,variant=name,flags=flags+isa,source_sha256=digest(source),
                           generated_sha256=digest(generated),vectorization_remarks=compiled.stderr.decode().replace(str(root)+'/', ''),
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
                print(workload,row['variant'],row['median_seconds'],row['memory']['peak'],row['ownership']['i64_new'],flush=True)
    args.json.parent.mkdir(parents=True,exist_ok=True)
    args.json.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    main()
