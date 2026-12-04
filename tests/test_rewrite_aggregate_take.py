#!/usr/bin/env python3
"""Last-use transfer of inline aggregate children: MIR, native ARC and counters."""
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
        shutil.copyfile(DRIVERS / 'aggregate_take_ir.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', driver_c)
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        variants = [root / f'{mode}.c' for mode in ('baseline', 'taken', 'reuse')]
        run(driver, *variants)
        expected = b'live\nmoved\nrepeat\nother\nunion\ngroup\n'
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        measurements = []
        program = executable_path(root / 'program')
        for generated in variants:
            compile_rewrite_c(cc, generated, program, audit)
            result = run(program)
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, program, profile)
            result = run(program)
            assert normalize_newlines(result.stdout) == expected, result
            measurements.append(parse_profile(result.stderr))
        before, after, reused = measurements
        # All eleven allocated strings survive exactly as long as needed;
        # one retained repeated field and one live input remain necessary.
        assert before['string_new'] == after['string_new'] == reused['string_new'] == 11, measurements
        assert before['string_free'] == after['string_free'] == reused['string_free'] == 11, measurements
        assert (before['string_retain'], after['string_retain'], reused['string_retain']) == (29, 3, 3), measurements
        assert (before['string_release'], after['string_release'], reused['string_release']) == (40, 14, 14), measurements
        print(f'PASS aggregate take: retain {before["string_retain"]} -> {after["string_retain"]}; '
              f'release {before["string_release"]} -> {after["string_release"]}; ARC and reuse')

        # Source lowering already emitted explicit drops for fresh containers
        # and nested records; the default pass must absorb those credits too.
        source = root / 'fresh.sirius'
        source.write_text('''rec Leaf(numbers: Array[i64], words: Array[string], counts: Dict[string, bool])
rec State(leaf: Leaf)
def main() -> i64
	let state = State(Leaf([1], ["word"], Dict[string, bool]()))
	print(state.leaf.numbers[!0])
	print(state.leaf.words[!0])
	print(len(state.leaf.counts))
	return 0
''', encoding='utf-8')
        measurements = []
        for flags in (['--conservative-ownership'], []):
            generated = root / 'fresh.c'
            run(compiler, *flags, source, generated)
            compile_rewrite_c(cc, generated, program, audit)
            result = run(program)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'1\nword\n0\n', b''), result
            compile_rewrite_c(cc, generated, program, profile)
            result = run(program)
            measurements.append(parse_profile(result.stderr))
        before, after = measurements
        for kind in ('i64', 'array', 'dict'):
            assert before[kind + '_retain'] > after[kind + '_retain'], measurements
            assert before[kind + '_new'] == after[kind + '_new'] == after[kind + '_free'], measurements
            assert before[kind + '_clone'] == after[kind + '_clone'] == 0, measurements
        print('PASS fresh nested constructors: ' + ', '.join(
            f'{kind} retains {before[kind + "_retain"]} -> {after[kind + "_retain"]}'
            for kind in ('i64', 'array', 'dict')))


if __name__ == '__main__':
    main()
