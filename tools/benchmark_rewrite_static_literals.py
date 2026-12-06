#!/usr/bin/env python3
"""Measure literal pooling separately from its experimental string ABI.

All timed translations use uninstrumented binaries. A separate heap-site
probe and runtime profiles establish exact allocation/ARC differences.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import platform
import re
import statistics
import tempfile
from time import perf_counter

from benchmark_rewrite_escape import (CASES, digest, instrument, parse_counts, parse_report,
                                      run, runtime_coverage, summarize)
from benchmark_rewrite_ownership import parse_profile
from build_support import (BuildCache, compile_c, compiler_override, register_compiler,
                           require_cc)
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BENCHMARKS, SOURCE, RUNTIME, RUNTIME_C

STATIC = ('-DSIRIUS_STATIC_STRINGS',)
PROFILE = ('-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK')
# A heap-only descriptor build isolates the extra pointer and sentinel check.
VARIANTS = {'flexible-heap': (), 'descriptor-heap': STATIC, 'static-pool': STATIC}
POOL = re.compile(r'^\{S_STRING_STATIC_RC, (\d+), ".*"\},$', re.M)


def static_profile(stderr):
    lines = stderr.splitlines()
    if len(lines) != 2 or not lines[1].startswith(b'S_OWNERSHIP_PEAK live_buffers='):
        raise ValueError(f'invalid static profile: {stderr!r}')
    return parse_profile(lines[0] + b'\n'), int(lines[1].split(b'=')[1])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    p.add_argument('--size', type=int, default=1024)
    p.add_argument('--optimization', choices=['0', '2'], default='2')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--rss', action='store_true', help='separate GNU time peak RSS run for compiler (Linux)')
    p.add_argument('--json', type=Path)
    args = p.parse_args()
    if not 1 <= args.size <= 2**32 or args.repeats < 1:
        p.error('positive repeats and size in 1..2^32 required')
    if args.rss and (platform.system() != 'Linux' or not Path('/usr/bin/time').is_file()):
        p.error('--rss requires GNU /usr/bin/time on Linux')
    cc = require_cc(args.cc)
    cache = BuildCache(cc)
    compiler = register_compiler(args.compiler.resolve()) if args.compiler else compiler_override() or cache.rewrite_compiler()
    opt = ('-O' + args.optimization,)
    report = {'schema': 1, 'platform': platform.platform(), 'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'optimization': opt[0], 'repeats': args.repeats, 'rows': []}
    with tempfile.TemporaryDirectory(prefix='rewrite-static-literals-') as td:
        root = Path(td)
        for case in args.cases:
            source, output = root / 'source.sirius', root / 'out.c'
            plain, pooled, annotated, measured = (root / f'{name}.c' for name in ('plain', 'pooled', 'annotated', 'measured'))
            if case == 'compiler':
                inputs = ['--compile-modules', SOURCE, 'main']
                expected = b''
            else:
                fixture = BENCHMARKS / ('escape' if case == 'scratch' else 'ownership') / f'{case}.sirius'
                source.write_text(fixture.read_text(encoding='utf-8') +
                                  f'\n\ndef main() -> i64\n\tprint(benchmark({args.size}))\n\treturn 0\n', encoding='utf-8')
                inputs = [source]
                expected = f'{args.size * (args.size - 1) // 2}\n'.encode()
            for opts, path in [((), plain), (('--static-literals',), pooled), (('--escape-report',), annotated)]:
                if run([compiler, *opts, *inputs, path]).stderr:
                    raise ValueError('unexpected compiler diagnostic')
            annotated_code = annotated.read_text(encoding='utf-8')
            bare, sites = parse_report(annotated_code)
            if bare.encode() != normalize_newlines(plain.read_bytes()):
                raise ValueError('escape report changed ordinary C')
            code, _ = instrument(annotated_code)
            measured.write_text(code, encoding='utf-8')
            pooled_code = pooled.read_text(encoding='utf-8')
            lengths = list(map(int, POOL.findall(pooled_code)))
            literal_sites = sum(s.kind == 'string-literal' for s in sites)
            if len(re.findall(r'&s_literal_pool\[\d+\]', pooled_code)) != literal_sites:
                raise ValueError('literal pool occurrence count does not match allocation sites')
            row = {'case': case, 'n': None if case == 'compiler' else args.size,
                   'literal_sites': literal_sites, 'distinct_literals': len(lengths),
                   'literal_bytes_including_terminators': sum(n + 1 for n in lengths),
                   'ordinary_c_bytes': plain.stat().st_size, 'static_c_bytes': pooled.stat().st_size,
                   'ordinary_sha256': digest(plain), 'static_sha256': digest(pooled), 'variants': {}}
            binaries = {}
            baseline = hits = None

            def invoke(binary, target='ordinary', prefix=()):
                output.unlink(missing_ok=True)
                extra = []
                if case == 'compiler':
                    extra = [*(['--static-literals'] if target == 'static' else []), *inputs, output]
                start = perf_counter()
                result = run([*prefix, binary, *extra])
                elapsed = perf_counter() - start
                if normalize_newlines(result.stdout) != expected:
                    raise ValueError(f'{case}: wrong native output {result.stdout!r}')
                if case == 'compiler' and output.read_bytes() != (pooled if target == 'static' else plain).read_bytes():
                    raise ValueError(f'{case}: failed {target} C fixed point')
                return result, elapsed

            for variant, macros in VARIANTS.items():
                static = variant == 'static-pool'
                profile_binary = executable_path(root / 'profile')
                compile_c(cc, pooled if static else measured, profile_binary,
                          cache.runtime((*opt, *macros, *PROFILE)), extra_flags=(*opt, *macros, *PROFILE))
                result, _ = invoke(profile_binary)
                if static:
                    counters, peak = static_profile(result.stderr)
                else:
                    counts, counters, peak = parse_counts(result.stderr, len(sites))
                    if baseline is None:
                        hits, baseline = counts, counters
                    elif counts != hits or counters != baseline:
                        raise ValueError('descriptor-only ABI changed heap site/ARC counters')
                if static:
                    removed = sum(n for s, n in zip(sites, hits) if s.kind == 'string-literal')
                    for field in ('string_new', 'string_free', 'alloc_calls'):
                        if baseline[field] - counters[field] != removed:
                            raise ValueError(f'{case}: {field} does not match executed literal sites')
                    if any(counters[k] != baseline[k] for k in baseline if k not in (
                            'string_new', 'string_free', 'alloc_calls', 'string_retain', 'string_release')):
                        raise ValueError(f'{case}: non-string allocation/ARC counters changed')
                row['variants'][variant] = {'ownership': counters, 'peak_live_buffers': peak}
                if case == 'compiler':
                    binary = executable_path(root / variant)
                    compile_c(cc, pooled if static else plain, binary, cache.runtime((*opt, *macros)), extra_flags=(*opt, *macros))
                    binaries[variant] = binary
                    row['variants'][variant].update(binary_bytes=binary.stat().st_size, seconds={})
            row['heap_site_executions'] = summarize(sites, hits)['executions']
            row['removed_literal_allocations'] = row['heap_site_executions'].get('string-literal', 0)
            # The exact counter reconciliation above validates subtracting
            # literal site visits. Other allocation-site classifications are
            # unchanged; this is not a new lifetime/escape proof.
            residual = [(site, n) for site, n in zip(sites, hits) if site.kind != 'string-literal']
            remaining_sites = [site for site, _ in residual]
            remaining_hits = [n for _, n in residual]
            row['residual_site_executions'] = summarize(remaining_sites, remaining_hits)['executions']
            row['residual_runtime_coverage'] = runtime_coverage(remaining_sites, remaining_hits,
                                                    row['variants']['static-pool']['ownership'])
            shortlist = Counter()
            for site, n in residual:
                if site.shortlist:
                    shortlist[site.kind] += n
            row['residual_shortlist_by_kind'] = dict(shortlist)
            # Run serial, rotating order to reduce systematic warm-up/drift effects.
            if case == 'compiler':
                for target in ('ordinary', 'static'):
                    for rep in range(args.repeats):
                        order = list(binaries)
                        order = order[rep % len(order):] + order[:rep % len(order)]
                        for variant in order:
                            result, elapsed = invoke(binaries[variant], target)
                            if result.stderr:
                                raise ValueError(f'unexpected timing diagnostic: {result.stderr!r}')
                            row['variants'][variant]['seconds'].setdefault(target, []).append(elapsed)
                    for variant in binaries:
                        stats = row['variants'][variant]
                        stats.setdefault('median_seconds', {})[target] = statistics.median(stats['seconds'][target])
                if args.rss:
                    for variant, binary in binaries.items():
                        result, _ = invoke(binary, prefix=('/usr/bin/time', '-f', '%M'))
                        row['variants'][variant]['peak_rss_kib'] = int(result.stderr.strip())
            report['rows'].append(row)
            print(f'{case}: {literal_sites} sites / {len(lengths)} literals, removed {row["removed_literal_allocations"]:,} heap allocations', flush=True)
            for variant, stats in row['variants'].items():
                print(f'  {variant}: alloc={stats["ownership"]["alloc_calls"]:,} peak={stats["peak_live_buffers"]:,} '
                      f'time={stats.get("median_seconds", {})}', flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
