#!/usr/bin/env python3
"""Compare dense and reused native hosts at identical output policies.

Builds are parallel, translations serial. Linux also uses the existing stack
probe; other platforms use an ordinary executable and report no watermark.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import platform
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from build_support import C_FLAGS, link_flags, require_cc
from project_paths import ROOT, executable_path
from rewrite_paths import RUNTIME, RUNTIME_C, SOURCE

MODES = ('default', 'reuse-slots')


def option(mode):
    return '--compile-modules' + ('' if mode == 'default' else '-' + mode)


def run(command, **kwargs):
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=300, **kwargs)
    if result.returncode:
        raise RuntimeError(f'{command}: {result.returncode}\n{result.stderr.decode(errors="replace")}')
    return result


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def constrained_stack(binary, mode, reference, output, limits):
    """Run the same ordinary compiler on a constrained main-thread stack."""
    import resource  # Linux only
    results = {}
    for kib in limits:
        def limit():
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            _, hard = resource.getrlimit(resource.RLIMIT_STACK)
            resource.setrlimit(resource.RLIMIT_STACK, (kib * 1024, hard))
        output.unlink(missing_ok=True)
        result = subprocess.run([str(x) for x in (binary, option(mode), SOURCE, 'main', output)],
                                capture_output=True, timeout=300, preexec_fn=limit,
                                env=dict(os.environ, SIRIUS_STACK_DIRECT='1'))
        if result.returncode == 0:
            if result.stdout or result.stderr or output.read_bytes() != reference.read_bytes():
                raise RuntimeError(f'{binary}, {mode}: constrained output mismatch at {kib} KiB')
            results[str(kib)] = 'fixed point'
        elif result.returncode == -signal.SIGSEGV:
            results[str(kib)] = 'SIGSEGV'
        else:
            raise RuntimeError(f'{binary}, {mode}: unexpected constrained result: {result}')
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--compiler', type=Path, required=True)
    p.add_argument('--cc', action='append', required=True)
    p.add_argument('--optimization', choices=('0', '2'), action='append')
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--stack-limit-kib', type=int, action='append',
                   help='optional Linux main-thread stack limit, repeat for multiple limits')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1 or args.jobs < 1:
        p.error('repeats and jobs must be positive')
    ccs = list(dict.fromkeys(require_cc(cc) for cc in args.cc))
    opts = list(dict.fromkeys(args.optimization or ('0', '2')))
    stack = platform.system() == 'Linux' and platform.machine() in ('x86_64', 'aarch64')
    limits = list(dict.fromkeys(args.stack_limit_kib or ()))
    if limits and (not stack or any(kib < 1 for kib in limits)):
        p.error('stack limits require Linux x86_64/aarch64 and positive KiB values')
    compiler = args.compiler.resolve()
    report = {'platform': platform.platform(), 'machine': platform.machine(),
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'stack_probe_sha256': digest(ROOT / 'tools/stack_probe.c') if stack else None,
              'sources': {s.name: digest(s) for s in sorted(SOURCE.glob('*.sirius'))},
              'repeats': args.repeats, 'reference': {}, 'builds': []}
    with tempfile.TemporaryDirectory(prefix='sirius-promotion-') as td:
        root = Path(td)
        references = {}
        for mode in MODES:
            path = root / (mode + '.c')
            run([compiler, option(mode), SOURCE, 'main', path])
            references[mode] = path
            report['reference'][mode] = {'sha256': digest(path), 'bytes': path.stat().st_size}
        configs = [(cc, opt, mode) for cc in ccs for opt in opts for mode in MODES]

        def build(item):
            index, (cc, opt, mode) = item
            directory = root / str(index)
            directory.mkdir()
            binary = executable_path(directory / 'compiler')
            flags = [f'-O{opt}' if x == '-O0' else x for x in C_FLAGS]
            if 'clang' in Path(cc).name:
                flags.append('-Wno-unused-function')
            version = run([cc, '--version']).stdout.decode().splitlines()[0]
            row = {'cc': cc, 'version': version, 'flags': flags, 'host_layout': mode,
                   'optimization': opt, 'timings_seconds': {m: [] for m in MODES}}
            if stack:
                obj = directory / 'compiler.o'
                run([cc, *flags, '-fstack-usage', '-Dmain=sirius_program_main',
                     '-I', RUNTIME, '-c', references[mode], '-o', obj])
                run([cc, *flags, '-I', RUNTIME, obj, RUNTIME_C,
                     ROOT / 'tools/stack_probe.c', '-pthread', *link_flags(cc), '-o', binary])
                frames = []
                for line in obj.with_suffix('.su').read_text().splitlines():
                    name, size, kind = line.rsplit('\t', 2)
                    frames.append({'function': name.split(':')[-1], 'bytes': int(size), 'kind': kind})
                row['largest_reported_frames'] = sorted(frames, key=lambda x: -x['bytes'])[:5]
            else:
                run([cc, *flags, '-I', RUNTIME, references[mode], RUNTIME_C,
                     *link_flags(cc), '-o', binary])
            row['binary_bytes'] = binary.stat().st_size
            print('built', version, opt, mode, flush=True)
            return binary, row

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            builds = list(pool.map(build, enumerate(configs)))
        direct_env = dict(os.environ, SIRIUS_STACK_DIRECT='1')
        probe_env = dict(os.environ)
        probe_env.pop('SIRIUS_STACK_DIRECT', None)

        def translate(binary, mode, env):
            output = root / 'out.c'
            output.unlink(missing_ok=True)
            start = time.perf_counter()
            result = run([binary, option(mode), SOURCE, 'main', output], env=env)
            elapsed = time.perf_counter() - start
            if result.stdout or output.read_bytes() != references[mode].read_bytes():
                raise RuntimeError(f'{binary}, {mode}: output mismatch')
            return elapsed, result.stderr

        for iteration in range(args.repeats):
            order = builds if iteration % 2 == 0 else list(reversed(builds))
            for binary, row in order:
                for mode in (MODES if iteration % 2 == 0 else MODES[::-1]):
                    elapsed, stderr = translate(binary, mode, direct_env)
                    if stderr:
                        raise RuntimeError(f'unexpected stderr: {stderr!r}')
                    row['timings_seconds'][mode].append(elapsed)
                    print(row['version'], row['optimization'], row['host_layout'], mode,
                          f'{elapsed:.3f}s', flush=True)
        for binary, row in builds:
            if stack:
                _, stderr = translate(binary, row['host_layout'], probe_env)
                match = re.fullmatch(rb'STACK touched_extent=(\d+) capacity=(\d+)\n', stderr)
                if not match:
                    raise RuntimeError(f'unexpected stack probe output: {stderr!r}')
                row['stack_write_extent_bytes'] = int(match[1])
                row['stack_probe_capacity_bytes'] = int(match[2])
                if limits:
                    row['main_stack_limits_KiB'] = constrained_stack(
                        binary, row['host_layout'], references[row['host_layout']],
                        root / 'out.c', limits)
            report['builds'].append(row)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
