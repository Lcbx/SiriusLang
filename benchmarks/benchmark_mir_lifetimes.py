#!/usr/bin/env python3
"""Compare backing-memory profiles of two generated compiler hosts on one graph.

The hosts must use the same heap-string runtime ABI. No site instrumentation
or audit frame initialization is used. Keep the workload fixed across hosts.
"""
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
from benchmark_empty_arrays import LAZY
from benchmark_computed_strings import source_hashes
from build_support import C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import RUNTIME, RUNTIME_C

POLICIES = {
    'dense': '--compile-modules',
    'reuse': '--compile-modules-reuse-slots',
    'conservative': '--compile-modules-conservative-ownership',
    'scope': '--compile-modules-scope-drops',
    'combined': '--compile-modules-combined-drops',
    'combined-reuse': '--compile-modules-combined-reuse',
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--before', required=True, type=Path)
    p.add_argument('--after', required=True, type=Path)
    p.add_argument('--source', required=True, type=Path, help='unchanged source graph rooted at main')
    p.add_argument('--cc')
    p.add_argument('--runtime-c', type=Path, default=RUNTIME_C,
                   help='shared runtime source for both hosts (for isolated experiments)')
    p.add_argument('--optimization', choices=('0', '2'), default='2')
    p.add_argument('--repeats', type=int, default=5, help='ordinary timing repeats; zero for profiles only')
    p.add_argument('--policy', choices=POLICIES, action='append',
                   help='requested C policy; repeat to compare multiple (default: dense and reuse)')
    p.add_argument('--lazy', action='store_true')
    p.add_argument('--json', required=True, type=Path)
    args = p.parse_args()
    if args.repeats < 0:
        p.error('repeats must not be negative')
    policies = tuple(dict.fromkeys(args.policy or ('dense', 'reuse')))
    cc = require_cc(args.cc)
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), optimization=args.optimization,
                  lazy=args.lazy, repeats=args.repeats, source=source_hashes(args.source),
                  runtime_sha256=digest(args.runtime_c),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'),
                  hosts={name: digest(path) for name, path in (('before', args.before), ('after', args.after))},
                  references={}, rows=[])
    with tempfile.TemporaryDirectory(prefix='rewrite-mir-lifetimes-') as td:
        root = Path(td)
        common = [cc, *C_FLAGS, '-O' + args.optimization, '-I', RUNTIME]
        if 'clang' in Path(cc).name:
            common += ['-Wno-unused-function']
        flags = LAZY if args.lazy else ()
        runtime_objects = {}
        for profile in (True, False) if args.repeats else (True,):
            obj = root / f'runtime-{int(profile)}.o'
            run([*common, *flags, *(PROFILE + MEMORY if profile else ()), '-c', args.runtime_c, '-o', obj])
            runtime_objects[profile] = obj
        output = root / 'output.c'
        timed = []

        def invoke(binary, policy, profile):
            output.unlink(missing_ok=True)
            start = perf_counter()
            result = run([binary, POLICIES[policy], args.source, 'main', output])
            elapsed = perf_counter() - start
            sha = digest(output)
            reference = report['references'].setdefault(policy, sha)
            if result.stdout or sha != reference or (not profile and result.stderr):
                raise ValueError(f'output mismatch: {binary}/{policy}')
            return result.stderr, elapsed

        for name, host in (('before', args.before), ('after', args.after)):
            obj = root / f'{name}.o'
            run([*common, '-c', host, '-o', obj])
            rows = {policy: dict(host=name, policy=policy, seconds=[]) for policy in policies}
            report['rows'].extend(rows.values())
            for profile, runtime in runtime_objects.items():
                binary = executable_path(root / f'{name}-{int(profile)}')
                run([cc, obj, runtime, *link_flags(cc), '-o', binary])
                for policy, row in rows.items():
                    stderr, _ = invoke(binary, policy, profile)
                    if profile:
                        first = checked_profile(stderr)
                        second, _ = invoke(binary, policy, True)
                        if checked_profile(second) != first:
                            raise ValueError(f'nondeterministic profile: {name}/{policy}')
                        row.update(first)
                        print(f'{name}/{policy}: {row["memory"]["peak"]:,} peak bytes', flush=True)
                    else:
                        timed.append((binary, policy, row))
        for rep in range(args.repeats):
            for binary, policy, row in (timed if rep % 2 == 0 else reversed(timed)):
                _, elapsed = invoke(binary, policy, False)
                row['seconds'].append(elapsed)
        for row in report['rows']:
            if row['seconds']:
                row['median_seconds'] = statistics.median(row['seconds'])
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
