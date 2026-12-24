#!/usr/bin/env python3
"""Inferred borrowed conventions and stable field projections."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import require_assertions, build_runtime
require_assertions()
from build_support import ARC_FLAGS, BuildCache, require_cc
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_rewrite_early_drops import compare, run


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-borrows-') as tmp:
        root = Path(tmp)
        audited, profiled = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audited, ['-DSIRIUS_ARC_AUDIT']),
                            (profiled, ['-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'])):
            build_runtime(cc, path, *flags)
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
        for name in ('borrows_ir', 'ownership_worklist_ir', 'borrows_cfg_ir', 'loan_intervals_ir', 'borrow_propagation_ir', 'borrow_paths_ir', 'flow_slots_ir'):
            program = cache.rewrite_driver('specialized-test', DRIVERS / (name + '.sirius'),
                                           extra_modules=MODULES, runtime_flags=ARC_FLAGS, translation_timeout=240)
            result = run([program])
            assert not result.stdout and not result.stderr, result
            print(f'PASS {name}: typed borrow contracts and negative verifier cases')


if __name__ == '__main__':
    main()
