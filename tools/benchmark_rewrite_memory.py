#!/usr/bin/env python3
"""Measure requested backing bytes (not allocator overhead or RSS)."""
import argparse
import json
from pathlib import Path
import platform
import tempfile

from benchmark_rewrite_escape import digest, run, CASES
from benchmark_rewrite_ownership import check_output
from benchmark_rewrite_static_literals import PROFILE, STATIC, static_profile
from benchmark_rewrite_computed_strings import source_hashes
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import BENCHMARKS, BOOTSTRAP, RUNTIME, RUNTIME_C, SOURCE

MEMORY = ('-DSIRIUS_MEMORY_PROFILE',)
KINDS = ('string', 'i64_array', 'array_header', 'array_data', 'dict_header',
         'dict_table', 'dict_entry', 'map_header', 'map_table', 'element_temp')
SOA_KINDS = ('soa_header', 'soa_data')
FIELDS = set('live peak allocated freed resize_in resize_out allocs resizes frees reserved used peak_reserved peak_used peak_slack used_at_peak_reserved at_heap_peak'.split())


def fields(parts, expected):
    pairs = [part.split('=', 1) for part in parts]
    result = {k: int(v) for k, v in pairs}
    if set(result) != expected or len(pairs) != len(result) or any(v < 0 for v in result.values()):
        raise ValueError(f'invalid memory counters: {parts}')
    return result


def parse_memory(stderr, *, clean=True):
    """Strictly parse the byte report; return unrelated diagnostic lines."""
    summary, kinds, other = None, {}, []
    for line in stderr.splitlines():
        parts = line.decode().split()
        if parts and parts[0] == 'S_MEMORY_PROFILE':
            if summary is not None:
                raise ValueError('duplicate memory summary')
            summary = fields(parts[1:], {'live', 'peak'})
        elif parts and parts[0] == 'S_MEMORY_KIND':
            if len(parts) < 2 or parts[1] not in (*KINDS, *SOA_KINDS) or parts[1] in kinds:
                raise ValueError(f'invalid memory category: {line!r}')
            kinds[parts[1]] = fields(parts[2:], FIELDS)
        else:
            other.append(line)
    if summary is None or set(kinds) not in (set(KINDS), set((*KINDS, *SOA_KINDS))):
        raise ValueError('incomplete memory report')
    if (sum(m['live'] for m in kinds.values()) != summary['live']
            or sum(m['at_heap_peak'] for m in kinds.values()) != summary['peak']
            or summary['live'] > summary['peak']):
        raise ValueError('inconsistent aggregate memory totals')
    for name, m in kinds.items():
        if (m['allocated'] + m['resize_in'] != m['freed'] + m['resize_out'] + m['live']
                or not m['used'] <= m['reserved'] <= m['live'] <= m['peak'] <= summary['peak']
                or m['at_heap_peak'] > m['peak']
                or m['used_at_peak_reserved'] > m['peak_reserved']
                or m['peak_used'] > m['peak_reserved']
                or m['peak_slack'] > m['peak_reserved']
                or (clean and (m['live'] or m['used'] or m['reserved']))):
            raise ValueError(f'inconsistent memory category {name}: {m}')
    return dict(summary, kinds=kinds), b''.join(line + b'\n' for line in other)


def checked_profile(stderr):
    memory, rest = parse_memory(stderr)
    counts, peak = static_profile(rest)
    kinds = memory['kinds']
    # The legacy profile excludes the specialized map's alloc/free paths.
    if (sum(m['allocs'] for k, m in kinds.items() if not k.startswith('map_')) != counts['alloc_calls']
            or sum(m['resizes'] for m in kinds.values()) != counts['realloc_calls']
            or kinds['string']['allocs'] != counts['string_new']):
        raise ValueError('byte and ownership event counts disagree')
    return dict(memory=memory, ownership=counts, peak_live_buffers=peak)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    p.add_argument('--sizes', nargs='+', type=int, default=[1024, 16384])
    p.add_argument('--optimization', choices=['0', '2'], default='2')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if min(args.sizes) < 1 or max(args.sizes) > 2**32:
        p.error('sizes must yield a positive, representable checksum')
    cc = require_cc(args.cc)
    seed = BuildCache(cc).rewrite_seed()
    report = dict(schema=1, platform=platform.platform(), cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  optimization=args.optimization, bootstrap_sha256=digest(BOOTSTRAP),
                  source=source_hashes(SOURCE), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'), rows=[])
    with tempfile.TemporaryDirectory(prefix='rewrite-memory-') as td:
        root = Path(td)
        flags = [cc, *C_FLAGS, '-O' + args.optimization, '-I', RUNTIME]
        if 'clang' in Path(cc).name:
            flags += ['-Wno-unused-function']
        output = root / 'out.c'
        policies = {'dense': '--compile-modules', 'reuse': '--compile-modules-reuse-slots'}
        references = {}
        if 'compiler' in args.cases:
            for policy, flag in policies.items():
                run([seed, flag, SOURCE, 'main', output])
                references[policy] = digest(output)
            if references['dense'] != report['bootstrap_sha256']:
                raise ValueError('bootstrap is not a fixed point')
        for abi, abi_flags in (('heap', ()), ('pooled', STATIC)):
            obj = root / 'runtime.o'
            run([*flags, *abi_flags, *PROFILE, *MEMORY, '-c', RUNTIME_C, '-o', obj])
            binary = executable_path(root / 'program')
            def build(generated):
                run([*flags, *abi_flags, generated, obj, *link_flags(cc), '-o', binary])
            def measure(command, verify):
                result = run(command)
                verify(result)
                first = checked_profile(result.stderr)
                result = run(command)
                verify(result)
                if checked_profile(result.stderr) != first:
                    raise ValueError('nondeterministic memory profile')
                return first
            if 'compiler' in args.cases:
                generated = BOOTSTRAP
                if abi_flags:
                    generated = root / 'pooled.c'
                    run([seed, '--static-literals', policies['dense'], SOURCE, 'main', generated])
                build(generated)
                for policy, flag in policies.items():
                    def verify(result):
                        if result.stdout or digest(output) != references[policy]:
                            raise ValueError('compiler output differs from reference')
                    row = dict(case='compiler', abi=abi, policy=policy, generated_sha256=digest(generated),
                               output_sha256=references[policy], **measure([binary, flag, SOURCE, 'main', output], verify))
                    report['rows'].append(row)
                    print(f'{abi} compiler {policy}: {row["memory"]["peak"]:,} peak bytes', flush=True)
            for case in args.cases:
                if case == 'compiler':
                    continue
                fixture = BENCHMARKS / ('escape/scratch.sirius' if case == 'scratch' else f'ownership/{case}.sirius')
                for n in args.sizes:
                    src, generated = root / 'source.sirius', root / 'workload.c'
                    src.write_text(fixture.read_text(encoding='utf-8') + f'\ndef main() -> i64\n\tprint(benchmark({n}))\n\treturn 0\n', encoding='utf-8')
                    run([seed, *(['--static-literals'] if abi_flags else []), src, generated])
                    build(generated)
                    row = dict(case=case, abi=abi, n=n, policy='dense', fixture_sha256=digest(fixture),
                               generated_sha256=digest(generated), **measure([binary], lambda result: check_output(result, n)))
                    report['rows'].append(row)
                    print(f'{abi} {case} {n}: {row["memory"]["peak"]:,} peak bytes', flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
