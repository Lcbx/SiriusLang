#!/usr/bin/env python3
"""Measure the rewrite's frame zero initialization and return cleanup.

Instrumentation is applied to a temporary copy of emitted C, never the seed,
compiler source, or measured plain binary. Logical cell counts are exact;
sampled block timings include clock overhead and are diagnostic only.
"""
import argparse
import hashlib
import json
import platform
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc, register_compiler, run_command
from project_paths import executable_path
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, SOURCE

FUNCTION = re.compile(r'^static inline [^\n]+?\bf(\d+)\([^\n]*\) \{\n', re.M)
MAIN = re.compile(r'^int main\(int argc, char \*\*argv\) \{[\s\S]*\}\n?\Z', re.M)
DECL = re.compile(r'^([^\n]+?)\b([vf]|[dsab]|[rou]\d+)\[(\d+)\]( = \{0\})?; \(void\)\2;\n', re.M)
MIR_FUNCTION = re.compile(r'^S_MIR_FUNCTION\((\d+)\)\n')
BORROW_DECL = re.compile(r'^([^\n]+?)\b(borrowed\d+); \(void\)&\2;\n', re.M)
# Accept exactly the generated release helpers, never arbitrary C calls.
RELEASE = r'(s_dict_release|s_array_release|s_array_i64_release|s_string_release|release_[ROU]st1_\d+_\d+_\d+_\d+)'
GROUP = r'([dsab]|[rou]\d+)'
CLEAN = re.compile(r'^for \(size_t i = (\d+); i < (\d+); \+\+i\) ' + RELEASE + r'\(' + GROUP + r'\[i\]\);\n', re.M)
SINGLE = re.compile(r'^' + RELEASE + r'\(' + GROUP + r'\[(\d+)\]\);\n', re.M)
RESULT = re.compile(r'^\{ [^\n]+?result = ([vfdsab]|[rou]\d+)\[(\d+)\];\n', re.M)
RESET = re.compile(r'^([dsab]|[rou]\d+)\[(\d+)\] = \([^\n]+?\)\{0\};\n', re.M)
RETURN = 'return result; }\n'


def return_sites(body, offset, groups, storage_types, number):
    """Yield the precise emitted cleanup spans and cell counts, checking bounds.

    This checks the emission format, not MIR ownership coverage (the verifier
    checks that separately). A reset of the transferred result is not a visit.
    """
    managed = {k: v for k, v in groups.items() if k not in ('v', 'f')}
    cursor = offset
    for result in RESULT.finditer(body, offset):
        if result.start() < cursor:
            raise ValueError(f'f{number}: overlapping returns')
        if result[1] not in groups or int(result[2]) >= groups[result[1]]:
            raise ValueError(f'f{number}: invalid result slot')
        start = result.end()
        if result[1] not in ('v', 'f'):
            reset = RESET.match(body, start)
            if not reset or reset.groups() != result.groups():
                raise ValueError(f'f{number}: missing result reset')
            start = reset.end()
        end = start
        seen = set()
        while not body.startswith(RETURN, end):
            loop, single = CLEAN.match(body, end), SINGLE.match(body, end)
            if loop:
                lo, hi, release, group = loop.groups()
                lo, hi = int(lo), int(hi)
                end = loop.end()
            elif single:
                release, group, lo = single.groups()
                lo, hi = int(lo), int(lo) + 1
                end = single.end()
            else:
                raise ValueError(f'f{number}: unrecognized return cleanup at {body[end:end+80]!r}')
            helpers = {'d': 's_dict_release', 'b': 's_array_release', 'a': 's_array_i64_release', 's': 's_string_release'}
            # Aggregate slots keep local numeric group names; the declaration
            # supplies the structural C type used by its release helper.
            expected = helpers.get(group, 'release_' + storage_types.get(group, ''))
            if release != expected or group not in managed or not 0 <= lo < hi <= managed[group]:
                raise ValueError(f'f{number}: invalid cleanup range {group}[{lo}:{hi}]')
            cells = {(group, i) for i in range(lo, hi)}
            if seen & cells:
                raise ValueError(f'f{number}: overlapping cleanup ranges')
            seen |= cells
        if RETURN in body[cursor:result.start()] or CLEAN.search(body, cursor, result.start()):
            raise ValueError(f'f{number}: unrecognized return')
        yield start, end, len(seen)
        cursor = end + len(RETURN)
    if RETURN in body[cursor:] or CLEAN.search(body, cursor):
        raise ValueError(f'f{number}: unrecognized return')


