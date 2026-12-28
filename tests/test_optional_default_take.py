#!/usr/bin/env python3
"""Consuming optional defaults: both edges, lazy fallback, ARC and slot reuse."""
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
    driver = cache.rewrite_driver('optional-default-take-ir', DRIVERS / 'optional_default_take_ir.sirius', extra_modules=MODULES, translation_timeout=240)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        generated, direct, reused = root / 'driver.c', root / 'direct.c', root / 'reused.c'
        binary = executable_path(root / 'driver')
        result = run_command([str(driver), str(direct), str(reused)], capture_output=True, timeout=240)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'PASS optional default MIR takes\n'), result
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            build_runtime(cc, obj, flag)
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
