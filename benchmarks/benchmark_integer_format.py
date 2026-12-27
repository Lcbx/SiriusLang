#!/usr/bin/env python3
"""Compare runtime-only changes using identical compiler objects and inputs."""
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
from benchmark_static_literals import PROFILE, STATIC, static_profile
from benchmark_computed_strings import source_hashes
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import BENCHMARKS, BOOTSTRAP, RUNTIME, RUNTIME_C, SOURCE


def microbenchmark(cc, runtimes, repeats):
    driver = BENCHMARKS / 'computed_strings/integer-format/driver.c'
    report = {'schema': 1, 'platform': platform.platform(),
              'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'optimization': '-O2', 'repeats': repeats, 'conversions': 2000000,
              'runtime_sha256': {k: digest(v) for k, v in runtimes.items()},
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'driver_sha256': digest(driver), 'hosts': {}}
    with tempfile.TemporaryDirectory(prefix='rewrite-format-micro-') as td:
        root = Path(td)
        cases, expected = [], {}
        for abi, flags in (('heap', ()), ('pooled', STATIC)):
            report['hosts'][abi] = {}
            common = [cc, *C_FLAGS, '-O2', *flags, '-I', RUNTIME]
            host = root / 'driver.o'
            run([*common, '-c', driver, '-o', host])
            for name, runtime in runtimes.items():
                obj = root / 'runtime.o'
                binary = executable_path(root / f'{abi}-{name}')
                run([*common, '-c', runtime, '-o', obj])
                run([cc, host, obj, *link_flags(cc), '-o', binary])
                results = {workload: {'seconds': []} for workload in ('small', 'wide')}
                report['hosts'][abi][name] = results
                for workload, stats in results.items():
                    # Warm up and establish reference output before timing.
                    result = run([binary, workload])
                    if result.stderr or result.stdout != expected.setdefault(workload, result.stdout):
                        raise ValueError(f'checksum mismatch: {abi}/{name}/{workload}')
                    stats['checksum'] = result.stdout.decode().strip()
                    cases.append((binary, workload, stats))
        for rep in range(repeats):
            for binary, workload, stats in (cases if rep % 2 == 0 else reversed(cases)):
                start = perf_counter()
                result = run([binary, workload])
                elapsed = perf_counter() - start
                if result.stderr or result.stdout != expected[workload]:
                    raise ValueError(f'checksum mismatch: {binary}/{workload}')
                stats['seconds'].append(elapsed)
        for abi, variants in report['hosts'].items():
            for name, results in variants.items():
                for workload, stats in results.items():
                    stats['median_seconds'] = statistics.median(stats['seconds'])
                    print(f'{abi}/{name}/{workload}: {stats["median_seconds"]:.4f}s', flush=True)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline-runtime', type=Path, required=True)
    p.add_argument('--cc')
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--json', type=Path, required=True)
    p.add_argument('--micro-only', action='store_true', help='time two million real conversions per workload instead of compiling Sirius')
    args = p.parse_args()
    if args.repeats < 1:
        p.error('positive repeats required')
    cc = require_cc(args.cc)
    runtimes = {'baseline': args.baseline_runtime.resolve(), 'candidate': RUNTIME_C}
    if args.micro_only:
        report = microbenchmark(cc, runtimes, args.repeats)
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        return
    seed = BuildCache(cc).rewrite_seed()
    policies = {'dense': '--compile-modules', 'reuse': '--compile-modules-reuse-slots'}
    report = {'schema': 1, 'platform': platform.platform(),
              'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'optimization': '-O2', 'repeats': args.repeats,
              'bootstrap_sha256': digest(BOOTSTRAP), 'workload': source_hashes(SOURCE),
              'runtime_sha256': {k: digest(v) for k, v in runtimes.items()},
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'references': {}, 'hosts': {}}
    with tempfile.TemporaryDirectory(prefix='rewrite-runtime-format-') as td:
        root = Path(td)
        output = root / 'out.c'
        for policy, flag in policies.items():
            run([seed, flag, SOURCE, 'main', output])
            report['references'][policy] = digest(output)
        if report['references']['dense'] != report['bootstrap_sha256']:
            raise ValueError('ordinary compiler fixed point differs from committed bootstrap')

        def invoke(binary, policy):
            output.unlink(missing_ok=True)
            start = perf_counter()
            result = run([binary, policies[policy], SOURCE, 'main', output])
            elapsed = perf_counter() - start
            if result.stdout or digest(output) != report['references'][policy]:
                raise ValueError(f'output mismatch: {binary} {policy}')
            return result.stderr, elapsed

        cases = []
        for abi, flags in (('heap', ()), ('pooled', STATIC)):
            generated = BOOTSTRAP
            if flags:
                generated = root / 'pooled.c'
                run([seed, '--static-literals', '--compile-modules', SOURCE, 'main', generated])
            # Both runtime variants link the exact same generated object. No LTO.
            host = root / f'{abi}-host.o'
            common = [cc, *C_FLAGS, '-O2', *flags, '-I', RUNTIME]
            extra = ['-Wno-unused-function'] if 'clang' in Path(cc).name else []
            run([*common, *extra, '-c', generated, '-o', host])
            report['hosts'][abi] = {'generated_sha256': digest(generated), 'variants': {}}
            for name, runtime in runtimes.items():
                results = {policy: {'seconds': []} for policy in policies}
                report['hosts'][abi]['variants'][name] = results
                for profile in (True, False):
                    obj = root / 'runtime.o'
                    binary = executable_path(root / f'{abi}-{name}-{int(profile)}')
                    run([*common, *(PROFILE if profile else ()), '-c', runtime, '-o', obj])
                    run([cc, host, obj, *link_flags(cc), '-o', binary])
                    for policy in policies:
                        if profile:
                            stderr, _ = invoke(binary, policy)
                            counts, peak = static_profile(stderr)
                            results[policy].update(ownership=counts, peak_live_buffers=peak)
                        else:
                            results[policy]['binary_bytes'] = binary.stat().st_size
                            cases.append((binary, policy, results[policy]))
                print(f'Built and profiled {abi}/{name}', flush=True)
            variants = report['hosts'][abi]['variants']
            for policy in policies:
                for field in ('ownership', 'peak_live_buffers'):
                    if variants['baseline'][policy][field] != variants['candidate'][policy][field]:
                        raise ValueError(f'changed {field}: {abi}/{policy}')
        # Alternate order to limit drift; hash outputs outside the timed interval.
        for rep in range(args.repeats):
            for binary, policy, result in (cases if rep % 2 == 0 else reversed(cases)):
                stderr, elapsed = invoke(binary, policy)
                if stderr:
                    raise ValueError(f'unexpected timing diagnostic: {stderr!r}')
                result['seconds'].append(elapsed)
        for abi, host in report['hosts'].items():
            for name, results in host['variants'].items():
                for policy, result in results.items():
                    result['median_seconds'] = statistics.median(result['seconds'])
                    print(f'{abi}/{name}/{policy}: {result["median_seconds"]:.4f}s', flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
