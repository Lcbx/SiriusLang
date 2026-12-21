#!/usr/bin/env python3
"""Dominating signed bounds, scalar copies and invalidation on storage paths."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''rec Columns(x: Array[i64], y: Array[i64], text: Array[string])
def guarded(a: Array[i64], i: i64) -> i64
	if i >= 0
		if i < len(a)
			return a[!i]
	return -1
def signed(a: Array[string], i: i64) -> string
	let n = len(a)
	if i >= -n
		if i < n
			return a[!i]
	return "missing"
def field(a: Columns, i: i64) -> i64
	let n = len(a.x)
	if i >= -n
		if i < n
			return a.x[!i]
	return -1
def mismatch(a: Columns, i: i64) -> i64
	let n = len(a.x)
	if i >= -n
		if i < n
			return a.y[!i]
	return -1
def reassigned(a: Array[i64], i: i64) -> i64
	var j = i
	if j >= 0
		if j < len(a)
			j = 99
			return a[!j]
	return -1
def shrunk(a: Array[i64], i: i64) -> i64
	var b = a
	let n = len(b)
	if i >= -n
		if i < n
			b = [0]
			return b[!i]
	return -1
def joined(a: Array[i64], i: i64, bypass: bool) -> i64
	if not bypass
		if i < 0
			return -1
		if i >= len(a)
			return -1
	return a[!i]
def main(cli_args) -> i64
	let a = Columns([3, 4], [5], ["a"])
	if len(cli_args) > 1
		let case = cli_args[!1]
		if case == "mismatch"
			return mismatch(a, 1)
		if case == "reassigned"
			return reassigned(a.x, 1)
		if case == "shrunk"
			return shrunk(a.x, 1)
		return joined(a.x, 99, true)
	print(guarded([1, 2], 1))
	print(guarded([1, 2], -1))
	print(guarded(Array[i64](), 0))
	print(signed(["hi", "bye"], -1))
	print(signed(["hi", "bye"], -2))
	print(signed(["hi", "bye"], -3))
	print(signed(["hi", "bye"], 2))
	print(signed(["hi", "bye"], -9223372036854775807 - 1))
	print(signed(["hi", "bye"], 9223372036854775807))
	print(signed(Array[string](), 0))
	print(field(a, -1))
	print(field(a, 0))
	print(field(a, 2))
	return 0
'''
EXPECTED = b'2\n-1\n-1\nbye\nhi\nmissing\nmissing\nmissing\nmissing\nmissing\n4\n3\n-1\n'
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CHECKED = ('-DSIRIUS_ARRAY_RANGE_CHECKED',)


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-conditional-ranges-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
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
            for case in ('mismatch', 'reassigned', 'shrunk', 'joined'):
                r = run_command([binary, case], env=ENV, capture_output=True, timeout=30)
                assert r.returncode == 1 and not r.stdout and b'index out of bounds' in r.stderr, (case, r)

        for policy in policies:
            text = emit(*policy)
            # Three source guards qualify; all invalidation cases stay checked.
            for i in range(7):
                body = text.split(f'S_MIR_FUNCTION({i})\n', 1)[1].split(f'S_MIR_FUNCTION({i+1})\n', 1)[0]
                if i < 3:
                    assert body.count('s_array_signed_index_proven(') == 1, body
                else:
                    assert 's_array_signed_index_proven(' not in body, body
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + CHECKED)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        native(loan, ARC_FLAGS)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    print('PASS conditional ranges: signed/unsigned guards, scalar copies, checked fallbacks, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
