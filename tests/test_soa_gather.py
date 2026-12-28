#!/usr/bin/env python3
"""Checked and optional SoA gathers use ordinary MIR reads and construction."""
import os
import re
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

PROGRAM = '''rec Row(a: i64, b: string, c: Array[i64], d: f64, e: bool)
rec Box(rows: SoA[Row])
rec One(value: string)
def make() -> SoA[Row]
	return SoA[Row]().append(Row(1, str(10), [11], 1.5, true)).append(Row(2, str(20), [21], 2.5, false))
def gather(p: Box, i: i64) -> Row
	return p.rows[!i]
def iterate(p: SoA[Row]) -> i64
	var total = 0
	for row in p
		total += row.a + row.c[!0]
	return total
def sum(p: SoA[Row]) -> i64
	var total = 0
	for i in 0..len(p)
		let row = p[!i]
		total += row.a + row.c[!0]
	return total
def optional(p: Box, i: i64) -> Optional[Row]
	return p.rows[?i]
def optional_one(p: SoA[One], i: i64) -> Optional[One]
	return p[?i]
def main(cli_args) -> i64
	var box = Box(make())
	if len(cli_args) > 1
		let which = cli_args[!1]
		if which == "positive"
			print(gather(box, 2).a)
		elif which == "negative"
			print(gather(box, -3).a)
		elif which == "minimum"
			print(gather(box, -9223372036854775807 - 1).a)
		else
			print(gather(Box(SoA[Row]()), 0).a)
		return 9
	let first = gather(box, -2)
	let last = gather(box, -1)
	print(first.a)
	print(last.b)
	print(last.c[!0])
	print(last.d)
	print(last.e)
	print(iterate(box.rows))
	print(sum(box.rows))
	print(sum(SoA[Row]()))
	box.rows[!0].b = str(30)
	box.rows[!0].c[!0] = 31
	print(first.b)
	print(first.c[!0])
	print(box.rows[!0].b)
	print(box.rows[!0].c[!0])
	print(make()[!-1].b)
	print((box.rows[?-1] or first).b)
	print((box.rows[?9] or first).b)
	print(SoA[One]().append(One(str(99)))[!0].value)
	print((optional(box, -2) or first).b)
	print((optional(box, 1) or first).b)
	print((optional(box, -9223372036854775807 - 1) or first).b)
	print((optional(box, 9223372036854775807) or first).b)
	print((optional(Box(SoA[Row]()), 0) or first).b)
	print((optional(Box(SoA[Row]()), -1) or first).b)
	print((make()[?0] or first).b)
	print((make()[?2] or first).b)
	print((box.rows[?9] or (box.rows[?-1] or first)).b)
	print((box.rows[?0] or (box.rows[?9] or first)).b)
	for i in -3..3
		print((optional(box, i) or first).b)
	let saved = optional(box, 0)!
	box.rows[!0].b = str(40)
	print(saved.b)
	print(box.rows[!0].b)
	print((optional_one(SoA[One]().append(One(str(99))), -1) or One("missing")).value)
	print((optional_one(SoA[One](), 0) or One("missing")).value)
	return 0
'''
EXPECTED = b'1\n20\n21\n2.5\nfalse\n35\n35\n0\n10\n11\n30\n31\n20\n20\n10\n99\n30\n20\n10\n10\n10\n10\n10\n10\n20\n30\n10\n30\n20\n30\n20\n10\n30\n40\n99\nmissing\n'
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CHECKED = ('-DSIRIUS_ARRAY_RANGE_CHECKED',)


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    driver = cache.rewrite_driver('soa-gather-ir', DRIVERS/'soa_gather_ir.sirius', extra_modules=MODULES)
    run_command([driver], check=True, timeout=30)
    with tempfile.TemporaryDirectory(prefix='sirius-soa-gather-') as td:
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
                assert r.returncode == 1 and not r.stdout and b'index out of bounds' in r.stderr, (case, r)

        for policy in policies:
            text = emit(*policy)
            # The function body (not the legacy direct-MIR helper) loads
            # all five physical columns, reusing one normalized index.
            gather = text.split('S_MIR_FUNCTION(1)\n', 1)[1].split('S_MIR_FUNCTION(2)\n', 1)[0]
            assert gather.count('checked_read_index = s_array_cell_index(') == 1, gather
            assert len(re.findall(r', checked_read_index\)', gather)) == 5, gather
            assert 'soa_read_' not in gather and '_explicit(' not in gather, gather
            optional = text.split('S_MIR_FUNCTION(4)\n', 1)[1].split('S_MIR_FUNCTION(5)\n', 1)[0]
            assert 'soa_read_' not in optional and '_explicit(' not in optional, optional
            # Keep the already-amortized grouped check (measured faster).
            assert optional.count('checked_read_index = s_array_cell_index(') == 1, optional
            single = text.split('S_MIR_FUNCTION(5)\n', 1)[1].split('S_MIR_FUNCTION(6)\n', 1)[0]
            assert single.count('s_array_signed_index_proven(') == 1, single
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + CHECKED)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        native(loan, ARC_FLAGS)
        instrumented, _ = instrument(reused)
        native(instrumented, ARC_FLAGS)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(emit(), ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    print('PASS SoA gather lowering, verified common extents, negative/invalid indices, managed transfers, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
