#!/usr/bin/env python3
"""Repeated operands in constructor and call position-based transfers."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, compile_rewrite_c


def run(*args):
    return run_command([str(x) for x in args], capture_output=True, check=True, timeout=240)


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    driver = cache.rewrite_driver('repeated-take-ir', DRIVERS / 'repeated_take_ir.sirius', extra_modules=MODULES, translation_timeout=240)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        variants = [root / f'{mode}.c' for mode in ('baseline', 'taken', 'reuse', 'first')]
        run(driver, *variants)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            build_runtime(cc, obj, flag)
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
