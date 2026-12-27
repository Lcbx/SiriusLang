#!/usr/bin/env python3
"""Multiple leaf writes share a consuming extraction, including row scatter."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_indexed_field_updates import variant_program
from benchmark_ownership import parse_profile
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from check_rewrite_loan_operands import check as check_loans
from check_rewrite_slot_occupancy import check as check_slots
from project_paths import ROOT, executable_path, normalize_newlines
from test_rewrite_cell_restore import ENV, HELPER, PROFILE, REFERENCE
from test_support import ownership_policies, run_command


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='multi-cell-restore-') as td:
        root = Path(td)
        source, generated = root/'source.sirius', root/'out.c'
        binary = executable_path(root/'out')

        def emit(text, *opts):
            source.write_text(text, encoding='utf-8')
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text(encoding='utf-8')

        def execute(code, expected, flags=ARC_FLAGS, trap=False):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            if trap:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                    1, expected, b'Sirius panic: index out of bounds\n'), r
            elif PROFILE[0] in flags:
                assert r.returncode == 0 and normalize_newlines(r.stdout) == expected, r
                return parse_profile(r.stderr)
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                    0, expected, b'Sirius ARC audit: clean exit\n'), r

        n = 33
        size = 4
        for kind, columns in (('scatter', {'i64': 2, 'array': 0}),
                              ('managed-scatter', {'i64': 1, 'array': 1})):
            for shared in (False, True):
                text, expected = variant_program(n, shared, size, kind)
                code = emit(text)
                assert code.count(HELPER) == 1, code
                current = execute(code, expected, PROFILE)
                reference = execute(code, expected, PROFILE + REFERENCE)
                for storage, count in columns.items():
                    # Generic array copies include the parent clone on snapshot.
                    parent = int(shared) if storage == 'array' else 0
                    assert current[storage + '_clone'] == count*int(shared) + parent, current
                    assert reference[storage + '_clone'] == count*n + parent, reference
                    assert current[storage + '_copied'] == count*size*int(shared) + parent, current
                    assert reference[storage + '_copied'] == count*size*n + parent, reference
                for policy in policies:
                    execute(emit(text, *policy), expected)
                execute(code, expected, ARC_FLAGS + REFERENCE)
                reused = emit(text, '--reuse-slots')
                check_slots(emit(text, '--slot-audit'), reused)
                loan = emit(text, '--loan-audit', '--reuse-slots')
                check_loans(reused, loan)
                execute(loan, expected)
                if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                    execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))

        # Multiple managed fields transfer out of a staged record. A retained
        # column alias must detach once without detaching the unique parent.
        composite = """rec Row(x: i64, ys: Array[i64], zs: Dict[i64, i64])
rec Box(rows: SoA[Row])
def make_rows() -> SoA[Row]
	let old_values = [7, 8]
	let old_mapping = Dict[i64, i64]().insert(2, 9)
	var rows = SoA[Row]()
	for j in 0..4
		rows = rows.append(Row(j, old_values, old_mapping))
	return rows
def get_column(a: Array[Box]) -> Array[Array[i64]]
	return a[!0].rows.ys
def main() -> i64
	let values = [10, 11]
	let mapping = Dict[i64, i64]().insert(2, 12)
	var a = [Box(make_rows())]
	let saved_column = get_column(a)
	for k in 0..33
		a[!0].rows[!1] = Row(k, values, mapping)
	print(a[!0].rows[!1].x)
	print(a[!0].rows[!1].ys[!0])
	print(a[!0].rows[!1].zs[!2])
	print(saved_column[!1][!0])
	print(a[!0].rows[!0].zs[!2])
	return 0
"""
        expected = b'32\n10\n12\n7\n9\n'
        code = emit(composite)
        assert code.count(HELPER) == 1, code
        current = execute(code, expected, PROFILE)
        reference = execute(code, expected, PROFILE + REFERENCE)
        assert current['i64_clone'] == 0 and current['array_clone'] == 1, current
        assert reference['i64_clone'] == n and reference['array_clone'] == 2*n, reference
        for policy in policies:
            execute(emit(composite, *policy), expected)
        reused = emit(composite, '--reuse-slots')
        check_slots(emit(composite, '--slot-audit'), reused)
        loan = emit(composite, '--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, expected)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))

        text, expected = variant_program(n, False, size, 'scatter')
        # Bounds checks at both indexed levels remain in the original order.
        negative = text.replace('a[!0].rows[!1] =', 'a[!-1].rows[!-3] =')
        execute(emit(negative), expected)
        for path in ('a[!1].rows[!1]', 'a[!0].rows[!4]'):
            execute(emit(text.replace('a[!0].rows[!1] =', path + ' =')), b'', trap=True)
        # A call observing the parent must use the unchanged retained path.
        text, expected = variant_program(1, False, size, 'scatter')
        text = text.replace('def main()', 'def replacement(a: Array[Box]) -> Row\n\tprint(a[!0].rows[!1].x)\n\treturn Row(0, 1)\ndef main()')
        text = text.replace('= Row(k, k+1)', '= replacement(a)')
        code = emit(text)
        assert HELPER not in code, code
        execute(code, b'1\n' + expected)
    print('PASS multiple cell mutations: numeric and managed scatter, exact CoW counts, selected modes, audits, bounds and call fallback')


if __name__ == '__main__':
    main()
