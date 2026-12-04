#!/usr/bin/env python3
"""Last-use record field replacement: MIR legality, native ARC and CoW."""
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
        shutil.copyfile(DRIVERS / 'field_take_ir.sirius', root / 'Main.sirius')
        generated = root / 'driver.c'
        binary = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', generated)
        compile_rewrite_c(cc, generated, binary, RUNTIME_C)
        result = subprocess.run([str(binary)], capture_output=True, timeout=240)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'PASS field replacement MIR takes\n'), result
        print('PASS field replacement MIR: verifier, borrow stability, live and dead replacement', flush=True)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        measurements = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots']):
            run(compiler, *flags, DRIVERS / 'field_take.sirius', generated)
            compile_rewrite_c(cc, generated, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'PASS field replacement takes\n', b''), result
            compile_rewrite_c(cc, generated, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == b'PASS field replacement takes\n', result
            measurements.append(parse_profile(result.stderr))
        baseline, optimized, reuse = measurements
        assert optimized == reuse, measurements
        for counts in measurements:
            for kind in ('i64', 'array', 'dict', 'string'):
                assert counts[kind + '_new'] == counts[kind + '_free'], counts
        assert (optimized['i64_retain'], optimized['string_retain'], optimized['dict_retain']) == (14, 31, 7), measurements
        assert (optimized['i64_clone'], optimized['array_clone'], optimized['dict_clone']) == (0, 1, 0), measurements
        assert optimized['array_copied'] == 2 and optimized['alloc_calls'] == 58, measurements
        print('PASS field replacement source: ARC, nested updates, snapshots, slot reuse and exact counters', flush=True)


if __name__ == '__main__':
    main()
