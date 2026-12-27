#!/usr/bin/env python3
"""Measure native compiler stack writes on Linux, without ARC or frame instrumentation."""
import argparse
import hashlib
import json
import platform
import os
import signal
import re
import subprocess
import tempfile
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import C_FLAGS, require_cc
from project_paths import ROOT
from rewrite_paths import RUNTIME, RUNTIME_C, SOURCE

MODES = ('default', 'reuse-slots', 'combined-drops', 'combined-reuse')


def run(args):
    return subprocess.run([str(x) for x in args], check=True, capture_output=True, timeout=240)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path, required=True)
    p.add_argument('--optimization', choices=('0', '2'), default='0')
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if platform.system() != 'Linux' or platform.machine() not in ('x86_64', 'aarch64') or args.repeats < 1:
        p.error('requires Linux x86_64/aarch64 and positive repeats')
    import resource  # Linux only; keep --help available on other platforms.
    cc = require_cc(args.cc)
    compiler = args.compiler.resolve()
    flags = [f'-O{args.optimization}' if x == '-O0' else x for x in C_FLAGS]
    if 'clang' in Path(cc).name:
        flags.append('-Wno-unused-function')
    report = {'platform': platform.platform(), 'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'flags': flags, 'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'probe_sha256': digest(ROOT / 'benchmarks/frames/stack_probe.c'), 'modes': {}}
    with tempfile.TemporaryDirectory(prefix='sirius-stack-') as td:
        root = Path(td)
        for mode in MODES:
            option = '--compile-modules' + ('' if mode == 'default' else '-' + mode)
            generated = root / (mode + '.c')
            run([compiler, option, SOURCE, 'main', generated])
            obj, binary, output = root / (mode + '.o'), root / mode, root / 'out.c'
            run([cc, *flags, '-fstack-usage', '-Dmain=sirius_program_main', '-I', RUNTIME, '-c', generated, '-o', obj])
            run([cc, *flags, '-I', RUNTIME, obj, RUNTIME_C, ROOT / 'benchmarks/frames/stack_probe.c', '-pthread', '-lm', '-o', binary])
            frames = []
            for line in obj.with_suffix('.su').read_text().splitlines():
                name, size, kind = line.rsplit('\t', 2)
                frames.append({'function': name.split(':')[-1], 'bytes': int(size), 'kind': kind})
            extent = []
            for _ in range(args.repeats):
                output.unlink(missing_ok=True)
                result = run([binary, option, SOURCE, 'main', output])
                match = re.fullmatch(rb'STACK touched_extent=(\d+) capacity=(\d+)\n', result.stderr)
                if not match or result.stdout or output.read_bytes() != generated.read_bytes():
                    raise RuntimeError(f'{mode}: unexpected output: {result.stderr!r}')
                extent.append(int(match[1]))
            # Complement the write watermark with real main-thread stack
            # limits. A SIGSEGV under a lower limit is not itself a proof of
            # stack overflow; the same binary must succeed at larger limits.
            constrained = {}
            for kib in (512, 2048, 4096):
                def limit():
                    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
                    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
                    resource.setrlimit(resource.RLIMIT_STACK, (kib * 1024, hard))
                output.unlink(missing_ok=True)
                result = subprocess.run([str(x) for x in (binary, option, SOURCE, 'main', output)],
                                        capture_output=True, timeout=240, preexec_fn=limit,
                                        env=dict(os.environ, SIRIUS_STACK_DIRECT='1'))
                if result.returncode == 0:
                    if result.stdout or result.stderr or output.read_bytes() != generated.read_bytes():
                        raise RuntimeError(f'{mode}: constrained output mismatch at {kib} KiB')
                    constrained[str(kib)] = 'fixed point'
                elif result.returncode == -signal.SIGSEGV and kib < 4096:
                    constrained[str(kib)] = 'SIGSEGV'
                else:
                    raise RuntimeError(f'{mode}: unexpected constrained result at {kib} KiB: {result}')
            report['modes'][mode] = {'c_sha256': digest(generated), 'touched_extent_bytes': extent,
                                     'capacity_bytes': int(match[2]), 'main_stack_limits_KiB': constrained,
                                     'largest_static_frames': sorted(frames, key=lambda x: -x['bytes'])[:10]}
            print(mode, extent, constrained, report['modes'][mode]['largest_static_frames'][0], flush=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
