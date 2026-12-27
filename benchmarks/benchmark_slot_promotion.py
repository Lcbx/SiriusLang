#!/usr/bin/env python3
"""Compare dense and reused native hosts at identical output policies.

Builds are parallel, translations serial. Linux also uses the existing stack
probe; Windows can test explicit PE stack reserves without a watermark.
Other platforms use an ordinary executable.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import platform
import re
import signal
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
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


def pe_stack_reserve(path):
    """Read SizeOfStackReserve from a PE32 or PE32+ optional header."""
    with path.open('rb') as binary:
        dos = binary.read(64)
        if len(dos) != 64 or dos[:2] != b'MZ':
            raise ValueError(f'{path}: missing DOS header')
        binary.seek(struct.unpack_from('<I', dos, 60)[0])
        coff = binary.read(24)
        if len(coff) != 24 or coff[:4] != b'PE\0\0':
            raise ValueError(f'{path}: missing PE header')
        size = struct.unpack_from('<H', coff, 20)[0]
        optional = binary.read(size)
        if len(optional) != size or size < 2:
            raise ValueError(f'{path}: truncated PE optional header')
        magic = struct.unpack_from('<H', optional)[0]
        fmt = {0x10b: '<I', 0x20b: '<Q'}.get(magic)
        if fmt is None or size < 72 + struct.calcsize(fmt):
            raise ValueError(f'{path}: unsupported PE optional header')
        return struct.unpack_from(fmt, optional, 72)[0]


def windows_constrained_stack(cc, flags, objects, directory, mode, reference, output, limits):
    """Relink identical native objects with verified stack reserve sizes.

    Do not classify arbitrary crashes as stack overflow. Windows reports
    STATUS_STACK_OVERFLOW (0xc00000fd); normalize signed/unsigned exit codes.
    """
    results = {}
    for kib in limits:
        binary = executable_path(directory / f'stack-{kib}')
        reserve = kib * 1024
        run([cc, *flags, *objects, *link_flags(cc, stack_reserve_bytes=reserve), '-o', binary])
        actual = pe_stack_reserve(binary)
        if actual != reserve:
            raise RuntimeError(f'{binary}: expected stack reserve {reserve}, got {actual}')
        output.unlink(missing_ok=True)
        result = subprocess.run([str(x) for x in (binary, option(mode), SOURCE, 'main', output)],
                                capture_output=True, timeout=300)
        if result.returncode == 0:
            if result.stdout or result.stderr or output.read_bytes() != reference.read_bytes():
                raise RuntimeError(f'{binary}, {mode}: constrained output mismatch at {kib} KiB')
            status = 'fixed point'
        elif (result.returncode & 0xffffffff) == 0xc00000fd:
            status = 'STATUS_STACK_OVERFLOW'
        else:
            raise RuntimeError(f'{binary}, {mode}: unexpected constrained result: {result}')
        results[str(kib)] = {'reserve_bytes': actual, 'result': status}
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--compiler', type=Path, required=True)
    p.add_argument('--cc', action='append', required=True)
    p.add_argument('--optimization', choices=('0', '2'), action='append')
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--stack-limit-kib', type=int, action='append',
                   help='Linux main-thread limit or Windows PE stack reserve; repeat for multiple sizes')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1 or args.jobs < 1:
        p.error('repeats and jobs must be positive')
    ccs = list(dict.fromkeys(require_cc(cc) for cc in args.cc))
    opts = list(dict.fromkeys(args.optimization or ('0', '2')))
    stack = platform.system() == 'Linux' and platform.machine() in ('x86_64', 'aarch64')
    windows = platform.system() == 'Windows'
    limits = list(dict.fromkeys(args.stack_limit_kib or ()))
    if limits and (not (stack or windows) or any(kib < 1 for kib in limits)):
        p.error('stack limits require Linux x86_64/aarch64 or Windows and positive KiB values')
    if windows and any(kib % 64 for kib in limits):
        p.error('Windows stack reserves must be multiples of 64 KiB')
    compiler = args.compiler.resolve()
    report = {'platform': platform.platform(), 'machine': platform.machine(),
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'stack_probe_sha256': digest(ROOT / 'benchmarks/frames/stack_probe.c') if stack else None,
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
                     ROOT / 'benchmarks/frames/stack_probe.c', '-pthread', *link_flags(cc), '-o', binary])
                frames = []
                for line in obj.with_suffix('.su').read_text().splitlines():
                    name, size, kind = line.rsplit('\t', 2)
                    frames.append({'function': name.split(':')[-1], 'bytes': int(size), 'kind': kind})
                row['largest_reported_frames'] = sorted(frames, key=lambda x: -x['bytes'])[:5]
            elif windows and limits:
                # Relink the same objects for every stack reservation.
                objects = (directory / 'compiler.o', directory / 'runtime.o')
                for source, obj in zip((references[mode], RUNTIME_C), objects):
                    run([cc, *flags, '-I', RUNTIME, '-c', source, '-o', obj])
                run([cc, *flags, *objects, *link_flags(cc), '-o', binary])
                row['default_pe_stack_reserve_bytes'] = pe_stack_reserve(binary)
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
            elif windows and limits:
                directory = binary.parent
                row['pe_stack_reserves_KiB'] = windows_constrained_stack(
                    row['cc'], row['flags'], (directory / 'compiler.o', directory / 'runtime.o'),
                    directory, row['host_layout'], references[row['host_layout']],
                    root / 'out.c', limits)
            report['builds'].append(row)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
