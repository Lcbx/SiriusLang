#!/usr/bin/env python3
"""Direct primitive column updates, column CoW and nested writeback."""
import os
import re
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import WRITE, instrument

PROGRAM = '''enum Tag
	First
	Second
rec Row(flag: bool, mass: i64, tag: Tag)
rec Box(rows: SoA[Row])
def change(p: SoA[Row]) -> SoA[Row]
	var q = p
	q.mass[!-1] += 5
	q.flag[!0] = false
	q.tag[!1] = Tag.Second()
	return q
def index() -> i64
	print(123)
	return -1
def main() -> i64
	var p = SoA[Row]().append(Row(true, 7, Tag.First())).append(Row(false, 8, Tag.First())).append(Row(true, 9, Tag.First()))
	let saved = p
	p.mass[!index()] += p.mass[!0]
	p.mass[!0] = 9223372036854775807
	p.mass[!0] += 1
	p.flag[!1] = true
	p.tag[!0] = Tag.Second()
	print(p.mass[!0])
	print(p.mass[!-1])
	print(p.flag[!1])
	print(Tag.index(p.tag[!0]))
	print(saved.mass[!0])
	print(saved.mass[!-1])
	print(saved.flag[!1])
	print(Tag.index(saved.tag[!0]))
	var box = Box(saved)
	let box_saved = box
	box.rows.mass[!1] += 20
	print(box.rows[!1].mass)
	print(box_saved.rows.mass[!1])
	var boxes = [Box(saved)]
	boxes[!0].rows.mass[!-1] = 30
	print(boxes[!0].rows.mass[!-1])
	print(saved.mass[!-1])
	let q = change(saved)
	print(q.mass[!-1])
	print(q.flag[!0])
	print(Tag.index(q.tag[!1]))
	print(saved.flag[!0])
	p[!0] = Row(true, 42, Tag.First())
	print(p.mass[!0])
	p[!0].mass += 1
	print(p.mass[!0])
	return 0
'''
EXPECTED = b'123\n-9223372036854775808\n16\ntrue\n1\n7\n9\nfalse\n0\n28\n8\n30\n9\n14\nfalse\n1\ntrue\n42\n43\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'writes.sirius', root / 'writes.c'
        binary = executable_path(root / 'writes')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], capture_output=True, check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        soa = ()  # Explicit SoA uses the ordinary array ABI.
        audit = soa + ('-DSIRIUS_ARC_AUDIT',)
        def execute(text, flags, expected=EXPECTED, trap=False):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            if trap:
                assert r.returncode != 0 and b'index out of bounds' in r.stderr and normalize_newlines(r.stdout) == expected, r
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
        for policy in policies:
            text = emit(*policy)
            stores = re.findall(r'^.*s_array_(?:i64_write_cell|trivial_set)\(&\w+\[\d+\]\.f\d+[^\n]+', text, re.M)
            assert stores and all(WRITE.search(store) for store in stores)
            # Both reads and writes use ordinary array storage directly.
            assert re.search(r's_array_i64_read_cell\([^\n]*\.f\d+,', text) and 'array_column_' not in text
            assert re.search(r's_array_i64_write_cell\(&\w+\[\d+\]\.f', text)
            assert re.search(r's_array_trivial_set\(&\w+\[\d+\]\.f', text)
            assert 'array_set_column_' not in text
            execute(text, soa)
            execute(text, audit)
            execute(text, audit + ('-DSIRIUS_ARRAY_CELL_SLOW',))
        ref = emit('--slot-audit')
        reuse = emit('--reuse-slots')
        check_slots(ref, reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, stats = instrument(reuse)
        assert stats['definitions'] > 0 and stats['use_sites'] > 0
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        execute(emit('--loan-audit', '--reuse-slots'), audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Bounds fail for empty, positive and negative invalid indices, also in compound assignment.
        prefix = 'rec Row(flag: bool, mass: i64)\ndef main() -> i64\n\tvar p = SoA[Row]()'
        for initializer, assignment in (('', 'p.mass[!0] = 1'), ('.append(Row(true, 0))', 'p.mass[!-2] = 1'), ('.append(Row(true, 0))', 'p.mass[!1] += 1')):
            source.write_text(prefix + initializer + '\n\t' + assignment + '\n\treturn 0\n', encoding='utf-8')
            execute(emit(), soa, expected=b'', trap=True)
        # Index evaluation happens once, and checked old-value access precedes
        # the RHS for compound assignment, but simple assignment evaluates RHS first.
        for op, wanted in (('=', b'321\n'), ('+=', b'')):
            source.write_text('rec Row(mass: i64)\ndef rhs() -> i64\n\tprint(321)\n\treturn 9\ndef main() -> i64\n\tvar p = SoA[Row]()\n\tp.mass[!0] ' + op + ' rhs()\n\treturn 0\n', encoding='utf-8')
            execute(emit(), soa, expected=wanted, trap=True)
    print('PASS direct SoA column writes, nested writeback, column CoW, bounds and native ownership modes')

if __name__ == '__main__':
    main()
