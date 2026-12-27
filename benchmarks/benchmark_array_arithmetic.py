#!/usr/bin/env python3
"""Compare rank-one arithmetic to a Sirius append loop and a nonvectorized kernel."""
import argparse
import json
from pathlib import Path
import platform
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


def program(n, passes, op, manual, cell="i64"):
    factor = '3.0' if cell == 'f64' else '3'
    rhs = 'b[!i]' if op == 'add' else factor
    symbol = '+' if op == 'add' else '*'
    body = (f'\tvar result = Array[{cell}]()\n\tfor i in 0..len(a)\n\t\tresult = result.append(a[!i] {symbol} {rhs})\n\treturn result' if manual
            else f'\treturn a {symbol} '+('b' if op == 'add' else factor))
    value = 'f64(base + i)' if cell == 'f64' else 'base + i'
    return f'''def build(n: i64, base: i64) -> Array[{cell}]
\tvar a = Array[{cell}]()
\tfor i in 0..n
\t\ta = a.append({value})
\treturn a
def step(a: Array[{cell}], b: Array[{cell}]) -> Array[{cell}]
{body}
def main() -> i64
\tvar a = build({n}, 1)
\tlet b = build({n}, 2)
\tlet snapshot = a
\tfor pass in 0..{passes}
\t\ta = step(a, b)
\tprint(a[!0])
\tprint(a[!-1])
\tprint(snapshot[!-1])
\treturn 0
'''


def signed(v):
    return ((v + 2**63) % 2**64) - 2**63


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--cell', choices=('i64','f64'), default='i64')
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
    if args.cell == 'f64':
        common.append('-ffp-contract=off')
    compiler = BuildCache(cc).rewrite_compiler()
    report = dict(schema=1, cc=version, platform=platform.platform(), native=args.native,
                  size=args.size, passes=args.passes, repeats=args.repeats, cell=args.cell, fp_contract_off=(args.cell == 'f64'),
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='array-arithmetic-') as td:
        root = Path(td)
        for op in ('add','mul'):
            expected = ('\n'.join(map(str, [signed(1+2*args.passes), signed(args.size+(args.size+1)*args.passes), args.size])) if op == 'add' else
                        '\n'.join(map(str, [signed(3**args.passes), signed(args.size*3**args.passes), args.size]))) + '\n'
            if args.cell == 'f64':
                first, last = 1.0, float(args.size)
                for _ in range(args.passes):
                    if op == 'add':
                        first += 2.0
                        last += args.size + 1.0
                    else:
                        first *= 3.0
                        last *= 3.0
                expected = ''.join(format(x, '.17g') + '\n' for x in (first,last,float(args.size)))
            variants = []
            for name, manual, flags in (('append-reference',True,[]),('kernel-scalar',False,disable),('kernel-auto',False,remarks)):
                source, generated = root/f'{name}.sirius', root/f'{name}.c'
                source.write_text(program(args.size,args.passes,op,manual,args.cell),encoding='utf-8')
                run([compiler,source,generated])
                assert (f's_array_{args.cell}_{op}(' in generated.read_text()) == (not manual)
                binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
                compiled = run([*common,*flags,generated,RUNTIME_C,*link_flags(cc),'-o',binary])
                run([*common,*PROFILE,*MEMORY,generated,RUNTIME_C,*link_flags(cc),'-o',profile])
                r = run([profile])
                assert normalize_newlines(r.stdout) == expected.encode(), r.stdout
                row = dict(op=op,variant=name,flags=flags+isa,source_sha256=digest(source),
                           generated_sha256=digest(generated),vectorization_remarks=compiled.stderr.decode().replace(str(root)+'/', ''),
                           seconds=[],**checked_profile(r.stderr))
                variants.append((binary,row))
                report['rows'].append(row)
            for i in range(args.repeats):
                offset = i % len(variants)
                for binary,row in variants[offset:]+variants[:offset]:
                    start = perf_counter()
                    r = run([binary])
                    row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(r.stdout) == expected.encode() and not r.stderr, r
            for _,row in variants:
                row['median_seconds']=statistics.median(row['seconds'])
                print(op,row['variant'],row['median_seconds'],row['memory']['peak'],flush=True)
    args.json.parent.mkdir(parents=True,exist_ok=True)
    args.json.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')

if __name__ == '__main__':
    main()
