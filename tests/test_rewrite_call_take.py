#!/usr/bin/env python3
"""Last-use argument transfers: MIR validity, recursive calls, CoW and ARC."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c
from test_rewrite_early_drops import compare, run


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-call-take-') as tmp:
        root = Path(tmp)
        audited, profiled = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audited, ['-DSIRIUS_ARC_AUDIT']),
                            (profiled, ['-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'])):
            execute([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(path)])
        expected = b'129\n129\n130\n260\n134\n'
        (before, _), (after, _) = compare(compiler, cc, root, DRIVERS / 'call_take.sirius', expected, audited, profiled)
        assert before['i64_clone'] == 133 and before['i64_copied'] == 8911, before
        assert after['i64_clone'] == 1 and after['i64_copied'] == 129, after
        print('PASS consuming record argument: 133 -> 1 clones; recursion, repeated operands, live snapshot and ARC')
        # Two independent growing buffers; only the intentionally live snapshot
        # should force a clone. Single-argument transfer previously cloned the
        # second buffer on all 128 loop iterations.
        multi_expected = b'129\n129\n129\n130\n130\n'
        (before, _), (after, _) = compare(compiler, cc, root, DRIVERS / 'multi_take.sirius', multi_expected, audited, profiled)
        assert (before['i64_clone'], before['i64_copied']) == (258, 16770), before
        assert (after['i64_clone'], after['i64_copied']) == (1, 129), after
        print('PASS multiple consuming arguments: 258 -> 1 clones; independent buffers, live snapshot and ARC')
        # Scope-drop mode still uses ordinary calls with caller-side retention.
        generated = root / 'scope.c'
        program = executable_path(root / 'scope')
        run([compiler, '--scope-drops', DRIVERS / 'call_take.sirius', generated])
        compile_rewrite_c(cc, generated, program, audited)
        result = run([program])
        assert result.stdout.replace(b'\r\n', b'\n') == expected and not result.stderr, result
        # Default and explicit early-drop spellings must produce identical C.
        # A module entry exercises the linked lowering path independently.
        source = DRIVERS / 'multi_take.sirius'
        default_c, alias_c, baseline_c = (root / f'{mode}.c' for mode in ('default', 'alias', 'baseline'))
        for commands in (([source], ['--early-drops', source], ['--conservative-ownership', source]),
                         (['--compile-modules', root, 'Entry'],
                          ['--compile-modules-early-drops', root, 'Entry'],
                          ['--compile-modules-conservative-ownership', root, 'Entry'])):
            shutil.copyfile(source, root / 'Entry.sirius')
            for command, path in zip(commands, (default_c, alias_c, baseline_c)):
                run([compiler, *command, path])
            assert default_c.read_bytes() == alias_c.read_bytes()
            assert default_c.read_bytes() != baseline_c.read_bytes()
            for path in (default_c, baseline_c):
                compile_rewrite_c(cc, path, program, audited)
                result = run([program])
                assert result.stdout.replace(b'\r\n', b'\n') == multi_expected and not result.stderr, result
        print('PASS default and explicit early-drop C are identical for source and module CLI; conservative mode preserves results')
        # Compile and execute the hand-written typed MIR verification fixture.
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'call_take_ir.sirius', root / 'Main.sirius')
        generated = root / 'driver.c'
        program = executable_path(root / 'driver')
        run([compiler, '--compile-modules', root, 'Main', generated])
        compile_rewrite_c(cc, generated, program, audited)
        result = run([program])
        assert not result.stdout and not result.stderr, result
        print('PASS typed MIR: exact single/multiple transfers; repeated positions, borrowed aliases, invalid positions, duplicate credits and empty metadata; must/may facts at joins and slot 64')


if __name__ == '__main__':
    main()
