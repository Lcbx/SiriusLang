#!/usr/bin/env python3
"""Count explicit allocation-site executions; compare with runtime object totals.

The Sirius compiler performs the analysis. Python parses its diagnostic
comments and instruments a temporary C copy, not the allocator or MIR.
Counts are not timings, byte measurements, or region-allocation predictions.
"""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import platform
import re
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_ownership import CASES as OWNERSHIP_CASES, parse_profile
from build_support import (BuildCache, compile_c, compiler_override, register_compiler,
                           require_cc, run_command)
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BENCHMARKS, SOURCE, RUNTIME_C, RUNTIME

RETURN, BORROWED_CALL, OWNED_CALL, UPDATE = 1, 2, 4, 8
KINDS = ('string-literal', 'string-computed', 'array-i64', 'array-i64-computed', 'array-f64-computed', 'array-managed',
         'array-trivial', 'array-i64-reserved', 'array-reserved', 'dictionary')
FUNCTION = re.compile(r'/\* S_ESCAPE_FUNCTION (\d+) (.+) \*/\n')
SITE = re.compile(r'/\* S_ESCAPE_SITE (\d+) (\d+) ([a-z0-9-]+) (-?\d+) (\d+) (true|false) \*/\n')
BODY = re.compile(r'S_MIR_FUNCTION\((\d+)\)\n')
LABEL = re.compile(r'S_MIR_LABEL\((\d+)\);\n')
MAIN = re.compile(r'^int main\(int argc, char \*\*argv\) \{ s_rewrite_init\(argc, argv\);', re.M)
CASES = ('compiler', 'scratch', *OWNERSHIP_CASES)


@dataclass(frozen=True)
class Site:
    function: int
    name: str
    pc: int
    kind: str
    extent: int
    flags: int
    cyclic: bool

    @property
    def local(self):
        # No modeled return or call exposure (updates are a separate issue).
        return not self.flags & (RETURN | BORROWED_CALL | OWNED_CALL)

    @property
    def shortlist(self):
        # A filter for inspection, not proof of bounded region storage.
        return self.flags == 0 and self.extent >= 0 and not self.cyclic


def parse_report(code):
    """Validate the annotation/label correspondence; return plain C and sites."""
    names, sites, bodies, labels = {}, [], set(), set()
    pending = None
    active = None
    plain = []
    for line in code.splitlines(keepends=True):
        if m := FUNCTION.fullmatch(line):
            number, name = int(m[1]), m[2]
            if pending is not None or number in names or number != len(names):
                raise ValueError(f'unexpected escape function: {line!r}')
            names[number] = name
            pending = number
        elif m := SITE.fullmatch(line):
            number, pc, kind, extent, flags = int(m[1]), int(m[2]), m[3], int(m[4]), int(m[5])
            fixed = kind in ('string-literal', 'array-i64', 'array-managed', 'array-trivial')
            if (pending != number or kind not in KINDS or not 0 <= flags <= 15
                    or (extent < 0 if fixed else extent != -1)):
                raise ValueError(f'invalid escape site: {line!r}')
            sites.append(Site(number, names[number], pc, kind, extent, flags, m[6] == 'true'))
        elif line.startswith('/* S_ESCAPE_'):
            raise ValueError(f'unrecognized escape annotation: {line!r}')
        else:
            plain.append(line)
            if m := BODY.fullmatch(line):
                active = int(m[1])
                if pending != active or active in bodies:
                    raise ValueError(f'missing or misplaced escape function {active}')
                pending = None
                bodies.add(active)
            elif m := LABEL.fullmatch(line):
                key = (active, int(m[1]))
                if active is None or key in labels:
                    raise ValueError(f'duplicate or misplaced MIR label {key}')
                labels.add(key)
    keys = [(s.function, s.pc) for s in sites]
    if (pending is not None or not bodies or bodies != names.keys()
            or keys != sorted(set(keys)) or not set(keys) <= labels):
        raise ValueError('incomplete escape report or invalid site labels')
    return ''.join(plain), sites


