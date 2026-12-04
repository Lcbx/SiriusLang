#!/usr/bin/env python3
"""Consuming optional defaults: both edges, lazy fallback, ARC and slot reuse."""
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
        shutil.copyfile(DRIVERS / 'optional_default_take_ir.sirius', root / 'Main.sirius')
        generated, direct, reused = root / 'driver.c', root / 'direct.c', root / 'reused.c'
        binary = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', generated)
        compile_rewrite_c(cc, generated, binary, RUNTIME_C)
        result = subprocess.run([str(binary), str(direct), str(reused)], capture_output=True, timeout=240)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'PASS optional default MIR takes\n'), result
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        for path in (direct, reused):
            compile_rewrite_c(cc, path, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'present\nfallback\nbypass\n', b''), result
        print('PASS optional default MIR: both edges, restore empty value, live and borrowed operands', flush=True)
        expected = b'present\n1\nfallback\nmissing\n9\nfirst\nsecond\nlive\nlive\nborrow\n3\ninner absent\n'
        measurements = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots']):
            run(compiler, *flags, DRIVERS / 'optional_default_take.sirius', generated)
            compile_rewrite_c(cc, generated, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == expected, result
            measurements.append(parse_profile(result.stderr))
        baseline, optimized, reuse = measurements
        assert optimized == reuse, measurements
        for counts in measurements:
            for kind in ('i64', 'array', 'dict', 'string'):
                assert counts[kind + '_new'] == counts[kind + '_free'], counts
        assert optimized['string_retain'] < baseline['string_retain'], measurements
        assert (optimized['string_retain'], optimized['i64_retain']) == (3, 2), measurements
        assert optimized['alloc_calls'] == 11, measurements
        assert not any(optimized[kind + '_clone'] for kind in ('i64', 'array', 'dict')), measurements
        run(compiler, '--scope-drops', DRIVERS / 'optional_default_take.sirius', generated)
        compile_rewrite_c(cc, generated, binary, audit)
        result = run(binary)
        assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
        print('PASS optional default source: lazy fallback, nested optionals, ARC and slot reuse', flush=True)


if __name__ == '__main__':
    main()
