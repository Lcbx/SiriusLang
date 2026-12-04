#!/usr/bin/env python3
"""Repeated key/value ownership positions in direct and field-path updates."""
import os
import re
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
        shutil.copyfile(DRIVERS / 'repeated_insert_ir.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        run(compiler, '--compile-modules', root, 'Main', driver_c)
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        variants = [root / f'{mode}.c' for mode in ('baseline', 'taken', 'reuse', 'key', 'value')]
        run(driver, *variants)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        program = executable_path(root / 'program')

        def measure(generated, expected):
            compile_rewrite_c(cc, generated, program, audit)
            result = run(program)
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, program, profile)
            result = run(program)
            assert normalize_newlines(result.stdout) == expected, result
            counts = parse_profile(result.stderr)
            for kind in ('i64', 'array', 'dict', 'string'):
                assert counts[kind + '_new'] == counts[kind + '_free'], counts
            return counts

        expected = b'new\nold\nbefore\nshared\nfresh\n3\n4\nnested\nnested\nbefore\nnested\nother\n1\n2\n'
        baseline, optimized, reuse, key, value = (measure(path, expected) for path in variants)
        # Explicit position selection isolates the repeated transfers from
        # other optimizations in the ordinary last-use pass.
        assert optimized == reuse
        assert [x['string_retain'] for x in (baseline, key, value, optimized)] == [46, 40, 38, 31]
        for counts in (key, value, optimized):
            for counter in baseline:
                if not counter.endswith(('_retain', '_release')):
                    assert counts[counter] == baseline[counter], (counter, counts)
        assert baseline['dict_clone'] == 4
        print('PASS repeated MIR insertions: 8 pairs removed by value positions, 6 by key positions; unique/shared new/overwrite, ARC and reuse')

        generated = root / 'source.c'
        source_counts = []
        for flags in (['--conservative-ownership'], [], ['--reuse-slots'], ['--scope-drops']):
            run(compiler, *flags, DRIVERS / 'repeated_insert.sirius', generated)
            if not flags:
                text = generated.read_text()
                # Both operands point at the same local, but only the value is taken.
                assert len(re.findall(r's_dict_insert_entries_take\(receiver, &([^,]+), &\1, false, true\)', text)) == 2, text
                assert re.search(r's_dict_insert\(receiver, &([^,]+), &\1\)', text), text
            source_counts.append(measure(generated, b'PASS repeated insertions\n'))
        assert source_counts[1] == source_counts[2]
        assert source_counts[1]['string_retain'] == 9
        assert source_counts[1]['alloc_calls'] == 26 and source_counts[1]['dict_clone'] == 1
        print('PASS repeated source insertions: direct and nested, live repeated operand, snapshots and scope drops')


if __name__ == '__main__':
    main()
