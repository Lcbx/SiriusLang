#!/usr/bin/env python3
"""Conservative typed ownership elaboration, verifier kills and native ARC."""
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


def run(command, expected=b''):
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=240)
    assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result


def main():
    cache = BuildCache(require_cc())
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-ownership-ir-') as tmp:
        root = Path(tmp)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'ownership_ir_test_driver.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        generated = root / 'expanded.c'
        direct = root / 'direct.c'
        values = root / 'values.c'
        returns = root / 'returns.c'
        overwrites = root / 'overwrites.c'
        program = executable_path(root / 'program')
        audited = root / 'runtime.o'
        profiled = root / 'profiled.o'
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cache.cc, driver_c, driver, RUNTIME_C)
        run([driver, generated, direct, values, returns, overwrites], b'PASS ownership IR\n')
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_OWNERSHIP_PROFILE', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(profiled)])
        for path, expected, clones in [(generated, b'1\n1\n', 1), (direct, b'2\n1\n', 0)]:
            code = path.read_text()
            assert 's_array_i64_append_take(receiver,' in code and 's_dict_insert(receiver,' in code
            assert 's_array_i64_append_take(s_array_i64_retain(' not in code
            assert 's_dict_insert(s_dict_retain(' not in code
            compile_rewrite_c(cache.cc, path, program, audited)
            run([program], expected)
            compile_rewrite_c(cache.cc, path, program, profiled)
            result = subprocess.run([program], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout)) == (0, expected), result
            counts = parse_profile(result.stderr)
            assert counts['i64_clone'] == counts['dict_clone'] == clones, counts
            assert counts['i64_retain'] == counts['dict_retain'] == clones, counts
        compile_rewrite_c(cache.cc, values, program, audited)
        run([program], b'old\nold\n')
        compile_rewrite_c(cache.cc, values, program, profiled)
        result = subprocess.run([program], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'old\nold\n'), result
        counts = parse_profile(result.stderr)
        # Ten string retains from explicit copies, constructors and field reads.
        # Moves and drops must add none, and all owned children must be released.
        assert counts['string_new'] == counts['string_free'] == 3, counts
        assert counts['string_retain'] == 10 and counts['string_release'] == 13, counts
        for kind in ('i64', 'array', 'dict'):
            assert counts[f'{kind}_new'] == counts[f'{kind}_free'] == 1, counts
            assert counts[f'{kind}_retain'] == 1 and counts[f'{kind}_release'] == 2, counts
            assert counts[f'{kind}_clone'] == 0, counts
        compile_rewrite_c(cache.cc, overwrites, program, audited)
        run([program], b'new\nnew\n')
        compile_rewrite_c(cache.cc, overwrites, program, profiled)
        result = subprocess.run([program], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'new\nnew\n'), result
        counts = parse_profile(result.stderr)
        assert counts['string_new'] == counts['string_free'] == 3, counts
        assert counts['string_retain'] == 2 and counts['string_release'] == 5, counts
        compile_rewrite_c(cache.cc, returns, program, audited)
        run([program], b'left\nright\n')
        compile_rewrite_c(cache.cc, returns, program, profiled)
        result = subprocess.run([program], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'left\nright\n'), result
        counts = parse_profile(result.stderr)
        # Two constructors, union + optional
        # copies, two field reads and one borrowed direct parameter retain.
        assert counts['string_new'] == counts['string_free'] == 2, counts
        assert counts['string_retain'] == 7 and counts['string_release'] == 9, counts
        # Source-level returns of each ownership type, including borrowed
        # parameters retained on entry, recursive calls, present/absent
        # optionals, nonzero union tags, and post-call CoW snapshots.
        source = root / 'source-returns.c'
        run([compiler, '--conservative-ownership', DRIVERS / 'return_ownership.sirius', source])
        expected = b'1\n9\nold\nnew\nsaved\nchanged\n2\n8\npair\ntag\nsome\nnone\nrecursive\n'
        compile_rewrite_c(cache.cc, source, program, audited)
        run([program], expected)
        compile_rewrite_c(cache.cc, source, program, profiled)
        result = subprocess.run([program], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, expected), result
        counts = parse_profile(result.stderr)
        # Before direct return transfer: i64=23, array=8, dict=12, string=53
        # retains. Each removed return Dup removes one retain/release for
        # each owned buffer in the result, including inline aggregate fields.
        # Direct receiver reads, literal moves and self-insert remove another
        # 11 container retains without changing allocations or clones.
        # Fresh record moves remove one more i64-buffer and string retain.
        # Direct managed call argument lowering removes two i64, one generic
        # array, one dictionary and five string retains in conservative mode.
        # Fused indexed field replacement removes two more i64 retains.
        for kind, retained, allocated, clones in (
                ('i64', 13, 3, 2), ('array', 3, 2, 1), ('dict', 5, 3, 2)):
            assert counts[f'{kind}_retain'] == retained, counts
            assert counts[f'{kind}_new'] == counts[f'{kind}_free'] == allocated, counts
            assert counts[f'{kind}_release'] == retained + allocated, counts
            assert counts[f'{kind}_clone'] == clones, counts
        assert counts['string_new'] == counts['string_free'] == 10, counts
        assert counts['string_retain'] == 39 and counts['string_release'] == 49, counts
        # Preserve the exact conservative counters above, but also check the
        # same managed-return program through the default last-use pipeline.
        run([compiler, DRIVERS / 'return_ownership.sirius', source])
        compile_rewrite_c(cache.cc, source, program, audited)
        run([program], expected)
    print('PASS explicit typed ownership: expansion, branch/loop verification, use after take, slot 63, idempotence, ARC, empty-destination verification, exact direct-take/return/overwrite counters')


if __name__ == '__main__':
    main()
