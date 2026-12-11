#!/usr/bin/env python3
"""Exercise emitted full-range modular reductions, including the native fast path."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from soa_scalar_reference import scalar_reference
from test_rewrite_array_layout import POLICIES

PROGRAM = '''rec Row(a: bool, b: i64, c: i64)
def sum_b(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += a[!i].b
	return result
def sum_c(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += a[!i].c
	return result
def nonzero(a: Array[Row]) -> i64
	var result = 7
	for i in 0..len(a)
		result += a[!i].b
	return result
def shifted(a: Array[Row]) -> i64
	var result = 0
	for i in 1..len(a)
		result += a[!i].b
	return result
def bounded(a: Array[Row], n: i64) -> i64
	var result = 0
	for i in 0..n
		result += a[!i].b
	return result
def early(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		if i == 1
			return result
		result += a[!i].b
	return result
def trapping(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += 20 / a[!i].b
	return result
def changed(a: Array[Row]) -> i64
	var x = a
	var result = 0
	for i in 0..len(x)
		x[!i].b += 1
		result += x[!i].b
	return result
def two_fields(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += a[!i].b + a[!i].c
	return result
def main() -> i64
	let odd = [Row(true, 9223372036854775807, 7), Row(false, 2, -11), Row(true, -3, 5)]
	let empty = Array[Row]()
	let one = [Row(false, -2, 9)]
	var large = Array[Row]()
	for i in 0..67
		large = large.append(Row(i % 2 == 0, i - 33, i * 2))
	print(sum_b(odd))
	print(sum_c(odd))
	print(sum_b(empty))
	print(sum_c(empty))
	print(sum_b(one))
	print(sum_c(one))
	print(sum_b(large))
	print(sum_c(large))
	let saved = large
	large[!0].b += 8
	print(sum_b(large))
	print(sum_b(saved))
	print(nonzero(one))
	print(shifted(odd))
	print(bounded(one, 1))
	print(early(odd))
	print(trapping(one))
	print(changed(one))
	print(two_fields(one))
	return 0
'''
EXPECTED = b'9223372036854775806\n1\n0\n0\n-2\n9\n0\n4422\n8\n0\n5\n-1\n-2\n9223372036854775807\n-10\n-1\n7\n'

# A record of independent arrays must not inherit the SoA extent invariant.
COLUMN_PROGRAM = """rec Columns(a: Array[bool], b: Array[i64], label: string)
rec Row(a: bool, b: i64)
rec Holder(rows: SoA[Row])
def sum_b(c: Columns) -> i64
	var result = 0
	for i in 0..len(c.b)
		result += c.b[!i]
	return result
def prefix_b(c: Columns) -> i64
	var result = 0
	for i in 0..len(c.a)
		result += c.b[!i]
	return result
def sum_rows(c: SoA[Row]) -> i64
	var result = 0
	for i in 0..len(c)
		result += c.b[!i]
	return result
def main() -> i64
	let c = Columns([true], [9223372036854775807, 2, -3], str(3))
	print(sum_b(c))
	print(prefix_b(c))
	print(sum_b(Columns([true], Array[i64](), str(0))))
	let rows = SoA[Row]().append(Row(true, 7)).append(Row(false, 8))
	print(sum_rows(rows))
	let h = Holder(rows)
	print(len(h.rows))
	print(len(Holder(SoA[Row]()).rows))
	print(len(rows.b))
	return 0
"""
COLUMN_EXPECTED = b'9223372036854775806\n9223372036854775807\n0\n15\n2\n0\n2\n'


def main():
    # User string literals containing the marker are not kernel envelopes.
    literal = 'const char *marker = "/* S_SOA_SUM_KERNEL */";\n'
    assert scalar_reference(literal) == (literal, 0)
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    driver = cache.rewrite_driver('soa-reduction-ir', DRIVERS / 'soa_reduction_ir.sirius', extra_modules=MODULES)
    result = run_command([str(driver)], capture_output=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'reduction.sirius', root / 'reduction.c'
        binary = executable_path(root / 'reduction')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, expected=EXPECTED, audit=False):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1') if audit else os.environ
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, expected, b'Sirius ARC audit: clean exit\n' if audit else b''), result
        soa = ('-DSIRIUS_EXPERIMENTAL_SOA',)
        for policy in POLICIES:
            ordinary = emit(*policy)
            assert '/* S_SOA_SUM_KERNEL */' not in ordinary
            execute(ordinary, ())
            text = emit('--experimental-soa', *policy)
            scalar, n = scalar_reference(text)
            expected = 0 if any(p in policy for p in ('--conservative-ownership', '--scope-drops')) else 2
            assert n == expected, (policy, n)
            execute(text, soa)
            execute(text, soa + ('-DSIRIUS_SOA_SCALAR_REFERENCE',))
            execute(text, soa + ('-DSIRIUS_ARC_AUDIT',), audit=True)
            if expected:
                assert text != scalar
                try:
                    scalar_reference(text.replace('total += value;', 'total -= value;', 1))
                except ValueError:
                    pass
                else:
                    raise AssertionError('malformed kernel envelope accepted')
        reference = emit('--experimental-soa', '--slot-audit')
        reused = emit('--experimental-soa', '--reuse-slots')
        assert check_slots(reference, reused)['excluded_soa_kernels'] == 2
        audited = emit('--experimental-soa', '--loan-audit', '--reuse-slots')
        assert check_loans(reused, audited)['excluded_soa_kernels'] == 2
        instrumented, stats = instrument(reused)
        assert stats['excluded_soa_kernels'] == 2
        flags = soa + ('-DSIRIUS_ARC_AUDIT', '-I', str(Path(__file__).resolve().parents[1] / 'tools'))
        execute(instrumented, flags, audit=True)
        source.write_text(COLUMN_PROGRAM, encoding='utf-8')
        for policy in POLICIES:
            text = emit(*policy)
            _, n = scalar_reference(text)
            assert n == 0, (policy, n)
            assert 'soa_length_' not in text
            if not policy:
                assert text.count('s_array_i64_read_proven(') == 2
                assert text.count('s_array_i64_read_cell(') == 1
            execute(text, (), COLUMN_EXPECTED)
            execute(text, ('-DSIRIUS_ARRAY_RANGE_CHECKED',), COLUMN_EXPECTED)
            execute(text, ('-DSIRIUS_ARC_AUDIT',), COLUMN_EXPECTED, audit=True)
        reference = emit('--slot-audit')
        reused = emit('--reuse-slots')
        assert check_slots(reference, reused)['excluded_soa_kernels'] == 0
        assert check_loans(reused, emit('--loan-audit', '--reuse-slots'))['excluded_soa_kernels'] == 0
        # A longer sibling must still trap, not silently sum the shorter array.
        source.write_text(COLUMN_PROGRAM.replace('print(prefix_b(c))',
            'print(prefix_b(Columns([true, false], [1], str(1))))'), encoding='utf-8')
        text = emit()
        for flags in ((), ('-DSIRIUS_ARRAY_RANGE_CHECKED',)):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary)], capture_output=True, timeout=30)
            assert result.returncode != 0 and b'out of bounds' in result.stderr, result
        print('PASS ordinary range-proven record/SoA reductions and unequal-length sibling rejection')
        print('PASS native and scalar SoA reduction, wrapping, tails, snapshots and nonmatching fallbacks')
        print('PASS verified MIR pattern rejections and independent audits of the scalar reference')


if __name__ == '__main__':
    main()
