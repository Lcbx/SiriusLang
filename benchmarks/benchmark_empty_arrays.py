#!/usr/bin/env python3
"""Compare independent empty-array allocation policies on identical C hosts."""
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
from benchmark_static_literals import PROFILE, STATIC
from benchmark_computed_strings import source_hashes
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C, SOURCE

SENTINEL = ('-DSIRIUS_EMPTY_I64_SENTINEL',)
LAZY = ('-DSIRIUS_LAZY_EMPTY_ARRAY_DATA',)
VARIANTS = {'baseline': (), 'sentinel': SENTINEL, 'lazy': LAZY, 'both': (*SENTINEL, *LAZY)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--abis', nargs='+', choices=('heap', 'pooled'), default=['heap', 'pooled'])
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1:
        p.error('positive repeats required')
    cc = require_cc(args.cc)
    seed = BuildCache(cc).rewrite_seed()
    policies = {'dense': '--compile-modules', 'reuse': '--compile-modules-reuse-slots'}
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), optimization='-O2', repeats=args.repeats,
                  bootstrap_sha256=digest(BOOTSTRAP), source=source_hashes(SOURCE),
                  runtime_sha256=digest(RUNTIME_C), references={}, rows=[])
    with tempfile.TemporaryDirectory(prefix='rewrite-empty-array-') as td:
        root = Path(td)
        output = root / 'out.c'
        for policy, flag in policies.items():
            run([seed, flag, SOURCE, 'main', output])
            report['references'][policy] = digest(output)
        if report['references']['dense'] != report['bootstrap_sha256']:
            raise ValueError('bootstrap is not a fixed point')

        def invoke(binary, policy):
            output.unlink(missing_ok=True)
            start = perf_counter()
            result = run([binary, policies[policy], SOURCE, 'main', output])
            elapsed = perf_counter() - start
            if result.stdout or digest(output) != report['references'][policy]:
                raise ValueError(f'output mismatch: {binary}/{policy}')
            return result.stderr, elapsed

        timed = []
        for abi in args.abis:
            flags = STATIC if abi == 'pooled' else ()
            generated = BOOTSTRAP
            if flags:
                generated = root / 'pooled.c'
                run([seed, '--static-literals', policies['dense'], SOURCE, 'main', generated])
            common = [cc, *C_FLAGS, '-O2', *flags, '-I', RUNTIME]
            extra = ['-Wno-unused-function'] if 'clang' in Path(cc).name else []
            host = root / 'host.o'
            run([*common, *extra, '-c', generated, '-o', host])
            for name, variant in VARIANTS.items():
                rows = {policy: dict(abi=abi, variant=name, policy=policy, seconds=[],
                                     generated_sha256=digest(generated)) for policy in policies}
                report['rows'].extend(rows.values())
                for profile in (True, False):
                    obj = root / 'runtime.o'
                    binary = executable_path(root / f'{abi}-{name}-{int(profile)}')
                    run([*common, *variant, *(PROFILE + MEMORY if profile else ()), '-c', RUNTIME_C, '-o', obj])
                    run([cc, host, obj, *link_flags(cc), '-o', binary])
                    for policy, row in rows.items():
                        stderr, _ = invoke(binary, policy)
                        if profile:
                            row.update(checked_profile(stderr))
                        else:
                            if stderr:
                                raise ValueError('unexpected timing diagnostic')
                            timed.append((binary, policy, row))
                print(f'Profiled {abi}/{name}: dense allocs={rows["dense"]["ownership"]["alloc_calls"]:,}', flush=True)
        for rep in range(args.repeats):
            for binary, policy, row in (timed if rep % 2 == 0 else reversed(timed)):
                stderr, elapsed = invoke(binary, policy)
                if stderr:
                    raise ValueError('unexpected timing diagnostic')
                row['seconds'].append(elapsed)
        for row in report['rows']:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(f'{row["abi"]}/{row["variant"]}/{row["policy"]}: {row["median_seconds"]:.4f}s', flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
