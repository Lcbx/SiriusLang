#!/usr/bin/env python3
"""Measure the rewrite's full-frame zero initialization and return cleanup.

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

from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, SOURCE

FUNCTION = re.compile(r'^static inline [^\n]+?\bf(\d+)\([^\n]*\) \{\n', re.M)
MAIN = re.compile(r'^int main\(int argc, char \*\*argv\) \{.*\}\n?$', re.M)
DECL = re.compile(r'^([^\n]+?)\b(v|[dsab]|[rou]\d+)\[(\d+)\]( = \{0\})?; \(void\)\2;\n', re.M)
CLEAN = re.compile(r'^for \(size_t i = 0; i < (\d+); \+\+i\) [^\n]+?\(([dsab]|[rou]\d+)\[i\]\);\n', re.M)
RETURN = 'return result; }\n'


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
        groups = {}
        while decl := DECL.match(body, offset):
            name, count, zero = decl[2], int(decl[3]), decl[4]
            if name in groups or count <= 0 or bool(zero) != (name != 'v'):
                raise ValueError(f'f{number}: unexpected slot declaration')
            groups[name] = count
            offset = decl.end()
        if list(DECL.finditer(body, offset)):
            raise ValueError(f'f{number}: noncontiguous slot declarations')
        if not re.search(r'^goto L0;$', body[offset:], re.M):
            raise ValueError(f'f{number}: missing entry jump')
        managed = {k: v for k, v in groups.items() if k != 'v'}
        # Every return's cleanup must match every ownership storage group exactly.
        # Validate even functions with no ownership slots and no return (trap only).
        cursor = offset
        rewritten = []
        returns = 0
        while (ret := body.find(RETURN, cursor)) >= 0:
            # Start of this return's contiguous cleanup block (possibly empty).
            start = ret
            loops = {}
            for loop in reversed(list(CLEAN.finditer(body, cursor, ret))):
                if loop.end() != start:
                    break
                count, group = int(loop[1]), loop[2]
                if group in loops:
                    raise ValueError(f'f{number}: duplicate cleanup group')
                loops[group] = count
                start = loop.start()
            if loops != managed:
                raise ValueError(f'f{number}: cleanup {loops} != layout {managed}')
            if len(list(CLEAN.finditer(body, cursor, start))):
                raise ValueError(f'f{number}: unexpected cleanup outside return')
            rewritten.extend([body[cursor:start],
                              'if (frame_sample) frame_start = frame_now();\n',
                              body[start:ret],
                              f'if (frame_sample) frame_measure({number}, 1, frame_start);\n',
                              f'++frame_stats[{number}].returns;\n', RETURN])
            cursor = ret + len(RETURN)
            returns += 1
        if list(CLEAN.finditer(body, cursor)) or re.search(r'^return result;', body[cursor:], re.M):
            raise ValueError(f'f{number}: unrecognized return cleanup')
        rewritten.append(body[cursor:])
        rows.append({'id': number, 'signature': match[0].strip()[:-2],
                     'groups': groups, 'zero_cells': sum(managed.values()),
                     'return_sites': returns})
        parts.extend([match[0],
                      f'int frame_sample = ((++frame_stats[{number}].calls - 1) % {sample_every}) == 0;\n',
                      'uint64_t frame_start = frame_sample ? frame_now() : 0;\n',
                      body[:offset],
                      f'if (frame_sample) {{ frame_measure({number}, 0, frame_start); '
                      f'frame_start = frame_now(); frame_measure({number}, 2, frame_start); }}\n',
                      *rewritten])
    # Keep the generated main unchanged apart from normal-exit reporting.
    tail = main[0]
    tail = re.sub(r'return \(int\)signed_value\((f\d+\(\))\);',
                  r'int frame_status = (int)signed_value(\1); frame_report(); return frame_status;', tail)
    if tail == main[0]:
        raise ValueError('unrecognized generated main')
    parts.append(tail + code[main.end():])
    # C11 wall-clock timing, deliberately separate from plain runtime timing.
    # Count and discard clock reversals rather than underflowing.
    prelude = r'''#include <time.h>
#include <stdlib.h>
typedef struct { uint64_t calls, returns, samples[3], ns[3], reversed[3]; } FrameStats;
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
        fprintf(stderr, "FRAME %zu %" PRIu64 " %" PRIu64, id, s->calls, s->returns);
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
        if len(fields) != 13 or fields[0] != 'FRAME':
            raise ValueError(f'invalid profile: {line}')
        id, calls, returns, *samples = map(int, fields[1:])
        if id != row['id'] or min(calls, returns, *samples) < 0 or calls != returns:
            raise ValueError(f'incomplete or invalid frame counts: {line}')
        row.update(calls=calls, returns=returns,
                   zero_visits=calls * row['zero_cells'], cleanup_visits=returns * row['zero_cells'])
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
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=timeout, check=True)
    return result, time.perf_counter() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generated', type=Path, help='existing full-graph rewrite-emitted C (otherwise build via R1)')
    parser.add_argument('--sample-every', type=int, default=256)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--timeout', type=float, default=240)
    parser.add_argument('--optimization', choices=['0', '2'], default='0')
    parser.add_argument('--json', type=Path, required=True)
    args = parser.parse_args()
    if min(args.sample_every, args.repeats, args.timeout) <= 0 or args.sample_every > 2**31 - 1:
        parser.error('positive repeats and timeout, sample interval in 1..2147483647 required')
    cc = require_cc()
    flags = [f'-O{args.optimization}' if x == '-O0' else x for x in C_FLAGS]
    if 'clang' in Path(cc).name:
        flags.append('-Wno-unused-function')
    with tempfile.TemporaryDirectory(prefix='rewrite-frames-') as tmp:
        root = Path(tmp)
        generated = args.generated.resolve() if args.generated else root / 'compiler.c'
        if not args.generated:
            r1 = BuildCache(cc).native_driver('restart-compiler', ENTRY, extra_modules=MODULES)
            run([r1, '--compile-modules', SOURCE, 'main', generated], args.timeout)
        code = generated.read_text(encoding='utf-8')
        profiled, rows = instrument(code, args.sample_every)
        profile_c = root / 'profile.c'
        profile_c.write_text(profiled, encoding='utf-8')
        plain = executable_path(root / 'plain')
        profile = executable_path(root / 'profile')
        for source, binary in ((generated, plain), (profile_c, profile)):
            execute([cc, *flags, '-I', str(RUNTIME), str(source), str(RUNTIME_C), *link_flags(cc), '-o', str(binary)])
        output = root / 'out.c'
        def translate(binary):
            result, elapsed = run([binary, '--compile-modules', SOURCE, 'main', output], args.timeout)
            if result.stdout or output.read_bytes() != generated.read_bytes():
                raise ValueError('compiler output differs from input fixed point')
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
        report = {'schema': 1, 'platform': platform.platform(), 'cc': execute([cc, '--version']).stdout.splitlines()[0],
                  'flags': flags, 'compiler_c_sha256': sha(generated), 'runtime_sha256': sha(RUNTIME_C),
                  'runtime_header_sha256': sha(RUNTIME / 'sirius_rewrite_runtime.h'),
                  'sample_every': args.sample_every, 'plain_seconds': times, 'profile_seconds': profile_time,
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
