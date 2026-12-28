#!/usr/bin/env python3
"""Ordinary column construction and consuming append preserve SoA invariants."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE

PROGRAM = '''rec Row(a: i64, b: string, c: Array[i64], d: bool, e: f64)
rec Box(rows: SoA[Row])
rec One(value: string)
rec Nested(rows: SoA[Row])
rec Inner(rows: SoA[Row], tag: string, marker: i64)
rec Outer(inner: Inner, history: Array[i64], flag: bool)
def row(i: i64) -> Row
	return Row(i, str(i), [i], i == 0, 1.5)
def build(n: i64) -> SoA[Row]
	var a = SoA[Row]()
	for i in 0..n
		a = a.append(row(i))
	return a
def extend(a: SoA[Row], item: Row) -> SoA[Row]
	return a.append(item).append(item)
def main() -> i64
	var a = build(70)
	let names = a.b
	a = a.append(a[!0])
	print(len(names))
	print(len(a))
	print(a[!-1].b)
	let saved = a
	let b = extend(a, row(81))
	print(len(a))
	print(len(b))
	print(b[!-1].c[!0])
	a[!0].c[!0] = 90
	print(saved[!0].c[!0])
	print(b[!0].c[!0])
	print(a[!0].c[!0])
	var box = Box(b)
	box.rows = box.rows.append(row(82))
	print(box.rows[!-1].b)
	print(len(b))
	var state = Outer(Inner(SoA[Row](), str(123), 42), [7, 8], true)
	for i in 0..12
		state.inner.rows = state.inner.rows.append(row(i))
	let snapshot = state
	state.inner.rows = state.inner.rows.append(state.inner.rows[!-1])
	print(len(state.inner.rows))
	print(len(snapshot.inner.rows))
	print(state.inner.rows[!-1].b)
	print(state.inner.tag)
	print(state.inner.marker)
	print(state.history[!1])
	if state.flag
		print(1)
	let one = SoA[One]().append(One(str(10))).append(One(str(11)))
	print(one[!-1].value)
	let nested = SoA[Nested]().append(Nested(a)).append(Nested(b))
	print(nested.rows[!-1][!-1].a)
	return 0
'''
EXPECTED = b'70\n71\n0\n71\n73\n81\n0\n0\n90\n82\n73\n13\n12\n11\n123\n42\n8\n1\n11\n81\n'
# No live snapshots: an append loop may grow capacity, but must not CoW clone.
UNIQUE = '''rec Row(a: i64, b: bool, c: f64)
def main() -> i64
	var a = SoA[Row]()
	for i in 0..1025
		a = a.append(Row(i, true, 1.5))
	print(a[!-1].a)
	return 0
'''
NESTED_UNIQUE = """rec Row(a: i64, b: bool, c: f64)
rec Inner(rows: SoA[Row], tag: string)
rec Outer(inner: Inner, spare: Array[i64], marker: i64)
def main() -> i64
	var state = Outer(Inner(SoA[Row](), str(42)), [9], 7)
	for i in 0..1025
		state.inner.rows = state.inner.rows.append(Row(i, true, 1.5))
	print(state.inner.rows[!-1].a)
	print(state.inner.tag)
	print(state.spare[!0])
	print(state.marker)
	return 0
