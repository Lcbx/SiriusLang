#!/usr/bin/env python3
"""Consuming structural rewraps: MIR legality, recursive ownership, ARC and CoW."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME_C, compile_rewrite_c


def run(*args):
    return run_command([str(x) for x in args], capture_output=True, check=True, timeout=240)


def main():
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'rewrap_take_ir.sirius', root / 'Main.sirius')
        generated, direct, reused = root / 'driver.c', root / 'direct.c', root / 'reused.c'
        binary = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', generated)
        compile_rewrite_c(cc, generated, binary, RUNTIME_C)
        result = run_command([str(binary), str(direct), str(reused)], capture_output=True, timeout=240)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'PASS rewrap MIR takes\n', b''), result
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            build_runtime(cc, obj, flag)
        for path in (direct, reused):
            compile_rewrite_c(cc, path, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'text\ntext\n', b''), result
        print('PASS rewrap MIR: explicit consumption, live/borrowed copies, invalid transfers and slot reuse', flush=True)
        expected = b'PASS rewrap takes\n'
        measurements = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots'], ['--scope-drops']):
            run(compiler, *flags, DRIVERS / 'rewrap_take.sirius', generated)
            compile_rewrite_c(cc, generated, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == expected, result
            measurements.append(parse_profile(result.stderr))
        baseline, optimized, reuse, scope = measurements
        assert optimized == reuse, measurements
        for counts in measurements:
            for kind in ('i64', 'array', 'dict', 'string'):
                assert counts[kind + '_new'] == counts[kind + '_free'], counts
        # Eleven calls to check() borrow both managed union payload fields.
        # Each avoids one i64-array and one string retain/release pair.
        assert (optimized['i64_retain'], optimized['array_retain'], optimized['dict_retain'], optimized['string_retain']) == (9, 4, 1, 10), measurements
        assert optimized['alloc_calls'] == 93, measurements
        assert not any(optimized[kind + '_clone'] for kind in ('i64', 'array', 'dict')), measurements
        print('PASS rewrap source: unique/shared containers, managed keys, repeated children, nested optionals, ARC and exact counters', flush=True)


if __name__ == '__main__':
    main()
