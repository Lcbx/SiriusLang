#!/usr/bin/env python3
"""Consuming collection reads: checked/optional, unique/shared, ARC and reuse."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME_C, compile_rewrite_c


def run(*args, check=True):
    return run_command([str(x) for x in args], capture_output=True, check=check, timeout=240)


def main():
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'collection_extract_take_ir.sirius', root / 'Main.sirius')
        generated = root / 'driver.c'
        binary = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', generated)
        compile_rewrite_c(cc, generated, binary, RUNTIME_C)
        assert normalize_newlines(run(binary).stdout) == b'PASS collection extraction MIR takes\n'
        print('PASS extraction MIR: verifier, borrowed receivers, loan lifetimes, live receivers and managed keys', flush=True)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            build_runtime(cc, obj, flag)
        compile_rewrite_c(cc, DRIVERS / 'collection_extract_take_runtime.c', binary, audit)
        result = run(binary)
        assert (result.stdout, result.stderr) == (b'', b''), result
        # Exercise the same paths with profiling and require exact credit totals,
        # including null slots, shared misses and complete rewrap transfers.
        compile_rewrite_c(cc, DRIVERS / 'collection_extract_take_runtime.c', binary, profile)
        result = run(binary)
        assert not result.stdout, result
        counts = parse_profile(result.stderr)
        expected = {key: 0 for key in counts}
        expected.update(alloc_calls=18,
                        array_new=3, array_retain=2, array_release=5, array_free=3,
                        dict_new=3, dict_retain=2, dict_release=5, dict_free=3,
                        string_new=2, string_retain=19, string_release=21, string_free=2)
        assert counts == expected, (counts, expected)
        print('PASS runtime: exact counters, null/shared misses, duplicate children and full moves', flush=True)
        measurements = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots']):
            run(compiler, *flags, DRIVERS / 'collection_extract_take.sirius', generated)
            code = generated.read_text()
            if not flags:
                for helper in ('s_array_get_take', 's_dict_get_take'):
                    assert f'if (!{helper}(' in code, helper
                    assert f'value.has_value = {helper}(' in code, helper
                assert code.count('s_array_get_take(') == 5, code.count('s_array_get_take(')
                assert code.count('s_dict_get_take(') == 4, code.count('s_dict_get_take(')
            compile_rewrite_c(cc, generated, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'PASS collection extract takes\n', b''), result
            compile_rewrite_c(cc, generated, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == b'PASS collection extract takes\n', result
            measurements.append(parse_profile(result.stderr))
        baseline, optimized, reuse = measurements
        assert optimized == reuse, measurements
        for kind in ('i64', 'array', 'dict', 'string'):
            assert optimized[kind + '_new'] == optimized[kind + '_free'], measurements
        assert (optimized['i64_retain'], optimized['string_retain']) == (8, 8), measurements
        assert (optimized['i64_release'], optimized['string_release']) == (25, 52), measurements
        assert (optimized['array_retain'], optimized['dict_retain']) == (1, 1), measurements
        assert all(optimized[kind + '_clone'] == optimized[kind + '_copied'] == 0 for kind in ('i64', 'array', 'dict')), measurements
        assert optimized['alloc_calls'] == 90, measurements
        print(f'PASS extraction source: strings {baseline["string_retain"]} -> {optimized["string_retain"]}, '
              f'i64 arrays {baseline["i64_retain"]} -> {optimized["i64_retain"]}; ARC, shared fallback and reuse', flush=True)

        # Fatal checked reads keep their diagnostics, unlike optional misses.
        for body, helper, reason in (
            ('let a = ["item"]\n\tprint(a[!-2])', 's_array_get_take', 'index out of bounds'),
            ('let d = Dict[string, string]().insert("x", "item")\n\tprint(d[!"missing"])', 's_dict_get_take', 'missing dictionary key'),
        ):
            source = root / 'bad.sirius'
            source.write_text(f'def main() -> i64\n\t{body}\n\treturn 0\n', encoding='utf-8')
            for flags in (['--conservative-ownership'], [], ['--reuse-slots']):
                run(compiler, *flags, source, generated)
                if not flags:
                    assert f'if (!{helper}(' in generated.read_text()
                compile_rewrite_c(cc, generated, binary, audit)
                result = run(binary, check=False)
                assert (result.returncode, result.stdout, normalize_newlines(result.stderr)) == (1, b'', f'Sirius panic: {reason}\n'.encode()), result
        print('PASS consuming checked reads preserve failure diagnostics')


if __name__ == '__main__':
    main()