"""
DIAGNOSTIC = ''.join('\\%03o' % b for b in b'SoA column length mismatch')
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    driver = cache.rewrite_driver('soa-append-ir', DRIVERS/'soa_append_ir.sirius', extra_modules=MODULES)
    group_driver = cache.rewrite_driver('multi-field-take-ir', DRIVERS/'multi_field_take_ir.sirius', extra_modules=MODULES)
    reference = ('-DSIRIUS_FIELD_RETAIN_REFERENCE',)
    with tempfile.TemporaryDirectory(prefix='sirius-soa-append-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
        for args in ((), ('replacement',), ('borrowed',), ('unequal-append',), ('rebind',), ('join',)):
            run_command([driver, generated, *args], check=True, timeout=30)
            compile_c(cc, generated, binary, cache.runtime(()))
            bad = run_command([binary], capture_output=True, timeout=30)
            assert bad.returncode == 1 and b'SoA column length mismatch' in bad.stderr, bad
        run_command([group_driver, generated], check=True, timeout=30)
        assert 'SIRIUS_FIELD_RETAIN_REFERENCE' in generated.read_text()
        for extra in ((), reference):
            flags = ARC_FLAGS + extra
            compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=flags)
            result = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, b'shared\nshared\n', b'Sirius ARC audit: clean exit\n'), result
        profiles = []
        for extra in ((), reference):
            compile_c(cc, generated, binary, cache.runtime(PROFILE + MEMORY), extra_flags=PROFILE + MEMORY + extra)
            result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == b'shared\nshared\n', result
            profiles.append(checked_profile(result.stderr))
        optimized, retained = profiles
        for key in ('string_retain', 'string_release'):
            assert retained['ownership'][key] - optimized['ownership'][key] == 1, profiles
        assert retained['memory'] == optimized['memory'], profiles
        source.write_text(PROGRAM, encoding='utf-8')

        def emit(*opts):
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text()

        def native(text, flags):
            generated.write_text(text)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                0, EXPECTED, b'Sirius ARC audit: clean exit\n'), r

        for policy in policies:
            text = emit(*policy)
            build = text.split('S_MIR_FUNCTION(1)\n', 1)[1].split('S_MIR_FUNCTION(2)\n', 1)[0]
            assert 'soa_append_' not in build and 'soa_make_' not in build, build
            assert DIAGNOSTIC not in build, build
            assert 's_array_append_item_take(' in build and 's_array_i64_append_cell(' in build, build
            assert 'SIRIUS_FIELD_RETAIN_REFERENCE' in build, build
            main_body = text.split('S_MIR_FUNCTION(3)\n', 1)[1]
            assert 'soa_append_' not in main_body, main_body
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + reference)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        native(loan, ARC_FLAGS)
        instrumented, _ = instrument(reused)
        native(instrumented, ARC_FLAGS)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        source.write_text(UNIQUE)
        flags = PROFILE + MEMORY
        for policy in policies:
            text = emit(*policy)
            assert DIAGNOSTIC not in text, text
            generated.write_text(text)
            profiles = []
            for extra in ((), reference):
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + extra)
                r = run_command([binary], capture_output=True, timeout=30)
                assert r.returncode == 0 and normalize_newlines(r.stdout) == b'1024\n', r
                profiles.append(checked_profile(r.stderr))
            optimized, retained = profiles
            counts = optimized['ownership']
            assert all(counts[k] == 0 for k in ('array_clone', 'array_copied', 'i64_clone', 'i64_copied')), (policy, counts)
            for key in ('i64_retain', 'i64_release', 'array_retain', 'array_release'):
                assert retained['ownership'][key] - counts[key] == 1025, (policy, profiles)
            assert optimized['memory'] == retained['memory'], (policy, profiles)
        source.write_text(NESTED_UNIQUE)
        for policy in policies:
            text = emit(*policy)
            body = text.split('S_MIR_FUNCTION(0)\n', 1)[1]
            assert 'soa_append_' not in body, body
            assert DIAGNOSTIC not in body, body
            generated.write_text(text)
            profiles = []
            for extra in ((), reference):
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + extra)
                r = run_command([binary], capture_output=True, timeout=30)
                assert r.returncode == 0 and normalize_newlines(r.stdout) == b'1024\n42\n9\n7\n', r
                profiles.append(checked_profile(r.stderr))
            optimized, retained = profiles
            counts = optimized['ownership']
            assert all(counts[k] == 0 for k in ('array_clone', 'array_copied', 'i64_clone', 'i64_copied')), (policy, counts)
            # Both the spare sibling and the numeric column transfer, even
            # though later field observations create loans of the rebuilt root.
            for key in ('i64_retain', 'i64_release'):
                assert retained['ownership'][key] - counts[key] == 2050, (policy, profiles)
            assert optimized['memory'] == retained['memory'], (policy, profiles)
            if not policy or '--reuse-slots' in policy or '--combined-reuse' in policy or '--combined-drops' in policy:
                assert counts['i64_retain'] == 0, (policy, counts)
    print('PASS ordinary SoA construction/append, mismatched columns, snapshots, unique growth, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
