#!/usr/bin/env python3
"""Range/uniqueness facts for ordinary and SoA aggregate storage paths."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''rec Columns(x: Array[i64], y: Array[i64], f: Array[f64])
rec Row(a: i64, b: i64)
rec Box(columns: Columns, rows: SoA[Row])
def sum(a: Box) -> i64
	var total = 0
	for i in 0..len(a.columns.x)
		total += a.columns.x[!i]
	return total
def inc(a: Box) -> Box
	var b = a
	for i in 0..len(b.columns.x)
		b.columns.x[!i] = b.columns.x[!i] + 1
	for i in 0..len(b.columns.f)
		b.columns.f[!i] = b.columns.f[!i] + 0.5
	return b
def rows(a: Box) -> i64
	var total = 0
	for i in 0..len(a.rows.a)
		total += a.rows.b[!i]
	for i in 0..len(a.rows)
		total += a.rows.a[!i]
	return total
def unrelated(a: Box) -> i64
	var total = 0
	for i in 0..len(a.columns.x)
		print(i)
		total += a.columns.y[!i]
	return total
def shrunk(a: Box) -> i64
	var b = a
	var total = 0
	for i in 0..len(b.columns.x)
		if i == 1
			b = Box(Columns([99], [], []), b.rows)
		print(i)
		total += b.columns.x[!i]
	return total
def main() -> i64
	let a = Box(Columns([3, 4], [9], [1.5, 2.5]), SoA[Row]().append(Row(1, 2)).append(Row(4, 8)))
	if len(arguments()) > 1
		if arguments()[!1] == "unrelated"
			return unrelated(a)
		return shrunk(a)
	let b = inc(a)
	print(sum(a))
	print(sum(b))
	print(a.columns.f[!0])
	print(b.columns.f[!0])
	print(rows(a))
	print(sum(inc(Box(Columns([], [], []), SoA[Row]()))))
	return 0
'''
EXPECTED = b'7\n9\n1.5\n2\n15\n0\n'
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CHECKED = ('-DSIRIUS_ARRAY_RANGE_CHECKED',)
UNGUARDED = ('-DSIRIUS_ARRAY_LOOP_UNGUARDED',)


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-storage-ranges-') as td:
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
            for case in ('unrelated', 'shrunk'):
                r = run_command([binary, case], env=ENV, capture_output=True, timeout=30)
                assert r.returncode == 1 and normalize_newlines(r.stdout) == b'0\n1\n' and b'index out of bounds' in r.stderr, (case, r)

        for policy in POLICIES:
            text = emit(*policy)
            if not policy:
                # Both ordinary paths and the two equivalent SoA extents use
                # the ordinary proven helpers; unrelated/shrunk reads do not.
                assert len(re.findall(r's_array_i64_read_proven\([^\n]*\.f\d+\.f\d+,', text)) == 4, text
                assert re.search(r's_array_i64_write_guarded_update\(&[^\n]*\.f\d+\.f\d+,', text), text
                assert re.search(r's_array_f64_write_guarded\(&[^\n]*\.f\d+\.f\d+,', text), text
            for flags in (ARC_FLAGS, ARC_FLAGS + CHECKED, ARC_FLAGS + UNGUARDED):
                native(text, flags)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        native(loan, ARC_FLAGS)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    print('PASS storage-path ranges: nested records, SoA length equivalence, unequal siblings, rebinding, six policies, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
