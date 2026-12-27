#!/usr/bin/env python3
"""Measure requested heap across successful C emission, using temporary C probes.

The host source must reproduce the host C exactly. Probe boundaries are checked
against unique calls in the annotated emit_mode_with_escape function. Samples
at emit_function entry include its already-constructed layout and audit plan.
No allocator overhead, RSS, or timing claims are made by this probe.
"""
import argparse
import json
from pathlib import Path
import platform
import re
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import digest, run, parse_report, FUNCTION
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE
from benchmark_computed_strings import source_hashes
from benchmark_mir_lifetimes import POLICIES
from build_support import C_FLAGS, require_cc, link_flags
from project_paths import executable_path
from rewrite_paths import RUNTIME, RUNTIME_C
from profile_heap_peak import replace_once, HEADER

STAGES = ('entry', 'prepared', 'before_join', 'after_join', 'return')


def instrument_host(code, annotated):
    plain, _ = parse_report(annotated)
    if plain != code:
        raise ValueError('host source does not reproduce supplied C')
    names = {m[2]: int(m[1]) for line in annotated.splitlines(keepends=True)
             if (m := FUNCTION.fullmatch(line))}
    entry = f'S_MIR_FUNCTION({names["emit_c.emit_mode_with_escape"]})\n'
    prepare = names['ir.prepare_emission']
    emit = names['emit_c.emit_function']
    prefix, rest = code.split(entry)
    body, suffix = rest.split('S_MIR_FUNCTION(', 1)

    def unique(pattern):
        matches = list(re.finditer(pattern, body, re.M))
        if len(matches) != 1:
            raise ValueError(f'expected unique emission probe site: {pattern}')
        return matches[0].group()

    call = unique(r'^.* = f' + str(prepare) + r'\([^\n]*\);$')
    body = replace_once(body, call, call + '\ns_emit_mark(1);')
    call = unique(r'^.* = f' + str(emit) + r'\([^\n]*\);$')
    body = replace_once(body, call, 's_emit_sample();\n' + call)
    join = unique(r'^.* = s_string_join\([^\n]*\);$')
    body = replace_once(body, join, 's_emit_mark(2);\n' + join + '\ns_emit_mark(3);')
    # The successful result return is the first return after the final join.
    a, b = body.split('s_emit_mark(3);')
    b = b.replace('return result; }', 's_emit_mark(4);\nreturn result; }', 1)
    if 's_emit_mark(4);' not in b:
        raise ValueError('missing final emission return')
    body = a + 's_emit_mark(3);' + b
    code = prefix + entry + 's_emit_mark(0);\n' + body + 'S_MIR_FUNCTION(' + suffix
    return replace_once(code, HEADER, HEADER + 'extern void s_emit_mark(int);\nextern void s_emit_sample(void);\n')


def instrument_runtime(code):
    code = replace_once(code, 'static uint64_t s_mem_live, s_mem_peak;', '''static uint64_t s_mem_live, s_mem_peak;
static int s_emit_stage = -1;
static uint64_t s_emit_peak;
static unsigned s_emit_count;
void s_emit_mark(int stage) {
    if (stage != s_emit_stage + 1) s_panic("invalid emission stage");
    fprintf(stderr, "S_EMIT_STAGE %d %" PRIu64 " %" PRIu64 "\\n", stage, s_mem_live, s_emit_peak);
    s_emit_stage = stage;
    s_emit_peak = s_mem_live;
}
void s_emit_sample(void) {
    if (s_emit_stage != 1) s_panic("invalid emission sample");
    fprintf(stderr, "S_EMIT_SAMPLE %u %" PRIu64 "\\n", s_emit_count++, s_mem_live);
}''')
    return replace_once(code, 'if (s_mem_live > s_mem_peak) {', '''if (s_emit_stage >= 0 && s_mem_live > s_emit_peak) s_emit_peak = s_mem_live;
    if (s_mem_live > s_mem_peak) {''')


def parse(stderr):
    stages, samples, other = [], [], []
    for line in stderr.splitlines(keepends=True):
        if line.startswith(b'S_EMIT_STAGE '):
            index, live, peak = map(int, line.split()[1:])
            if index != len(stages) or (index and peak < max(live, stages[-1]['live'])):
                raise ValueError('invalid phase report')
            stages.append(dict(stage=STAGES[index], live=live, preceding_peak=peak))
        elif line.startswith(b'S_EMIT_SAMPLE '):
            index, live = map(int, line.split()[1:])
            if index != len(samples):
                raise ValueError('invalid sample order')
            samples.append(live)
        else:
            other.append(line)
    if len(stages) != len(STAGES) or not samples:
        raise ValueError('missing emission phase measurements')
    profile = checked_profile(b''.join(other))
    if max(s['preceding_peak'] for s in stages) > profile['memory']['peak']:
        raise ValueError('phase peak exceeds global peak')
    return dict(stages=stages, function_entry_live=samples, **profile)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', required=True, type=Path)
    p.add_argument('--host-source', required=True, type=Path)
    p.add_argument('--source', required=True, type=Path)
    p.add_argument('--cc')
    p.add_argument('--policy', choices=POLICIES, action='append')
    p.add_argument('--json', required=True, type=Path)
    args = p.parse_args()
    cc = require_cc(args.cc)
    common = [cc, *C_FLAGS, '-O2', '-I', RUNTIME]
    if 'clang' in Path(cc).name:
        common += ['-Wno-unused-function']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), host_sha256=digest(args.host),
                  runtime_sha256=digest(RUNTIME_C), source=source_hashes(args.source), rows=[])
    with tempfile.TemporaryDirectory(prefix='sirius-emission-profile-') as td:
        root = Path(td)
        ordinary, measured = (executable_path(root / name) for name in ('ordinary', 'measured'))
        annotated, generated, runtime, output = (root / f'{name}.c' for name in ('annotated', 'instrumented', 'runtime', 'out'))
        run([*common, args.host, RUNTIME_C, *link_flags(cc), '-o', ordinary])
        run([ordinary, '--escape-report', '--compile-modules', args.host_source, 'main', annotated])
        generated.write_text(instrument_host(args.host.read_text(encoding='utf-8'), annotated.read_text(encoding='utf-8')), encoding='utf-8')
        runtime.write_text(instrument_runtime(RUNTIME_C.read_text(encoding='utf-8')), encoding='utf-8')
        run([*common, *MEMORY, *PROFILE, generated, runtime, *link_flags(cc), '-o', measured])
        for policy in dict.fromkeys(args.policy or ('dense', 'combined', 'reuse', 'combined-reuse')):
            run([ordinary, POLICIES[policy], args.source, 'main', output])
            reference = digest(output)
            rows = []
            for _ in range(2):
                result = run([measured, POLICIES[policy], args.source, 'main', output])
                if result.stdout or digest(output) != reference:
                    raise ValueError('instrumented output differs')
                rows.append(parse(result.stderr))
            if rows[0] != rows[1]:
                raise ValueError('nondeterministic phase profile')
            report['rows'].append(dict(policy=policy, output_sha256=reference, **rows[0]))
            print(policy, [(s['stage'], s['live'], s['preceding_peak']) for s in rows[0]['stages']], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
