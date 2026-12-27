#!/usr/bin/env python3
"""Count result-inference replay in a temporary instrumented Sirius compiler.

Use a compiler and matching source tree. No probe is added to the committed
compiler; measurements are node visits, not elapsed time or allocator traffic.
"""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_prepared_declarations import checked_run, digest
from build_support import C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import RUNTIME, RUNTIME_C, SOURCE


def instrument_semantic(source):
    # Support the old restart-only checker as well as the bounded continuation.
    calls = [line for line in source.splitlines(keepends=True)
             if line.startswith('\t\t\tlet attempt = check_bodies(')]
    marker = '\t\t\tlet checked = attempt.checked\n'
    if len(calls) != 1 or source.count(marker) != 1:
        raise ValueError('result worklist probe sites no longer match')
    call = calls[0]
    if ', resume, ' in call:
        prefix_length = ('len(resume_references)' if ', resume, resume_references, ' in call
                         else 'len(resume[!0].references)')
        prefix = ('\t\t\tvar trace_prefix = 0\n'
                  '\t\t\tvar trace_resumed = 0\n'
                  '\t\t\tif len(resume) != 0\n'
                  f'\t\t\t\ttrace_prefix = {prefix_length}\n'
                  '\t\t\t\ttrace_resumed = 1\n')
    elif call.rstrip().endswith(', true, empty)'):
        prefix = '\t\t\tlet trace_prefix = 0\n\t\t\tlet trace_resumed = 0\n'
    else:
        raise ValueError('unknown result worklist attempt arguments')
    trace = ('\t\t\teprint("RESULT_ATTEMPT " + str(job.demand.target) + " " + '
             'str(len(checked.references)) + " " + '
             'str(environment.parsed.functions[!local].end - environment.parsed.functions[!local].start) + " " + '
             'str(attempt.demand.target) + " " + str(trace_prefix) + " " + str(trace_resumed))\n')
    return source.replace(call, prefix + call).replace(marker, marker + trace)


def summarize(stderr):
    counts = dict(attempts=0, completed=0, blocked=0, resumed=0,
                  completed_body_nodes=0, prefix_node_visits=0,
                  prepass_node_visits=0)
    for line in stderr.splitlines():
        fields = line.split()
        if len(fields) != 7 or fields[0] != b'RESULT_ATTEMPT':
            raise ValueError(f'unexpected trace output: {line!r}')
        target, done, size, dependency, prefix, resumed = map(int, fields[1:])
        if not (target >= 0 and 0 <= prefix <= done <= size and resumed in (0, 1)
                and (resumed or prefix == 0)
                and (done < size if dependency >= 0 else done == size)):
            raise ValueError(f'invalid trace row: {line!r}')
        counts['attempts'] += 1
        counts['resumed'] += resumed
        counts['prefix_node_visits'] += done - prefix
        counts['prepass_node_visits'] += size if not resumed else 0
        if dependency >= 0:
            counts['blocked'] += 1
        else:
            counts['completed'] += 1
            counts['completed_body_nodes'] += size
    counts['replayed_prefix_nodes'] = counts['prefix_node_visits'] - counts['completed_body_nodes']
    counts['replayed_prepass_nodes'] = counts['prepass_node_visits'] - counts['completed_body_nodes']
    if min(counts.values()) < 0:
        raise ValueError('incomplete or inconsistent successful trace')
    return counts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--compiler', type=Path, required=True)
    p.add_argument('--source', type=Path, default=SOURCE, help='matching compiler source directory')
    p.add_argument('--cc')
    p.add_argument('--json', type=Path, required=True)
    p.add_argument('module_root', type=Path)
    p.add_argument('entry')
    args = p.parse_args()
    cc = require_cc(args.cc)
    compiler = args.compiler.resolve()
    with tempfile.TemporaryDirectory(prefix='result-retry-trace-') as td:
        root = Path(td)
        source = root / 'src'
        source.mkdir()
        for path in args.source.glob('*.sirius'):
            shutil.copyfile(path, source / path.name)
        semantic = source / 'semantic.sirius'
        semantic.write_text(instrument_semantic(semantic.read_text(encoding='utf-8')), encoding='utf-8')
        generated = root / 'trace.c'
        binary = executable_path(root / 'trace')
        checked_run([compiler, '--compile-modules', source, 'main', generated])
        checked_run([cc, *C_FLAGS, '-Wno-unused-function', '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc), '-o', binary])
        plain, traced = root / 'plain-output.c', root / 'traced-output.c'
        command = ['--compile-modules', args.module_root.resolve(), args.entry]
        baseline = checked_run([compiler, *command, plain])
        result = checked_run([binary, *command, traced])
        if baseline.stdout != result.stdout or plain.read_bytes() != traced.read_bytes():
            raise RuntimeError('instrumented compiler did not reproduce uninstrumented output')
        counts = summarize(result.stderr)
        report = dict(compiler_sha256=digest(compiler), generated_sha256=digest(plain),
                      source_sha256={path.name: digest(path) for path in sorted(args.source.glob('*.sirius'))},
                      counts=counts)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    main()
