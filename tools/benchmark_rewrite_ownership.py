#!/usr/bin/env python3
"""Measure native accumulation before/after ownership changes (not compiler time)."""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc, register_compiler, run_command
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BENCHMARKS, ENTRY, MODULES, RUNTIME, RUNTIME_C

CASES = ('array_i64', 'array_record', 'dict_i64', 'dict_record',
         'array_shared', 'dict_shared', 'aggregate')
KINDS = ('i64', 'array', 'dict', 'string')
FIELDS = {'alloc_calls', 'realloc_calls'} | {
    f'{kind}_{field}' for kind in KINDS for field in ('new', 'retain', 'release', 'free')
} | {f'{kind}_{field}' for kind in KINDS[:-1] for field in ('clone', 'copied', 'grow')}

SOA_FIELDS = {f'soa_{field}' for field in ('new', 'retain', 'release', 'free', 'clone', 'copied', 'copied_bytes', 'grow')}

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, timeout):
    result = run_command([str(x) for x in command], capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{command}: exit {result.returncode}\n{result.stderr.decode(errors="replace")}')
    return result


def check_output(result, n):
    expected = f'{n * (n - 1) // 2}\n'.encode()
    if normalize_newlines(result.stdout) != expected:
        raise RuntimeError(f'wrong checksum for n={n}: {result.stdout!r}, expected {expected!r}')


def parse_profile(stderr):
    prefix = b'S_OWNERSHIP_PROFILE '
    lines = stderr.splitlines()
    if len(lines) != 1 or not lines[0].startswith(prefix):
        raise RuntimeError(f'expected exactly one ownership profile: {stderr!r}')
    pairs = [part.split('=', 1) for part in lines[0][len(prefix):].decode().split()]
    counts = {name: int(value) for name, value in pairs}
    if set(counts) not in (FIELDS, FIELDS | SOA_FIELDS) or len(pairs) != len(counts) or min(counts.values()) < 0:
        raise RuntimeError(f'invalid profile fields: {counts}')
    for kind in (*KINDS, *(('soa',) if SOA_FIELDS <= counts.keys() else ())):
        if counts[f'{kind}_new'] != counts[f'{kind}_free'] or (
            counts[f'{kind}_new'] + counts[f'{kind}_retain'] != counts[f'{kind}_release']
        ):
            raise RuntimeError(f'unbalanced {kind} lifetime totals: {counts}')
    return counts


def require_counter_match(report, baseline):
    """Conservative elaboration must preserve every measured lifetime counter."""
    for key in ('schema', 'runtime_sha256', 'runtime_header_sha256'):
        if report[key] != baseline[key]:
            raise RuntimeError(f'incompatible counter baseline: {key}')
    expected = {(row['case'], row['n']): row for row in baseline['rows']}
    for row in report['rows']:
        key = (row['case'], row['n'])
        previous = expected.get(key)
        if previous is None or previous['fixture_sha256'] != row['fixture_sha256']:
            raise RuntimeError(f'missing or changed baseline fixture: {key}')
        if previous['counts'] != row['counts']:
            differences = {name: (previous['counts'].get(name), value)
                           for name, value in row['counts'].items()
                           if previous['counts'].get(name) != value}
            raise RuntimeError(f'ownership counters changed for {key}: {differences}')
    print(f'PASS exact baseline counters: {len(report["rows"])} configurations', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sizes', nargs='+', type=int, default=[512, 1024, 2048])
    parser.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--audit-size', type=int, default=16, help='0 disables separate small ARC run')
    parser.add_argument('--optimization', choices=['0', '2', '3'], default='2')
    parser.add_argument('--cc', help='C11 compiler path (default project selection)')
    parser.add_argument('--ownership', choices=['default', 'conservative', 'scope-drops', 'combined-drops', 'combined-reuse'], default='default',
                        help='ownership policy for generated programs')
    parser.add_argument('--compiler', type=Path, help='existing rewrite compiler (default seed-built R1)')
    parser.add_argument('--timeout', type=float, default=120, help='per native run/translation, seconds')
    parser.add_argument('--rss', action='store_true', help='separate GNU time peak RSS run (Linux)')
    parser.add_argument('--json', type=Path, help='save metadata, exact counters and raw times')
    parser.add_argument('--expect-counters', type=Path, help='require exact counter agreement with a compatible JSON baseline')
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.repeats < 1 or args.audit_size < 0 or args.timeout <= 0:
        parser.error('positive sizes/repeats/timeout and nonnegative audit size required')
    if max(*args.sizes, args.audit_size) > 2**32:
        parser.error('size would overflow the signed checksum')
    cc = require_cc(args.cc)
    flags = tuple(f'-O{args.optimization}' if flag == '-O0' else flag for flag in C_FLAGS)
    if 'clang' in Path(cc).name:
        flags += ('-Wno-unused-function',)
    compiler = register_compiler(args.compiler.resolve()) if args.compiler else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    rss_tool = Path('/usr/bin/time')
    if args.rss and (platform.system() != 'Linux' or not rss_tool.is_file()):
        parser.error('--rss requires GNU /usr/bin/time on Linux')
    ownership_flags = {'default': [], 'conservative': ['--conservative-ownership'],
                       'scope-drops': ['--scope-drops'], 'combined-drops': ['--combined-drops'],
                       'combined-reuse': ['--combined-reuse']}[args.ownership]
    report = {'schema': 1, 'ownership': args.ownership, 'platform': platform.platform(), 'machine': platform.machine(),
              'processor': platform.processor(), 'cc': execute([cc, '--version']).stdout.splitlines()[0],
              'flags': list(flags), 'link_flags': list(link_flags(cc)),
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'repeats': args.repeats, 'audit_size': args.audit_size, 'rows': []}
    with tempfile.TemporaryDirectory(prefix='rewrite-ownership-') as td:
        root = Path(td)
        variants = {'plain': (), 'profile': ('-DSIRIUS_OWNERSHIP_PROFILE',),
                    'audit': ('-DSIRIUS_ARC_AUDIT',)}
        objects = {}
        for variant, macros in variants.items():
            if variant == 'audit' and not args.audit_size:
                continue
            obj = root / f'{variant}.o'
            execute([cc, *flags, *macros, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
            objects[variant] = obj

        def generate(fixture, n):
            source, generated = root / 'source.sirius', root / 'generated.c'
            source.write_text(fixture.read_text(encoding='utf-8') +
                              f'\ndef main() -> i64\n\tprint(benchmark({n}))\n\treturn 0\n', encoding='utf-8')
            result = run([compiler, *ownership_flags, source, generated], args.timeout)
            if result.stderr:
                raise RuntimeError(result.stderr)
            return generated

        def native(generated, variant):
            binary = executable_path(root / variant)
            execute([cc, *flags, *variants[variant], '-I', str(RUNTIME), str(generated),
                     str(objects[variant]), *link_flags(cc), '-o', str(binary)])
            return binary

        for case in args.cases:
            fixture = BENCHMARKS / 'ownership' / f'{case}.sirius'
            if args.audit_size:
                audit = native(generate(fixture, args.audit_size), 'audit')
                result = run([audit], args.timeout)
                check_output(result, args.audit_size)
                if result.stderr:
                    raise RuntimeError(f'ARC audit diagnostic: {result.stderr!r}')
            for n in args.sizes:
                generated = generate(fixture, n)
                generated_hash = digest(generated)
                plain = native(generated, 'plain')
                profiled = native(generated, 'profile')

                def checked(binary):
                    result = run([binary], args.timeout)
                    check_output(result, n)
                    return result

                counts = parse_profile(checked(profiled).stderr)
                if counts != parse_profile(checked(profiled).stderr):
                    raise RuntimeError(f'nondeterministic ownership counts: {case}, {n}')
                if checked(plain).stderr:  # untimed warmup
                    raise RuntimeError('plain build wrote stderr')
                times = []
                for _ in range(args.repeats):
                    start = time.perf_counter()
                    result = checked(plain)
                    times.append(time.perf_counter() - start)
                    if result.stderr:
                        raise RuntimeError(result.stderr)
                row = {'case': case, 'n': n, 'fixture_sha256': digest(fixture),
                       'generated_sha256': generated_hash, 'seconds': times,
                       'median_seconds': statistics.median(times), 'counts': counts}
                if args.rss:
                    rss_file = root / 'rss.txt'
                    result = run([rss_tool, '-f', '%M', '-o', rss_file, plain], args.timeout)
                    check_output(result, n)
                    if result.stderr:
                        raise RuntimeError(result.stderr)
                    row['peak_rss_kib'] = int(rss_file.read_text().strip())
                report['rows'].append(row)
                clones = sum(counts[f'{kind}_clone'] for kind in KINDS[:-1])
                copied = sum(counts[f'{kind}_copied'] for kind in KINDS[:-1])
                print(f'{case:14} n={n:5} clones={clones:6} copied={copied:10} '
                      f'alloc={counts["alloc_calls"]:10} median={row["median_seconds"] * 1000:9.3f} ms', flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if args.expect_counters:
        require_counter_match(report, json.loads(args.expect_counters.read_text(encoding='utf-8')))


if __name__ == '__main__':
    main()
