#!/usr/bin/env python3
"""Locate the first maximum requested heap at a generated MIR label.

This records the most recently executed MIR label and the label observed at
function entry, not a full call stack or allocation backtrace. Runtime helpers
and post-call work inherit the most recently executed label.
Only temporary C copies are instrumented; do not use this build for timing.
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
from build_support import C_FLAGS, require_cc, link_flags
from project_paths import executable_path
from rewrite_paths import RUNTIME, RUNTIME_C

HEADER = '#include "sirius_rewrite_runtime.h"\n'
LABELS = '''extern int s_peak_current_function, s_peak_current_pc;
extern int s_peak_current_caller, s_peak_current_call_pc;
#undef S_MIR_FUNCTION
#undef S_MIR_LABEL
#define S_MIR_FUNCTION(function) enum { s_mir_function_id = (function) }; const int s_mir_caller_id = s_peak_current_function, s_mir_call_pc = s_peak_current_pc;
#define S_MIR_LABEL(instruction) L##instruction:; s_peak_current_function = s_mir_function_id; s_peak_current_pc = (instruction); s_peak_current_caller = s_mir_caller_id; s_peak_current_call_pc = s_mir_call_pc
'''


def replace_once(code, old, new):
    if code.count(old) != 1:
        raise ValueError(f'profile hook is not unique: {old}')
    return code.replace(old, new)


def instrument_runtime(code):
    code = replace_once(code, 'static uint64_t s_mem_live, s_mem_peak;', '''static uint64_t s_mem_live, s_mem_peak;
int s_peak_current_function = -1, s_peak_current_pc = -1;
int s_peak_current_caller = -1, s_peak_current_call_pc = -1;
static int s_peak_function = -1, s_peak_pc = -1, s_peak_caller = -1, s_peak_call_pc = -1;
static S_MemKind s_peak_kind;''')
    code = replace_once(code, 's_mem_peak = s_mem_live;', '''s_mem_peak = s_mem_live;
        s_peak_function = s_peak_current_function;
        s_peak_pc = s_peak_current_pc;
        s_peak_caller = s_peak_current_caller;
        s_peak_call_pc = s_peak_current_call_pc;
        s_peak_kind = kind;''')
    return replace_once(code, 'static void s_mem_report(void) {', '''static void s_mem_report(void) {
    fprintf(stderr, "S_HEAP_PEAK_LABEL %d %d %d %d %s\\n", s_peak_function, s_peak_pc, s_peak_caller, s_peak_call_pc, s_mem_names[s_peak_kind]);''')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', required=True, type=Path)
    p.add_argument('--host-source', type=Path, help='source graph reproducing host C; defaults to workload')
    p.add_argument('--source', required=True, type=Path)
    p.add_argument('--cc')
    p.add_argument('--json', required=True, type=Path)
    args = p.parse_args()
    cc = require_cc(args.cc)
    code = args.host.read_text(encoding='utf-8')
    common = [cc, *C_FLAGS, '-O2', '-I', RUNTIME]
    if 'clang' in Path(cc).name:
        common.append('-Wno-unused-function')
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), host_sha256=digest(args.host),
                  runtime_sha256=digest(RUNTIME_C), source=source_hashes(args.source), rows=[])
    with tempfile.TemporaryDirectory(prefix='sirius-peak-label-') as td:
        root = Path(td)
        ordinary, measured = (executable_path(root / name) for name in ('ordinary', 'measured'))
        annotated, generated, runtime, output = (root / f'{name}.c' for name in ('annotated', 'instrumented', 'runtime', 'out'))
        run([*common, args.host, RUNTIME_C, *link_flags(cc), '-o', ordinary])
        run([ordinary, '--escape-report', '--compile-modules', args.host_source or args.source, 'main', annotated])
        annotated_code = annotated.read_text(encoding='utf-8')
        plain, _ = parse_report(annotated_code)
        if plain != code:
            raise ValueError('host source does not reproduce the supplied C')
        names = {int(m[1]): m[2] for line in annotated_code.splitlines(keepends=True) if (m := FUNCTION.fullmatch(line))}
        generated.write_text(replace_once(code, HEADER, HEADER + LABELS), encoding='utf-8')
        runtime.write_text(instrument_runtime(RUNTIME_C.read_text(encoding='utf-8')), encoding='utf-8')
        run([*common, *MEMORY, *PROFILE, generated, runtime, *link_flags(cc), '-o', measured])
        for policy, flag in [('dense', '--compile-modules'), ('combined', '--compile-modules-combined-drops')]:
            run([ordinary, flag, args.source, 'main', output])
            reference = digest(output)
            rows = []
            for _ in range(2):
                result = run([measured, flag, args.source, 'main', output])
                if result.stdout or digest(output) != reference:
                    raise ValueError('instrumented output differs')
                matches = re.findall(rb'^S_HEAP_PEAK_LABEL (-?\d+) (-?\d+) (-?\d+) (-?\d+) (\w+)\n', result.stderr, re.M)
                if len(matches) != 1:
                    raise ValueError('missing or duplicate peak-label report')
                function, pc, caller, call_pc, kind = matches[0]
                function, pc, caller, call_pc = map(int, (function, pc, caller, call_pc))
                profile = checked_profile(re.sub(rb'^S_HEAP_PEAK_LABEL .*\n', b'', result.stderr, flags=re.M))
                site = f'S_MIR_LABEL({pc});\n'
                body = code.split(f'S_MIR_FUNCTION({function})\n', 1)[1].split('S_MIR_FUNCTION(', 1)[0] if function >= 0 else ''
                if function >= 0 and (function not in names or body.count(site) != 1):
                    raise ValueError('unrecognized peak label')
                statement = body.split(site, 1)[1].split('S_MIR_LABEL(', 1)[0].strip() if body else ''
                rows.append(dict(policy=policy, output_sha256=reference, function=function,
                                 name=names.get(function), pc=pc, allocation_kind=kind.decode(),
                                 statement=statement, caller=caller, caller_name=names.get(caller), call_pc=call_pc, **profile))
            if rows[0] != rows[1]:
                raise ValueError('nondeterministic peak-label profile')
            report['rows'].append(rows[0])
            print(policy, rows[0]['name'], pc, kind.decode(), profile['memory']['peak'], 'entry from', rows[0]['caller_name'], rows[0]['call_pc'], flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
