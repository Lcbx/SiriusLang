#!/usr/bin/env python3
"""Conservative loop-range facts, checked fallback, ownership and trap order."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument

PROGRAM = '''def sum(a: Array[i64]) -> i64
	var total = 0
	for i in 0..len(a)
		total += a[!i]
	return total

def inc(a: Array[i64]) -> Array[i64]
	var b = a
	for i in 0..len(b)
		b[!i] += 1
	return b

def negative(a: Array[i64]) -> i64
	var total = 0
	for i in -1..len(a)
		total += a[!i]
	return total

def growing(a: Array[i64]) -> i64
	var b = a
	var total = 0
	for i in 0..len(b)
		b = b.append(i)
		total += b[!i]
	return total + len(b)

def shifted(a: Array[i64]) -> i64
	var total = 0
	for i in 0..len(a)
		print(i)
		total += a[!i + 1]
	return total

def shrunk(a: Array[i64]) -> i64
	var b = a
	var total = 0
	for i in 0..len(b)
		b = [7]
		print(i)
		total += b[!i]
	return total

def different(a: Array[i64], b: Array[i64]) -> i64
	var total = 0
	for i in 0..len(a)
		print(i)
		total += b[!i]
	return total

def snapshots(a: Array[i64]) -> i64
	var b = a
	var saved = a
	for i in 0..len(b)
		saved = b
		b[!i] += 1
	print(saved[!-1])
	return b[!-1]

def nested(a: Array[i64]) -> i64
	var total = 0
	for j in 0..2
		for i in 0..len(a)
			total += a[!i]
	return total

def twice(a: Array[i64]) -> i64
	var b = a
	for i in 0..len(b)
		b[!i] += 1
		b[!i] += 2
	let saved = b
	for i in 0..len(b)
		b[!i] += 4
	return sum(saved) * 100 + sum(b)

def alias_inside(a: Array[i64]) -> i64
	var b = a
	var saved = a
	var total = 0
	for i in 0..len(b)
		saved = b
		b[!i] += 1
		total += saved[!i]
	return total * 100 + sum(b)

def trap_before_write(a: Array[i64], divisor: i64) -> Array[i64]
	var b = a
	for i in 0..len(b)
		b[!i] = b[!i] / divisor
	return b

def float_sum(a: Array[f64]) -> f64
	var total = 0.0
	for i in 0..len(a)
		total += a[!i]
	return total

def float_inc(a: Array[f64]) -> Array[f64]
	var b = a
	for i in 0..len(b)
		b[!i] += 0.5
	return b

def float_negate(a: Array[f64]) -> Array[f64]
	var b = a
	for i in 0..len(b)
		b[!i] = -b[!i]
	return b

def float_alias(a: Array[f64]) -> f64
	var b = a
	var saved = a
	var total = 0.0
	for i in 0..len(b)
		saved = b
		b[!i] += 1.0
		total += saved[!i]
	return total + float_sum(b)

def float_shifted(a: Array[f64]) -> f64
	var total = 0.0
	for i in 0..len(a)
		print(i)
		total += a[!i + 1]
	return total

def branch_inc(a: Array[i64]) -> Array[i64]
	var b = a
	for i in 0..len(b)
		if i % 2 == 0
			b[!i] += 1
		else
			b[!i] += 2
	return b

def branch_sum(a: Array[i64]) -> i64
	var total = 0
	for i in 0..len(a)
		if i % 2 == 0
			total += a[!i]
		else
			total -= a[!i]
	return total

def branch_exit(a: Array[i64], stop: i64) -> i64
	var total = 0
	for i in 0..len(a)
		if i == stop
			break
		if i % 2 != 0
			continue
		total += a[!i]
	return total

def branch_snapshot(a: Array[i64]) -> i64
	var b = a
	var saved = a
	for i in 0..len(b)
		if i == 1
			saved = b
		b[!i] += 1
	return sum(saved) * 100 + sum(b)

def branch_shrunk(a: Array[i64]) -> i64
	var b = a
	var total = 0
	for i in 0..len(b)
		if i == 1
			b = [7]
		print(i)
		total += b[!i]
	return total

def branch_float(a: Array[f64]) -> Array[f64]
	var b = a
	for i in 0..len(b)
		if i % 2 == 0
			b[!i] += 0.5
		else
			b[!i] -= 0.5
	return b

def main(cli_args) -> i64
	let args = cli_args
	if len(args) > 1
		if args[!1] == "shifted"
			return shifted([3, 4])
		if args[!1] == "shrunk"
			return shrunk([3, 4])
		if args[!1] == "branch_shrunk"
			return branch_shrunk([3, 4])
		if args[!1] == "different"
			return different([3, 4], [3])
		if args[!1] == "divide"
			return sum(trap_before_write([3, 4], 0))
		if args[!1] == "float_shifted"
			return i64(float_shifted([1.5, 2.5]))
		return 99
	let a = [1, 2, 3]
	let b = inc(a)
	print(sum(a))
	print(sum(b))
	print(sum(inc(Array[i64]())))
	print(negative(a))
	print(growing(a))
	print(snapshots(a))
	print(nested(a))
	print(twice(a))
	print(alias_inside(a))
	print(sum(trap_before_write(Array[i64](), 0)))
	print(inc([9223372036854775807])[!0])
	let f = [1.5, 2.5, 3.5]
	let g = float_inc(f)
	print(float_sum(f))
	print(float_sum(g))
	print(float_sum(float_inc(Array[f64]())))
	print(float_sum(float_inc([1.5, 2.5])))
	print(float_alias(f))
	let zeros = float_negate([0.0, -0.0])
	print(zeros[!0])
	print(zeros[!1])
	let special = float_negate([1.0 / 0.0, 0.0 / 0.0])
	print(special[!0])
	print(special[!1])
	let c = branch_inc(a)
	print(sum(a))
	print(sum(c))
	print(branch_sum(c))
	print(sum(branch_inc(Array[i64]())))
	print(branch_exit([1, 2, 3, 4, 5], 4))
	print(branch_exit([1, 2, 3, 4, 5], -1))
	print(branch_snapshot(a))
	print(float_sum(branch_float(f)))
	print(float_sum(f))
	print(float_sum(branch_float(Array[f64]())))
	return 0
'''
EXPECTED = b'6\n9\n0\n9\n12\n3\n4\n12\n1527\n609\n0\n-9223372036854775808\n7.5\n9\n0\n5\n18\n-0\n0\n-inf\nnan\n6\n10\n2\n0\n4\n9\n709\n8\n7.5\n0\n'
CHECKED = ('-DSIRIUS_ARRAY_RANGE_CHECKED',)
UNGUARDED = ('-DSIRIUS_ARRAY_LOOP_UNGUARDED',)
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1',
           SIRIUS_ARC_AUDIT_REPORT='1')


SOA_PROGRAM = '''rec Row(a: i64, b: f64, delta: f64)
def inc(a: SoA[Row]) -> SoA[Row]
	var b = a
	for i in 0..len(b)
		b.b[!i] += b.delta[!i]
	return b
def ints(a: SoA[Row]) -> SoA[Row]
	var b = a
	for i in 0..len(b)
		if i % 2 == 0
			b.a[!i] += 1
		else
			b.a[!i] += 2
	return b
def both(a: SoA[Row]) -> SoA[Row]
	var b = a
	for i in 0..len(b)
		b.a[!i] += 1
		b.b[!i] += 2.0
	return b
rec Pair(x: i64, y: i64)
def alias_both(a: SoA[Pair]) -> SoA[Pair]
	var b = a
	for i in 0..len(b)
		if i > 0
			b.x[!i] += 1
			b.y[!i] += 2
			b.x[!i] += 3
	return b
def projected(a: SoA[Row]) -> SoA[Row]
	var b = a
	var saved = a.b
	for i in 0..len(b)
		saved = b.b
		b.b[!i] += b.delta[!i]
	print(saved[!-1])
	return b

def shifted(a: SoA[Row]) -> i64
	var total = 0
	for i in 0..len(a)
		print(i)
		total += a.a[!i + 1]
	return total

def main(cli_args) -> i64
	if len(cli_args) > 1
		return shifted(SoA[Row]().append(Row(1, 2.0, 3.0)))
	var a = SoA[Row]().append(Row(1, 2.0, 3.0)).append(Row(4, 5.0, 6.0))
	let saved = a.b
	a = inc(a)
	print(saved[!0])
	print(a.b[!0])
	let saved_a = a.a
	a = ints(a)
	print(saved_a[!1])
	print(a.a[!1])
	a = both(a)
	print(a.a[!0])
	print(a.b[!1])
	print(len(inc(SoA[Row]())))
	print(len(both(SoA[Row]())))
	var pair = SoA[Pair]().append(Pair(5, 6)).append(Pair(7, 8)).append(Pair(9, 10))
	pair.y = pair.x
	let original = pair.x
	pair = alias_both(pair)
	print(original[!1])
	print(pair.x[!0])
	print(pair.y[!0])
	print(pair.x[!1])
	print(pair.y[!1])
	print(pair.x[!2])
	print(pair.y[!2])
	print(len(alias_both(SoA[Pair]())))
	a = projected(a)
	print(a.b[!-1])
	return 0
'''
SOA_EXPECTED = b'2\n5\n4\n6\n3\n13\n0\n0\n7\n5\n5\n11\n9\n13\n11\n0\n13\n19\n'

def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-ranges-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
        source.write_text(PROGRAM)

        def emit(*opts):
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text()

        def native(text, flags):
            generated.write_text(text)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                0, EXPECTED, b'Sirius ARC audit: clean exit\n'), r
            for case in ('shifted', 'shrunk', 'different', 'float_shifted', 'branch_shrunk'):
                r = run_command([binary, case], env=ENV, capture_output=True, timeout=30)
                assert r.returncode == 1 and normalize_newlines(r.stdout) == b'0\n1\n' and b'index out of bounds' in r.stderr, (case, r)

            r = run_command([binary, 'divide'], env=ENV, capture_output=True, timeout=30)
            assert r.returncode == 1 and not r.stdout and b'zero' in r.stderr, r

        for policy in policies:
            text = emit(*policy)
            if not policy:
                assert 's_array_i64_read_proven(' in text and 's_array_i64_write_proven(' in text
                assert text.count('s_array_i64_loop_unique(') == 5, 'expected inc, twice (two loops), trap_before_write, branch_inc'
                assert text.count('s_array_i64_write_guarded_update(') == 7, 'expected two writes in first twice loop and branch_inc'
                assert 's_array_f64_read_proven(' in text and 's_array_f64_write_proven(' in text
                assert text.count('s_array_f64_loop_unique(') == 3
                assert text.count('s_array_f64_write_guarded(') == 4
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + CHECKED)
            native(text, ARC_FLAGS + UNGUARDED)
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        loans = emit('--loan-audit', '--reuse-slots')
        check_loans(reuse, loans)
        native(loans, ARC_FLAGS)
        checked, _ = instrument(reuse)
        native(checked, ARC_FLAGS)
        text = emit()
        native(text, ARC_FLAGS + ('-DSIRIUS_EMPTY_I64_SENTINEL',))
        # Fault injection: inc(a) has a live caller snapshot. Pretending the
        # shared receiver is unique must fail at the audited fast write.
        fault = text.replace(' = s_array_i64_loop_unique(', ' = true; (void)s_array_i64_loop_unique(', 1)
        assert fault != text
        generated.write_text(fault)
        compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        r = run_command([binary], env=ENV, capture_output=True, timeout=30)
        assert r.returncode == 1 and b'invalid loop uniqueness proof' in r.stderr, r
        fault = text.replace(' = s_array_f64_loop_unique(', ' = true; (void)s_array_f64_loop_unique(', 1)
        assert fault != text
        generated.write_text(fault)
        compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        r = run_command([binary], env=ENV, capture_output=True, timeout=30)
        assert r.returncode == 1 and b'invalid loop uniqueness proof' in r.stderr, r
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(text, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    # Explicit SoA storage locations: independently shared columns, mixed
    # writes, shared sibling backing, and a projection that invalidates uniqueness.
    with tempfile.TemporaryDirectory(prefix='sirius-column-ranges-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
        source.write_text(SOA_PROGRAM)
        def emit(*opts):
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text()
        def native(text, flags):
            generated.write_text(text)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, SOA_EXPECTED, b'Sirius ARC audit: clean exit\n'), r
            r = run_command([binary, 'shifted'], env=ENV, capture_output=True, timeout=30)
            assert r.returncode == 1 and normalize_newlines(r.stdout) == b'0\n' and b'index out of bounds' in r.stderr, r
        for policy in policies:
            text = emit(*policy)
            if not policy:
                assert text.count('s_array_i64_write_guarded_update(') == 6
                assert text.count('s_array_f64_write_guarded(') == 1
                assert text.count('s_array_i64_write_proven(') == 0
                assert text.count('s_array_f64_write_proven(') == 2
            for flags in (ARC_FLAGS, ARC_FLAGS + CHECKED, ARC_FLAGS + UNGUARDED):
                native(text, flags)
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        loans = emit('--loan-audit', '--reuse-slots')
        check_loans(reuse, loans)
        native(loans, ARC_FLAGS)
        checked, _ = instrument(reuse)
        native(checked, ARC_FLAGS)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    driver = cache.rewrite_driver('array-range-ir', DRIVERS/'array_range_ir.sirius', extra_modules=MODULES)
    run_command([driver], check=True, timeout=30)
    print('PASS loop ranges and uniqueness: selected modes, checked/unguarded fallback, ARC/CoW, loan/slot audits, bounds traps, MIR negatives')


if __name__ == '__main__':
    main()