def instrument(code):
    plain, sites = parse_report(code)
    indices = {(site.function, site.pc): i for i, site in enumerate(sites)}
    counter = 's_escape_counts'
    # Avoid a zero-sized C array in programs with no allocation sites.
    prefix = ['#include <stdint.h>\n#include <inttypes.h>\n#include <stdio.h>\n#include <stdlib.h>\n']
    if sites:
        prefix.append(f'static uint64_t {counter}[{len(sites)}];\n')
    prefix.append('static void s_escape_report_counts(void) { fputs("S_ESCAPE_COUNTS", stderr);\n')
    if sites:
        prefix.append(f'for (size_t i = 0; i < {len(sites)}; ++i) fprintf(stderr, " %" PRIu64, {counter}[i]);\n')
    prefix.append("fputc('\\n', stderr); }\n")
    active = None
    for line in plain.splitlines(keepends=True):
        prefix.append(line)
        if m := BODY.fullmatch(line):
            active = int(m[1])
        elif m := LABEL.fullmatch(line):
            index = indices.get((active, int(m[1])))
            if index is not None:
                prefix.append(f'if (++{counter}[{index}] == 0) abort();\n')
    result, count = MAIN.subn(r'\g<0> if (atexit(s_escape_report_counts)) abort();', ''.join(prefix))
    if count != 1:
        raise ValueError('unrecognized generated main')
    return result, sites


def parse_counts(stderr, size):
    counts = None
    profile = None
    peak = None
    for line in stderr.splitlines():
        if line.startswith(b'S_ESCAPE_COUNTS') and counts is None:
            parts = line.split()
            if parts[0] != b'S_ESCAPE_COUNTS':
                raise ValueError(f'invalid site count prefix: {line!r}')
            counts = [int(x) for x in parts[1:]]
        elif line.startswith(b'S_OWNERSHIP_PROFILE ') and profile is None:
            profile = parse_profile(line + b'\n')
        elif line.startswith(b'S_OWNERSHIP_PEAK live_buffers=') and peak is None:
            peak = int(line.split(b'=')[1])
        else:
            raise ValueError(f'unexpected diagnostic: {line!r}')
    if (counts is None or len(counts) != size or any(not 0 <= n < 2**64 for n in counts)
            or profile is None or peak is None or peak < 0):
        raise ValueError('incomplete site/runtime measurements')
    return counts, profile, peak


def summarize(sites, hits):
    if len(sites) != len(hits):
        raise ValueError('site/hit count mismatch')
    rows = {}
    for label, weight in [('static', [1] * len(sites)), ('executions', hits)]:
        totals = Counter()
        for s, n in zip(sites, weight):
            totals['all'] += n
            totals[s.kind] += n
            if s.flags & RETURN:
                totals['return_path'] += n
            if s.flags & BORROWED_CALL:
                totals['borrowed_call'] += n
            if s.flags & OWNED_CALL:
                totals['owned_call'] += n
            if s.flags & UPDATE:
                totals['update'] += n
            if s.cyclic:
                totals['cyclic'] += n
            if s.local:
                totals['local'] += n
                if s.extent >= 0:
                    totals['local_fixed'] += n
                    if s.flags == 0:
                        totals['local_fixed_no_update'] += n
                        if s.cyclic:
                            totals['local_fixed_no_update_cyclic'] += n
            if s.shortlist:
                totals['shortlist'] += n
        rows[label] = dict(sorted(totals.items()))
    return rows


def runtime_coverage(sites, hits, profile):
    mapping = {'string-literal': 'string', 'string-computed': 'string', 'array-i64': 'i64', 'array-i64-computed': 'i64',
               'array-f64-computed': 'array', 'array-i64-reserved': 'i64', 'array-reserved': 'array', 'array-managed': 'array', 'array-trivial': 'array', 'dictionary': 'dict'}
    observed = Counter()
    for site, count in zip(sites, hits):
        observed[mapping[site.kind]] += count
    result = {}
    for kind in sorted(set(mapping.values())):
        total = profile[kind + '_new']
        if observed[kind] > total:
            raise ValueError(f'{kind}: site executions exceed runtime object creations')
        result[kind] = {'explicit': observed[kind], 'runtime_new': total,
                        'unattributed': total - observed[kind]}
    return result


