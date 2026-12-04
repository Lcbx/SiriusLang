#!/usr/bin/env python3
"""Repeated operands in constructor and call position-based transfers."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c


def run(*args):
    return subprocess.run([str(x) for x in args], capture_output=True, check=True, timeout=240)


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'repeated_take_ir.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', driver_c)
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        variants = [root / f'{mode}.c' for mode in ('baseline', 'taken', 'reuse', 'first')]
        run(driver, *variants)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        program = executable_path(root / 'program')

        def measure(generated, expected):
            compile_rewrite_c(cc, generated, program, audit)
            result = run(program)
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, program, profile)
            result = run(program)
            assert normalize_newlines(result.stdout) == expected, result
            counts = parse_profile(result.stderr)
            for kind in ('i64', 'array', 'dict', 'string'):
                assert counts[kind + '_new'] == counts[kind + '_free'], counts
            return counts

        before, after, reused, first = (measure(path, b'30\n30\n6\n') for path in variants)
        assert (before['i64_clone'], after['i64_clone']) == (4, 3), (before, after)
        assert before['i64_retain'] == after['i64_retain'] + 1, (before, after)
        assert after == reused == first, (after, reused, first)
        print(f'PASS repeated direct call: {before["i64_retain"]} -> {after["i64_retain"]} retains, '
              f'{before["i64_clone"]} -> {after["i64_clone"]} clones; first/last positions, live snapshot, ARC and reuse')

        generated = root / 'source.c'
        counts = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots'], ['--scope-drops']):
            run(compiler, *flags, DRIVERS / 'repeated_take.sirius', generated)
            counts.append(measure(generated, b'PASS repeated operands\n'))
        baseline, optimized, reuse, scope = counts
        assert optimized == reuse, counts
        assert optimized['i64_retain'] == 9 and optimized['string_retain'] == 5, counts
        assert optimized['i64_clone'] == 4, counts
        print(f'PASS repeated source operands: {baseline["i64_retain"]} -> {optimized["i64_retain"]} array retains, '
              f'{baseline["string_retain"]} -> {optimized["string_retain"]} string retains; mixed ABI, snapshots and scope drops')


if __name__ == '__main__':
    main()