def instrument(code, sample_every):
    """Return instrumented C and static frame descriptions; reject layout drift."""
    matches = list(FUNCTION.finditer(code))
    main = MAIN.search(code)
    if not matches or not main or main.start() < matches[-1].end():
        raise ValueError('not rewrite-generated C')
    if [int(m[1]) for m in matches] != list(range(len(matches))):
        raise ValueError('unexpected function IDs')
    rows = []
    parts = [code[:matches[0].start()]]
    for number, match in enumerate(matches):
        end = matches[number + 1].start() if number + 1 < len(matches) else main.start()
        body = code[match.end():end]
        offset = 0
        # Compact MIR checkpoints declare their diagnostic function ID before
        # physical storage. Accept pre-compaction C for historical comparisons.
        if marker := MIR_FUNCTION.match(body):
            if int(marker[1]) != number:
                raise ValueError(f'f{number}: incorrect MIR diagnostic function ID')
            offset = marker.end()
        groups = {}
        storage_types = {}
        zero_cells = 0
        borrowed = set()
        while loan := BORROW_DECL.match(body, offset):
            if loan[2] in borrowed:
                raise ValueError(f'f{number}: duplicate borrowed cell')
            borrowed.add(loan[2])
            offset = loan.end()
        while decl := DECL.match(body, offset):
            name, count, zero = decl[2], int(decl[3]), decl[4]
            if name in groups or count <= 0 or (zero and name in ('v', 'f')):
                raise ValueError(f'f{number}: unexpected slot declaration')
            groups[name] = count
            storage_types[name] = decl[1].strip()
            if zero:
                zero_cells += count
            offset = decl.end()
        if DECL.search(body, offset) or BORROW_DECL.search(body, offset):
            raise ValueError(f'f{number}: noncontiguous slot declarations')
        if not re.search(r'^goto L0;$', body[offset:], re.M):
            raise ValueError(f'f{number}: missing entry jump')
        cursor = offset
        rewritten = []
        visits = []
        for start, ret, cells in return_sites(body, offset, groups, storage_types, number):
            rewritten.extend([body[cursor:start],
                              'if (frame_sample) frame_start = frame_now();\n',
                              body[start:ret],
                              f'if (frame_sample) frame_measure({number}, 1, frame_start);\n',
                              f'++frame_stats[{number}].returns; frame_stats[{number}].cleanup_visits += {cells};\n', RETURN])
            cursor = ret + len(RETURN)
            visits.append(cells)
        rewritten.append(body[cursor:])
        rows.append({'id': number, 'signature': match[0].strip()[:-2],
                     'groups': groups, 'borrowed_cells': len(borrowed), 'zero_cells': zero_cells,
                     'return_sites': len(visits), 'return_cells': visits})
        parts.extend([match[0],
                      f'int frame_sample = ((++frame_stats[{number}].calls - 1) % {sample_every}) == 0;\n',
                      'uint64_t frame_start = frame_sample ? frame_now() : 0;\n',
                      body[:offset],
                      f'if (frame_sample) {{ frame_measure({number}, 0, frame_start); '
                      f'frame_start = frame_now(); frame_measure({number}, 2, frame_start); }}\n',
                      *rewritten])
    # Keep the generated main unchanged apart from normal-exit reporting.
    tail = main[0]
    tail, replacements = re.subn(
        r'return \(int\)signed_value\((f\d+\((?:s_arguments\(\))?\)|result)\);',
        r'int frame_status = (int)signed_value(\1); frame_report(); return frame_status;', tail)
    if replacements != 1:
        raise ValueError('unrecognized generated main')
    parts.append(tail + code[main.end():])
    # C11 wall-clock timing, deliberately separate from plain runtime timing.
    # Count and discard clock reversals rather than underflowing.
    prelude = r'''#include <time.h>
#include <stdlib.h>
typedef struct { uint64_t calls, returns, cleanup_visits, samples[3], ns[3], reversed[3]; } FrameStats;
static FrameStats frame_stats[FRAME_COUNT];
static uint64_t frame_now(void) {
    struct timespec t;
    if (timespec_get(&t, TIME_UTC) != TIME_UTC) abort();
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
}
static void frame_measure(size_t id, size_t kind, uint64_t start) {
    uint64_t end = frame_now();
    FrameStats *s = &frame_stats[id];
    if (end < start) { ++s->reversed[kind]; return; }
    ++s->samples[kind]; s->ns[kind] += end - start;
}
static void frame_report(void) {
    for (size_t id = 0; id < FRAME_COUNT; ++id) {
        FrameStats *s = &frame_stats[id];
        fprintf(stderr, "FRAME %zu %" PRIu64 " %" PRIu64 " %" PRIu64, id, s->calls, s->returns, s->cleanup_visits);
        for (size_t k = 0; k < 3; ++k)
            fprintf(stderr, " %" PRIu64 " %" PRIu64 " %" PRIu64, s->samples[k], s->ns[k], s->reversed[k]);
        fputc('\n', stderr);
    }
}
'''.replace('FRAME_COUNT', str(len(rows)))
    parts.insert(1, prelude)
    return ''.join(parts), rows