def run(command, timeout=240):
    result = run_command(command, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{command}: {result.returncode}\n{result.stderr.decode(errors="replace")}')
    return result


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    p.add_argument('--size', type=int, default=1024)
    p.add_argument('--json', type=Path)
    args = p.parse_args()
    if not 1 <= args.size <= 2**32:
        p.error('size must be in 1..2^32')
    cc = require_cc(args.cc)
    cache = BuildCache(cc)
    compiler = (register_compiler(args.compiler.resolve()) if args.compiler else
                compiler_override() or cache.rewrite_compiler())
    runtime = cache.runtime(('-O2', '-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'))
    report = {'schema': 1, 'platform': platform.platform(), 'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'optimization': 'O2', 'rows': []}
    with tempfile.TemporaryDirectory(prefix='rewrite-escape-') as tmp:
        root = Path(tmp)
        annotated, ordinary, measured = (root / f'{name}.c' for name in ('annotated', 'ordinary', 'measured'))
        source, binary, output = root / 'source.sirius', executable_path(root / 'measured'), root / 'out.c'
        for case in args.cases:
            if case == 'compiler':
                inputs = ['--compile-modules', SOURCE, 'main']
                native_args = ['--compile-modules', SOURCE, 'main', output]
                expected = b''
            else:
                fixture = BENCHMARKS / ('escape' if case == 'scratch' else 'ownership') / f'{case}.sirius'
                source.write_text(fixture.read_text(encoding='utf-8') +
                                  f'\n\ndef main() -> i64\n\tprint(benchmark({args.size}))\n\treturn 0\n', encoding='utf-8')
                inputs, native_args = [source], []
                expected = f'{args.size * (args.size - 1) // 2}\n'.encode()
            for opts, path in [(['--escape-report'], annotated), ([], ordinary)]:
                if run([compiler, *opts, *inputs, path]).stderr:
                    raise RuntimeError('unexpected compiler diagnostic')
            code = annotated.read_text(encoding='utf-8')
            plain, _ = parse_report(code)
            from soa_scalar_reference import scalar_reference
            reference, _ = scalar_reference(ordinary.read_text(encoding='utf-8'))
            if plain != reference:
                raise ValueError(f'{case}: annotations changed ordinary MIR reference C')
            instrumented, sites = instrument(code)
            measured.write_text(instrumented, encoding='utf-8')
            compile_c(cc, measured, binary, runtime, extra_flags=('-O2',))
            hits = profile = peak = None
            for _ in range(2):
                output.unlink(missing_ok=True)
                result = run([binary, *native_args])
                if normalize_newlines(result.stdout) != expected:
                    raise ValueError(f'{case}: wrong native output {result.stdout!r}')
                if case == 'compiler' and output.read_bytes() != ordinary.read_bytes():
                    raise ValueError('compiler did not reproduce ordinary C')
                current = parse_counts(result.stderr, len(sites))
                if hits is not None and current != (hits, profile, peak):
                    raise ValueError(f'{case}: nondeterministic site/runtime counters')
                hits, profile, peak = current
            totals = summarize(sites, hits)
            coverage = runtime_coverage(sites, hits, profile)
            report['rows'].append({'case': case, 'n': None if case == 'compiler' else args.size,
                                   'generated_sha256': digest(ordinary), 'totals': totals,
                                   'runtime_coverage': coverage, 'ownership': profile, 'peak_live_buffers': peak,
                                   'sites': [dict(asdict(s), executions=n) for s, n in zip(sites, hits)]})
            d = totals['executions']
            print(f'{case:14} sites={len(sites):5} executions={d.get("all", 0):10} '
                  f'local={d.get("local", 0):9} shortlist={d.get("shortlist", 0):9} '
                  f'alloc_calls={profile["alloc_calls"]:10} peak_buffers={peak:7}', flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
