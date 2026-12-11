#!/usr/bin/env python3
"""Managed explicit columns: owning gathers, scatter transfers, snapshots and ARC."""
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from rewrite_paths import DRIVERS, MODULES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from soa_scalar_reference import scalar_reference

PROGRAM = '''rec Point(x: i64, y: i64)
rec Info(label: string, value: i64)
rec Missing()
let Choice = Info | Missing
rec Row(name: string, mass: i64, history: Array[i64], point: Point, info: Info, note: Optional[string], choice: Choice, data: Dict[i64, string])
rec Box(rows: SoA[Row])
def row(i: i64) -> Row
	return Row(str(i), i, [i], Point(i, i + 1), Info(str(i), i), string?(str(i)), Choice.Info(Info(str(i), i)), Dict[i64, string]().insert(1, str(i)))
def make() -> SoA[Row]
	return SoA[Row]().append(row(7)).append(row(8))
def sum_mass(p: SoA[Row]) -> i64
	var total = 0
	for i in 0..len(p)
		total += p.mass[!i]
	return total
def consumed() -> Row
	return make()[!-1]
def optional() -> Optional[Row]
	return make()[?0]
def column() -> string
	return make().name[!-1]
def project() -> Array[string]
	return make().name
def main() -> i64
	var p = make()
	let saved = p
	print(sum_mass(p))
	print(sum_mass(SoA[Row]()))
	let extracted = p[!0]
	let names = p.name
	p.name[!0] = str(10)
	p.history[!0] = [11, 12]
	p.info[!0] = Info(str(13), 13)
	p.note[!0] = string?()
	p.choice[!0] = Choice.Missing(Missing())
	p.data[!0] = Dict[i64, string]().insert(1, str(14))
	print(extracted.name)
	print(saved.name[!0])
	print(names[!0])
	print(p.name[!0])
	print(p.history[!0][!-1])
	print(p.info[!0].label)
	print(p.note[!0] or "none")
	print(p.data[!0][!1])
	print(p.point[!-1].y)
	p[!0] = row(20)
	print(p[!0].name)
	print(extracted.history[!0])
	print(consumed().name)
	print((optional() or row(99)).name)
	print(column())
	print(project()[!0])
	print(p.name[?0] or "none")
	print(p.name[?99] or "none")
	print((p[?99] or row(99)).name)
	print(Box(saved) == Box(make()))
	print(Box(saved) != Box(p))
	var incoming = [str(30), str(31)]
	p.name = incoming
	incoming[!0] = str(32)
	print(p.name[!0])
	p.name[!0] = str(33)
	print(incoming[!0])
	var box = Box(p)
	box.rows = box.rows.append(row(40))
	box.rows[!-1] = row(41)
	box.rows.name[!-1] = str(42)
	print(box.rows.name[!-1])
	print(len(p))
	let points = box.rows.point
	print(points[!-1].x)
	return 0
'''
EXPECTED = b'15\n0\n7\n7\n7\n10\n12\n13\nnone\n14\n9\n20\n7\n8\n7\n8\n7\n20\nnone\n99\ntrue\ntrue\n30\n32\n42\n2\n41\n'

# No projected array slot: constructors must still emit the callbacks.
ONLY_ROWS = '''rec Row(name: string)
def main() -> i64
	let p = SoA[Row]().append(Row(str(12)))
	print(p[!0].name)
	return 0
'''


NESTED = '''rec Item(text: string, count: i64)
rec Row(item: Item, history: Array[string], inner: SoA[Item])
rec Box(rows: SoA[Row])
def main() -> i64
	var p = SoA[Row]().append(Row(Item(str(1), 2), [str(3)], SoA[Item]().append(Item(str(4), 5))))
	let saved = p
	p.item[!0].text = str(10)
	p.history[!0][!0] = str(20)
	p.inner[!0].text[!0] = str(30)
	print(p.item[!0].text)
	print(p.history[!0][!0])
	print(p.inner[!0].text[!0])
	print(saved.item[!0].text)
	print(saved.history[!0][!0])
	print(saved.inner[!0].text[!0])
	var projected = p.inner
	projected[!0].text[!0] = str(40)
	print(p.inner[!0].text[!0])
	print(projected[!0].text[!0])
	p[!0].item.text = str(50)
	print(p.item[!0].text)
	return 0
'''
NESTED_EXPECTED = b'10\n20\n30\n1\n3\n4\n30\n40\n50\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_compiler()
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'managed.sirius', root / 'managed.c'
        binary = executable_path(root / 'managed')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, expected=EXPECTED):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
        for policy in POLICIES:
            text = emit(*policy)
            _, kernels = scalar_reference(text)
            assert kernels == (0 if any(p in policy for p in ('--conservative-ownership', '--scope-drops')) else 1), policy
            execute(text, ())
            execute(text, audit)
        execute(emit(), audit + ('-DSIRIUS_ARRAY_CELL_SLOW',))
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, _ = instrument(reuse)
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
            execute(emit(), ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # The historical flag must not transpose an ordinary record column.
        execute(emit('--experimental-soa'), audit + ('-DSIRIUS_EXPERIMENTAL_SOA',))
        source.write_text(ONLY_ROWS, encoding='utf-8')
        execute(emit(), audit, expected=b'12\n')
        source.write_text(NESTED, encoding='utf-8')
        for policy in POLICIES:
            execute(emit(*policy), audit, expected=NESTED_EXPECTED)
        # Typed MIR exercises consuming construction/append/set/field update
        # and extraction, including repeated managed cell operands.
        driver = cache.rewrite_driver('managed-soa-ir', DRIVERS / 'managed_soa_ir.sirius', extra_modules=MODULES)
        run_command([str(driver), str(generated)], check=True, timeout=120)
        execute(generated.read_text(), audit, expected=b'first\nset\nreplace field\nappend field\n')
    print('PASS managed SoA columns, owning gathers, transfers, equality, projection and ARC')


if __name__ == '__main__':
    main()