def parse_counts(stderr, rows, sample_every):
    lines = stderr.decode().splitlines()
    if len(lines) != len(rows):
        raise ValueError('missing or extra frame profile lines')
    for row, line in zip(rows, lines):
        fields = line.split()
        if len(fields) != 14 or fields[0] != 'FRAME':
            raise ValueError(f'invalid profile: {line}')
        id, calls, returns, visits, *samples = map(int, fields[1:])
        if id != row['id'] or min(calls, returns, visits, *samples) < 0 or calls != returns:
            raise ValueError(f'incomplete or invalid frame counts: {line}')
        if not returns * min(row['return_cells'], default=0) <= visits <= returns * max(row['return_cells'], default=0):
            raise ValueError(f'f{id}: invalid cleanup visit count')
        row.update(calls=calls, returns=returns,
                   zero_visits=calls * row['zero_cells'], cleanup_visits=visits)
        expected = (calls + sample_every - 1) // sample_every
        for k, name in enumerate(('zero', 'cleanup', 'clock')):
            n, ns, reversed_count = samples[3*k:3*k+3]
            if n + reversed_count != expected:
                raise ValueError(f'f{id}: inconsistent {name} sample count')
            row[name + '_samples'] = n
            row[name + '_ns'] = ns
            row[name + '_clock_reversals'] = reversed_count
    return rows


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, timeout):
    start = time.perf_counter()
    result = run_command([str(x) for x in command], capture_output=True, timeout=timeout, check=True)
    return result, time.perf_counter() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
    parser.add_argument('--reuse-slots', action='store_true', help='translate with the opt-in physical slot reuse policy')
    parser.add_argument('--generated', type=Path, help='existing full-graph rewrite-emitted C (otherwise build via R1)')
    parser.add_argument('--sample-every', type=int, default=256)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--timeout', type=float, default=240)
    parser.add_argument('--optimization', choices=['0', '2'], default='0')
    parser.add_argument('--source', type=Path, default=SOURCE, help='compiler source module root (default: src)')
    parser.add_argument('--expected', type=Path, help='expected output C (default: input fixed point)')
    parser.add_argument('--json', type=Path, required=True)
    args = parser.parse_args()
    if min(args.sample_every, args.repeats, args.timeout) <= 0 or args.sample_every > 2**31 - 1:
        parser.error('positive repeats and timeout, sample interval in 1..2147483647 required')
    cc = require_cc(args.cc)
    flags = [f'-O{args.optimization}' if x == '-O0' else x for x in C_FLAGS]
    if 'clang' in Path(cc).name:
        flags.append('-Wno-unused-function')
    with tempfile.TemporaryDirectory(prefix='rewrite-frames-') as tmp:
        root = Path(tmp)
        generated = args.generated.resolve() if args.generated else root / 'compiler.c'
        mode = '--compile-modules-reuse-slots' if args.reuse_slots else '--compile-modules'
        if not args.generated:
            r1 = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
            run([r1, mode, args.source.resolve(), 'main', generated], args.timeout)
        code = generated.read_text(encoding='utf-8')
        profiled, rows = instrument(code, args.sample_every)
        profile_c = root / 'profile.c'
        profile_c.write_text(profiled, encoding='utf-8')
        plain = executable_path(root / 'plain')
        profile = executable_path(root / 'profile')
        for source, binary in ((generated, plain), (profile_c, profile)):
            execute([cc, *flags, '-I', str(RUNTIME), str(source), str(RUNTIME_C), *link_flags(cc), '-o', str(binary)])
        output = root / 'out.c'
        expected = args.expected.resolve() if args.expected else generated
        def translate(binary):
            register_compiler(binary)
            result, elapsed = run([binary, mode, args.source.resolve(), 'main', output], args.timeout)
            if result.stdout or output.read_bytes() != expected.read_bytes():
                raise ValueError('compiler output differs from expected C')
            return result, elapsed
        times = []
        for _ in range(args.repeats):
            result, elapsed = translate(plain)
            if result.stderr:
                raise ValueError(result.stderr)
            times.append(elapsed)
            print(f'plain {elapsed:.3f}s', flush=True)
        result, profile_time = translate(profile)
        parse_counts(result.stderr, rows, args.sample_every)
        report = {'schema': 2, 'platform': platform.platform(), 'cc': execute([cc, '--version']).stdout.splitlines()[0],
                  'flags': flags, 'compiler_c_sha256': sha(generated), 'runtime_sha256': sha(RUNTIME_C),
                  'expected_c_sha256': sha(expected), 'runtime_header_sha256': sha(RUNTIME / 'sirius_rewrite_runtime.h'),
                  'sample_every': args.sample_every, 'reuse_slots': args.reuse_slots, 'plain_seconds': times, 'profile_seconds': profile_time,
                  'functions': rows}
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(f'{len(rows)} functions, {sum(r["calls"] for r in rows):,} calls; '
              f'{sum(r["zero_visits"] for r in rows):,} cells zeroed and '
              f'{sum(r["cleanup_visits"] for r in rows):,} visited on return; '
              f'plain median {statistics.median(times):.3f}s, profiled {profile_time:.3f}s')
        for r in sorted(rows, key=lambda x: x['zero_visits'], reverse=True)[:10]:
            print(f'f{r["id"]}: {r["calls"]:,} calls × {r["zero_cells"]} cells = {r["zero_visits"]:,} visits')


if __name__ == '__main__':
    main()
