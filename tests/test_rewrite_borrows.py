#!/usr/bin/env python3
"""Inferred borrowed conventions and stable field projections."""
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
    with tempfile.TemporaryDirectory(prefix='rewrite-borrows-') as tmp:
        root = Path(tmp)
        audited, profiled = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audited, ['-DSIRIUS_ARC_AUDIT']),
                            (profiled, ['-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'])):
            execute([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(path)])
        expected = b'320\n5\n2\n3\n3\n4\n'
        (before, _), (after, _) = compare(compiler, cc, root, DRIVERS / 'borrows.sirius', expected, audited, profiled)
        assert after['i64_retain'] < before['i64_retain'], (before, after)
        assert after['string_retain'] < before['string_retain'], (before, after)
        print('PASS recursive reads, nested fields, consuming forwarding, owned return and snapshots; '
              f'array retains {before["i64_retain"]} -> {after["i64_retain"]}, '
              f'string retains {before["string_retain"]} -> {after["string_retain"]}')
        expected = b'5120\n2\n3\n23\n22\n22\n86\n'
        (before, _), (after, _) = compare(compiler, cc, root, DRIVERS / 'borrows_cfg.sirius', expected, audited, profiled)
        # Previous block-local inference used 87 array and 78 string retains.
        assert after['i64_retain'] <= 17 and after['string_retain'] <= 17, after
        assert after['i64_clone'] == 2 and after['i64_copied'] == 4, after
        print('PASS cross-block loans: stable loops, sibling writes, refreshed loans, snapshots; '
              f'array retains {before["i64_retain"]} -> {after["i64_retain"]}, '
              f'string retains {before["string_retain"]} -> {after["string_retain"]}')
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        for name in ('borrows_ir', 'borrows_cfg_ir', 'borrow_propagation_ir', 'borrow_paths_ir', 'flow_slots_ir'):
            shutil.copyfile(DRIVERS / (name + '.sirius'), root / 'Main.sirius')
            generated = root / 'driver.c'
            program = executable_path(root / 'driver')
            run([compiler, '--compile-modules', root, 'Main', generated])
            compile_rewrite_c(cc, generated, program, audited)
            result = run([program])
            assert not result.stdout and not result.stderr, result
            print(f'PASS {name}: typed borrow contracts and negative verifier cases')


if __name__ == '__main__':
    main()
