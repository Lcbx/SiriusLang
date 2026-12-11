#!/usr/bin/env python3
"""SoA scatter uses ordinary checked field replacement and managed transfers."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument

PROGRAM = '''rec Row(a: i64, b: string, c: Array[i64], d: f64, e: bool)
rec Box(rows: SoA[Row])
rec Nested(rows: SoA[Row], name: string)
def make() -> SoA[Row]
	return SoA[Row]().append(Row(1, str(10), [11], 1.5, true)).append(Row(2, str(20), [21], 2.5, false))
def item() -> Row
	print(123)
	return Row(3, str(30), [31], 3.5, true)
def scatter(p: Box, i: i64, row: Row) -> Box
	var q = p
	q.rows[!i] = row
	return q
def main() -> i64
	var box = Box(make())
	if len(arguments()) > 1
		let which = arguments()[!1]
		if which == "positive"
			box.rows[!2] = item()
		elif which == "negative"
			box.rows[!-3] = item()
		elif which == "minimum"
			box.rows[!-9223372036854775807 - 1] = item()
		else
			var empty = SoA[Row]()
			empty[!0] = item()
		return 9
	let saved = box
	let names = box.rows.b
	let old = box.rows[!0]
	box.rows[!-1] = old
	print(box.rows[!1].b)
	print(saved.rows[!1].b)
	print(names[!1])
	let changed = scatter(box, 0, Row(3, str(30), [31], 3.5, false))
	print(changed.rows[!0].a)
	print(changed.rows[!0].b)
	print(changed.rows[!0].c[!0])
	print(changed.rows[!0].d)
	print(changed.rows[!0].e)
	print(box.rows[!0].b)
	var rows = changed.rows
	for i in 0..len(rows)
		rows[!i] = Row(i, str(i), [i], 4.5, true)
	print(rows[!1].b)
	print(changed.rows[!1].b)
	rows[!0] = rows[!1]
	print(rows[!0].c[!0])
	rows[!0].c[!0] = 77
	print(rows[!0].c[!0])
	print(rows[!1].c[!0])
	var boxes = [Box(make())]
	let snapshot = boxes
	boxes[!0].rows[!-1] = old
	print(boxes[!0].rows[!1].a)
	print(snapshot[!0].rows[!1].a)
	var nested = SoA[Nested]().append(Nested(make(), str(50)))
	let nested_saved = nested
	nested.rows[!0] = rows
	print(nested.rows[!0][!0].c[!0])
	print(nested_saved.rows[!0][!0].c[!0])
	return 0
'''
EXPECTED = b'10\n20\n20\n3\n30\n31\n3.5\nfalse\n10\n1\n10\n1\n77\n1\n1\n2\n77\n11\n'
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CHECKED = ('-DSIRIUS_ARRAY_RANGE_CHECKED',)


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    driver = cache.rewrite_driver('soa-scatter-ir', DRIVERS/'soa_scatter_ir.sirius', extra_modules=MODULES)
    run_command([driver], check=True, timeout=30)
    with tempfile.TemporaryDirectory(prefix='sirius-soa-scatter-') as td:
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
            for case in ('positive', 'negative', 'minimum', 'empty'):
                r = run_command([binary, case], env=ENV, capture_output=True, timeout=30)
                assert r.returncode == 1 and normalize_newlines(r.stdout) == b'123\n' and b'index out of bounds' in r.stderr, (case, r)

        for policy in POLICIES:
            text = emit(*policy)
            scatter = text.split('S_MIR_FUNCTION(2)\n', 1)[1].split('S_MIR_FUNCTION(3)\n', 1)[0]
            assert 'soa_set_' not in scatter, scatter
            assert 's_array_i64_write_cell(' in scatter, scatter
            assert scatter.count('s_array_set_item_take(') == 2, scatter
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + CHECKED)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        native(loan, ARC_FLAGS)
        instrumented, _ = instrument(reused)
        native(instrumented, ARC_FLAGS)
        native(emit('--experimental-soa'), ARC_FLAGS + ('-DSIRIUS_EXPERIMENTAL_SOA',))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    print('PASS SoA scatter lowering, negative/invalid indices, nested writeback, managed transfers, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
