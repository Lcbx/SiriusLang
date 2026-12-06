#!/usr/bin/env python3
"""Profile computed string operations and compare compiler source revisions.

Both hosts translate the same unchanged workload. Allocation-site profiling is
performed on heap-literal emission; a separate pooled build confirms the actual
residual runtime counters. Timing runs use uninstrumented binaries.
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

from benchmark_rewrite_escape import BODY, LABEL, digest, instrument, parse_counts, parse_report, run
from benchmark_rewrite_static_literals import PROFILE, STATIC, static_profile
from build_support import BuildCache, compile_c, compiler_override, register_compiler, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import SOURCE, RUNTIME, RUNTIME_C

OPERATION = re.compile(r'\bs_string_(slice|concat_many|concat|from_i64|from_utf8|join)\(')


def computed_sites(plain, sites, hits):
    """Classify each reported computed-string definition, not arbitrary C calls.

    Optional integer formatting has two mutually exclusive from_utf8 calls.
    Reject other unknown or ambiguous shapes instead of silently omitting them.
    """
    if len(sites) != len(hits):
        raise ValueError('site/hit count mismatch')
    blocks = {}
    function = pc = None
    for line in plain.splitlines(keepends=True):
        if m := BODY.fullmatch(line):
            function, pc = int(m[1]), None
        elif m := LABEL.fullmatch(line):
            pc = int(m[1])
            blocks[function, pc] = []
        elif pc is not None:
            blocks[function, pc].append(line)
    totals = Counter()
    functions = {}
    rows = []
    for site, count in zip(sites, hits):
        if site.kind != 'string-computed':
            continue
        operations = OPERATION.findall(''.join(blocks[site.function, site.pc]))
        if len(operations) != 1 and operations != ['from_utf8', 'from_utf8']:
            raise ValueError(f'unrecognized computed string site {site}: {operations}')
        op = operations[0]
        totals[op] += count
        functions.setdefault(site.name, Counter())[op] += count
        rows.append({'function': site.name, 'pc': site.pc, 'operation': op, 'executions': count})
    return {'operations': dict(totals), 'functions': functions, 'sites': rows}


def source_hashes(root):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob('*.sirius'))}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline-source', type=Path, required=True)
    p.add_argument('--candidate-source', type=Path, default=SOURCE)
    p.add_argument('--workload', type=Path, help='unchanged graph to translate (default baseline source)')
    p.add_argument('--compiler', type=Path, help='emitter used to build both hosts')
    p.add_argument('--cc')
    p.add_argument('--optimization', choices=['0', '2'], default='2')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1:
        p.error('positive repeats required')
    cache = BuildCache(require_cc(args.cc))
    emitter = (register_compiler(args.compiler.resolve()) if args.compiler else
               compiler_override() or cache.rewrite_compiler())
    sources = {'baseline': args.baseline_source.resolve(), 'candidate': args.candidate_source.resolve()}
    workload = (args.workload or args.baseline_source).resolve()
    opt = ('-O' + args.optimization,)
    report = {'schema': 1, 'platform': platform.platform(), 'cc': run([cache.cc, '--version']).stdout.decode().splitlines()[0],
              'emitter_sha256': digest(emitter), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'optimization': opt[0], 'repeats': args.repeats,
              'sources': {name: source_hashes(path) for name, path in sources.items()},
              'workload': source_hashes(workload), 'hosts': {}}
    with tempfile.TemporaryDirectory(prefix='rewrite-computed-strings-') as td:
        root = Path(td)
        output = root / 'out.c'
        reference = root / 'reference.c'
        request = ['--compile-modules', workload, 'main']
        result = run([emitter, *request, reference])
        if result.stdout or result.stderr:
            raise ValueError('unexpected emitter diagnostic')
        report['reference_sha256'] = digest(reference)
        binaries = {}

        def invoke(binary):
            output.unlink(missing_ok=True)
            start = perf_counter()
            result = run([binary, *request, output])
            elapsed = perf_counter() - start
            if result.stdout or output.read_bytes() != reference.read_bytes():
                raise ValueError('host did not reproduce matched workload C')
            return result, elapsed

        for name, source in sources.items():
            annotated, ordinary, measured, pooled = (root / f'{name}-{kind}.c' for kind in ('annotated', 'ordinary', 'measured', 'pooled'))
            inputs = ['--compile-modules', source, 'main']
            for opts, target in [((), ordinary), (('--escape-report',), annotated), (('--static-literals',), pooled)]:
                result = run([emitter, *opts, *inputs, target])
                if result.stdout or result.stderr:
                    raise ValueError('unexpected emitter diagnostic')
            code = annotated.read_text(encoding='utf-8')
            plain, sites = parse_report(code)
            if plain.encode() != normalize_newlines(ordinary.read_bytes()):
                raise ValueError('escape report changed ordinary C')
            measured.write_text(instrument(code)[0], encoding='utf-8')
            host = {'ordinary_sha256': digest(ordinary), 'pooled_sha256': digest(pooled), 'variants': {}}
            report['hosts'][name] = host
            for variant, flags, generated, profile_source in [('heap', (), ordinary, measured), ('pooled', STATIC, pooled, pooled)]:
                profile_binary = executable_path(root / f'{name}-{variant}-profile')
                compile_c(cache.cc, profile_source, profile_binary, cache.runtime((*opt, *flags, *PROFILE)), extra_flags=(*opt, *flags, *PROFILE))
                result, _ = invoke(profile_binary)
                if variant == 'heap':
                    hits, counts, peak = parse_counts(result.stderr, len(sites))
                    host['computed'] = computed_sites(plain, sites, hits)
                    host['literal_executions'] = sum(n for s, n in zip(sites, hits) if s.kind == 'string-literal')
                    host['computed_executions'] = sum(host['computed']['operations'].values())
                    baseline = counts
                else:
                    counts, peak = static_profile(result.stderr)
                    for field in ('alloc_calls', 'string_new', 'string_free'):
                        if baseline[field] - counts[field] != host['literal_executions']:
                            raise ValueError(f'{name}: pool savings do not match measured literal sites')
                    if any(counts[k] != baseline[k] for k in baseline if k not in (
                            'alloc_calls', 'string_new', 'string_free', 'string_retain', 'string_release')):
                        raise ValueError(f'{name}: pool changed non-string counters')
                binary = executable_path(root / f'{name}-{variant}')
                compile_c(cache.cc, generated, binary, cache.runtime((*opt, *flags)), extra_flags=(*opt, *flags))
                binaries[name, variant] = binary
                host['variants'][variant] = {'ownership': counts, 'peak_live_buffers': peak,
                                              'binary_bytes': binary.stat().st_size, 'seconds': []}
                print(f'{name} {variant}: alloc={counts["alloc_calls"]:,} strings={counts["string_new"]:,}', flush=True)
        for rep in range(args.repeats):
            for (name, variant), binary in (list(binaries.items()) if rep % 2 == 0 else list(reversed(binaries.items()))):
                result, elapsed = invoke(binary)
                if result.stderr:
                    raise ValueError(f'unexpected timing diagnostic: {result.stderr!r}')
                report['hosts'][name]['variants'][variant]['seconds'].append(elapsed)
        for name, host in report['hosts'].items():
            for variant, stats in host['variants'].items():
                stats['median_seconds'] = statistics.median(stats['seconds'])
                print(f'{name} {variant}: {stats["median_seconds"]:.4f}s', flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
