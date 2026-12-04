#!/usr/bin/env python3
"""Last-use array literal, indexed assignment and inline field update transfers."""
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
        shutil.copyfile(DRIVERS / 'collection_update_take_ir.sirius', root / 'Main.sirius')
        generated = root / 'driver.c'
        binary = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', generated)
        compile_rewrite_c(cc, generated, binary, RUNTIME_C)
        assert normalize_newlines(run(binary).stdout) == b'PASS collection update MIR takes\n'
        print('PASS collection update MIR: distinct credits, borrowed operands, invalid takes and use after consume', flush=True)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        measurements = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots']):
            run(compiler, *flags, DRIVERS / 'collection_update_take.sirius', generated)
            if not flags:
                code = generated.read_text()
                assert 's_array_make_take(' in code
                assert 's_array_set_item_take(' in code
                assert ' = s_array_append_item_take(receiver,' in code
                for takes in ('true, true', 'true, false', 'false, true'):
                    assert any('s_dict_insert_entries_take(receiver,' in line and takes in line for line in code.splitlines()), takes
            compile_rewrite_c(cc, generated, binary, audit)
            result = run(binary)
            assert (normalize_newlines(result.stdout), result.stderr) == (b'PASS collection update takes\n', b''), result
            compile_rewrite_c(cc, generated, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == b'PASS collection update takes\n', result
            measurements.append(parse_profile(result.stderr))
        baseline, optimized, reuse = measurements
        assert optimized == reuse, measurements
        for kind in ('i64', 'array', 'dict', 'string'):
            assert optimized[kind + '_new'] == optimized[kind + '_free'], measurements
        assert (optimized['i64_retain'], optimized['string_retain']) == (27, 29), measurements
        assert (optimized['i64_clone'], optimized['array_clone'], optimized['dict_clone']) == (0, 2, 1), measurements
        assert optimized['alloc_calls'] == 63, measurements
        assert (optimized['array_copied'], optimized['dict_copied']) == (5, 1), measurements
        print(f'PASS collection update takes: strings {baseline["string_retain"]} -> {optimized["string_retain"]}, '
              f'i64 arrays {baseline["i64_retain"]} -> {optimized["i64_retain"]}; ARC, CoW and reuse', flush=True)


if __name__ == '__main__':
    main()
