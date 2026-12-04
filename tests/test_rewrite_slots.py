#!/usr/bin/env python3
"""Dense and reused C storage, including sparse typed MIR and ownership bounds."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c
from benchmark_rewrite_frames import instrument


def run(command):
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=240)
    assert result.returncode == 0 and not result.stderr, result
    return result


def check_layout(body, expected, returns):
    # Count declarations, not references. Each physical class must have its
    # exact population; all numeric references must be dense and in bounds.
    declarations = re.findall(r'^.*\b([vdsab]|[rou]\d+)\[(\d+)\](?: = \{0\})?; \(void\)\1;$', body, re.M)
    counts = {name: int(count) for name, count in declarations}
    assert len(counts) == len(declarations), declarations
    actual = sorted((name[0], count) for name, count in counts.items())
    assert actual == sorted(expected), (actual, expected)
    # Include parameter stores before the first label, but not declarations.
    instructions = re.sub(r'^.*; \(void\)(?:[vdsab]|[rou]\d+);$', '', body, flags=re.M)
    for name, count in counts.items():
        indices = {int(i) for i in re.findall(rf'\b{name}\[(\d+)\]', instructions)}
        assert indices == set(range(count)), (name, count, indices)
    assert body.count('return result; }') == returns


def main():
    cache = BuildCache(require_cc())
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-slots-') as tmp:
        root = Path(tmp)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'slot_test_driver.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        generated = root / 'generated.c'
        reused = root / 'reused.c'
        program = executable_path(root / 'program')
        audited = root / 'runtime.o'
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cache.cc, driver_c, driver, RUNTIME_C)
        run([driver, generated, reused])
        code = generated.read_text()
        original = generated.read_bytes()
        reused_original = reused.read_bytes()
        run([driver, generated, reused])
        assert generated.read_bytes() == original and reused.read_bytes() == reused_original
        functions = re.split(r'^static inline [^\n]+\bf\d+\([^\n]*\) \{\n', code, flags=re.M)
        assert len(functions) == 3, len(functions)
        # Both return edges transfer their parameter slot directly.
        check_layout(functions[1], [('v', 2), ('s', 2)], 2)
        check_layout(functions[2], [('v', 3), ('s', 3), ('a', 1), ('b', 2), ('d', 2), ('r', 1), ('r', 1), ('o', 1), ('o', 1), ('u', 1)], 1)
        _, dense_rows = instrument(code, 1)
        _, reused_rows = instrument(reused.read_text(), 1)
        assert len(dense_rows) == len(reused_rows)
        # Both last-use layouts omit proven-empty cells; the profiler checks
        # every emitted cleanup range for overlap and bounds.
        for before, after in zip(dense_rows, reused_rows):
            assert after['borrowed_cells'] <= before['borrowed_cells']
            assert before['groups'].keys() == after['groups'].keys()
            assert all(after['groups'][k] <= n for k, n in before['groups'].items())
            assert before['return_cells'] == [0] * before['return_sites']
            assert after['return_cells'] == [0] * after['return_sites']
        assert all(row['zero_cells'] == 0 for row in dense_rows + reused_rows), (dense_rows, reused_rows)
        assert sum(reused_rows[1]['groups'].values()) < sum(dense_rows[1]['groups'].values())
        for path in (generated, reused):
            # First definitions must bypass the implicit replacement helper
            # in every owning storage family, in either layout.
            emitted_code = path.read_text()
            for pattern in (r'\bs\[\d+\] = s_string_from_bytes\(',
                            r'\ba\[\d+\] = s_array_i64_make\(',
                            r'\bb\[\d+\] = s_array_make\(',
                            r'\bd\[\d+\] = s_dict_new\(',
                            r'\br\d+\[\d+\] = retain_R\d+\(',
                            r'\bo\d+\[\d+\] = constructed;',
                            r'\bu\d+\[\d+\] = value;'):
                assert re.search(pattern, emitted_code), pattern
            compile_rewrite_c(cache.cc, path, program, audited)
            result = run([program])
            assert normalize_newlines(result.stdout) == b'old\nnew\ntrue\nnew\n', result
        print('PASS sparse dense/reused layouts: all storage classes, two returns, deterministic C and ARC-audited native execution')
        shutil.copyfile(DRIVERS / 'slot_intervals_ir.sirius', root / 'Main.sirius')
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cache.cc, driver_c, driver, audited)
        run([driver])
        print('PASS intervals and initialization: may-owned roots, conditional Clear, joins, backedges, transfers and nested borrow dependencies')
        # Compare identical ownership pipelines on representative source
        # fixtures, and measure ARC/CoW counts rather than just output.
        profile = root / 'profile.o'
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK',
                 '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(profile)])
        for name in ('borrowed_slots', 'borrows_cfg', 'early_drops', 'edge_drops'):
            source = DRIVERS / (name + '.sirius')
            results = []
            layouts = []
            for flags in ([], ['--reuse-slots']):
                run([compiler, *flags, source, generated])
                _, rows = instrument(generated.read_text(), 1)
                layouts.append(rows)
                compile_rewrite_c(cache.cc, generated, program, audited)
                output = run([program]).stdout
                compile_rewrite_c(cache.cc, generated, program, profile)
                result = subprocess.run([str(program)], capture_output=True, check=True, timeout=240)
                assert result.stdout == output
                results.append((output, result.stderr))
            assert results[0] == results[1], (name, results)
            before, after = layouts
            assert len(before) == len(after)
            for d, r in zip(before, after):
                assert r['borrowed_cells'] <= d['borrowed_cells']
                assert d['return_cells'] == [0] * d['return_sites']
                assert r['return_cells'] == [0] * r['return_sites']
            if name == 'borrowed_slots':
                # Sequential nested projections reuse cells; overlapping loans
                # through a loop cannot. Mixed string/array/record cells remain
                # separate, as do the two incoming parameter stores.
                assert results[0][0].replace(b'\r\n', b'\n') == b'24\n72\n126\n23\n'
                # Canonical paths remove projection-only record intermediates.
                assert [r['borrowed_cells'] for r in before] == [4, 4, 3, 0], before
                assert [r['borrowed_cells'] for r in after] == [3, 4, 3, 0], after
                print('PASS borrowed cell reuse: sequential and overlapping nested loans, mixed types, parameters and loops')
        print('PASS dense/reused ARC and CoW counters, peak buffers and output on cross-block borrow and edge-drop workloads')


if __name__ == '__main__':
    main()
