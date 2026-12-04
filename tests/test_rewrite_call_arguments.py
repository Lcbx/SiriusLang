#!/usr/bin/env python3
"""Direct source argument slots, repeated transfer positions and evaluation order."""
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
    source = DRIVERS / 'call_arguments.sirius'
    expected = b'30\n31\n11\n4\n7\n30\n8\n9\n30\n12\n12\n12\n'
    with tempfile.TemporaryDirectory(prefix='rewrite-call-arguments-') as td:
        root = Path(td)
        audited, profiled = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audited, ['-DSIRIUS_ARC_AUDIT']),
                            (profiled, ['-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE'])):
            execute([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(path)])
        generated = root / 'program.c'
        program = executable_path(root / 'program')
        measurements = []
        for mode in ([], ['--reuse-slots'], ['--conservative-ownership'], ['--scope-drops']):
            run([compiler, *mode, source, generated])
            compile_rewrite_c(cc, generated, program, audited)
            result = run([program])
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, program, profiled)
            result = run([program])
            assert normalize_newlines(result.stdout) == expected, result
            measurements.append(parse_profile(result.stderr))
        default, reused, conservative, scoped = measurements
        assert default == reused and conservative == scoped, measurements
        assert (default['i64_retain'], default['i64_clone']) == (14, 12), default
        assert (conservative['i64_retain'], conservative['i64_clone']) == (58, 15), conservative
        print('PASS direct managed arguments: repeated ownership, live snapshots, conversion, mixed ABI, '
              'computed argument order and shadowing; four modes and balanced ARC')
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'call_arguments_ir.sirius', root / 'Main.sirius')
        run([compiler, '--compile-modules', root, 'Main', generated])
        compile_rewrite_c(cc, generated, program, audited)
        result = run([program, source])
        assert not result.stdout and not result.stderr, result
        print('PASS source MIR: repeated bare names share slot zero; one last-use position, '
              'no live/mixed transfers, distinct converted slot')


if __name__ == '__main__':
    main()
