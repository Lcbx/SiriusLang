#!/usr/bin/env python3
"""Scalar field scheduling: native results, CoW and MIR motion barriers."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c
from test_rewrite_early_drops import run


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    expected = b'13\n11\n104\n7\n6\n7\n16\n16\n1\n'
    with tempfile.TemporaryDirectory(prefix='rewrite-scalar-fields-') as td:
        root = Path(td)
        runtime, generated = root / 'profile.o', root / 'program.c'
        binary = executable_path(root / 'program')
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE',
                 '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(runtime)])
        counts = []
        for flags in ([], ['--reuse-slots'], ['--conservative-ownership'], ['--scope-drops']):
            run([compiler, *flags, DRIVERS / 'scalar_projection.sirius', generated])
            compile_rewrite_c(cc, generated, binary, runtime)
            result = run([binary])
            assert normalize_newlines(result.stdout) == expected, result
            profile = parse_profile(result.stderr)
            for kind in ('i64', 'array', 'dict', 'string'):
                assert profile[kind + '_new'] == profile[kind + '_free'], profile
            counts.append(profile)
        default, reused, conservative, scoped = counts
        assert default == reused, counts
        # Pre-scheduling default: six clones, six retains. Two local records
        # now transfer their arrays; real snapshots and borrowed parameters
        # still require four clones. Permit further safe optimization.
        assert default['i64_clone'] <= 4 and default['i64_retain'] <= 4, counts
        assert default['i64_clone'] < conservative['i64_clone'], counts
        print('PASS scalar projections: native outputs, mutation/branch barriers, '
              'borrowed receivers, live snapshots, ARC and CoW budget')
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'scalar_projection_ir.sirius', root / 'Main.sirius')
        run([compiler, '--compile-modules', root, 'Main', generated])
        compile_rewrite_c(cc, generated, binary, runtime)
        result = run([binary])
        assert not result.stdout, result
        parse_profile(result.stderr)
        print('PASS scalar projection MIR: multi-read scheduling, lexical ranges, '
              'write/read/CFG barriers and live loan protection')


if __name__ == '__main__':
    main()
