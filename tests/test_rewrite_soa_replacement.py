#!/usr/bin/env python3
"""Length-checked whole-column replacement through the existing SetField ABI."""
import os
import re
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument

PROGRAM = '''enum Tag
	First
	Second
rec Row(flag: bool, mass: i64, tag: Tag)
rec Box(rows: SoA[Row])
def make() -> SoA[Row]
	return SoA[Row]().append(Row(true, 7, Tag.First())).append(Row(false, 8, Tag.Second()))
def replace(p: SoA[Row], masses: Array[i64]) -> SoA[Row]
	var q = p
	q.mass = masses
	return q
def main() -> i64
	var rows = make()
	let saved = rows
	var incoming = [42, 43]
	rows.mass = incoming
	rows.flag = [false, true]
	rows.tag = [Tag.Second(), Tag.First()]
	print(rows[!0].mass)
	print(rows[!0].flag)
	print(Tag.index(rows[!0].tag))
	print(saved[!0].mass)
	incoming[!0] = 90
	print(rows.mass[!0])
	rows.mass[!1] = 44
	print(incoming[!1])
	rows.mass = rows.mass
	print(rows.mass[!1])
	let changed = replace(rows, [100, 101])
	print(changed.mass[!1])
	print(rows.mass[!1])
	var box = Box(rows)
	let old_box = box
	box.rows.mass = [200, 201]
	print(box.rows[!1].mass)
	print(old_box.rows[!1].mass)
	var boxes = [Box(rows)]
	let old_boxes = boxes
	boxes[!0].rows.mass = [300, 301]
	print(boxes[!0].rows[!1].mass)
	print(old_boxes[!0].rows[!1].mass)
	rows = rows.append(Row(true, 9, Tag.First()))
	print(len(rows))
	print(rows.mass[!-1])
	var empty = SoA[Row]()
	empty.mass = Array[i64]()
	empty.flag = Array[bool]()
	empty.tag = Array[Tag]()
	print(len(empty))
	empty = empty.append(Row(false, 123, Tag.Second()))
	print(empty.mass[!0])
	return 0
'''
DIAGNOSTIC = ''.join('\\%03o' % b for b in b'SoA column length mismatch')
EXPECTED = b'42\nfalse\n1\n7\n42\n43\n44\n101\n44\n201\n44\n301\n44\n3\n9\n0\n123\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_compiler()
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'replace.sirius', root / 'replace.c'
        binary = executable_path(root / 'replace')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, expected=EXPECTED, trap=False, execution_env=env):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=execution_env, capture_output=True, timeout=30)
            if trap:
                assert (r.returncode, normalize_newlines(r.stdout)) == (1, expected), r
                assert b'SoA column length mismatch' in r.stderr, r
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
        for policy in policies:
            text = emit(*policy)
            assert DIAGNOSTIC in text
            execute(text, ())
            execute(text, audit)
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, _ = instrument(reuse)
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Both array ABIs and the first (length-defining) column are checked.
        prefix = 'rec Row(flag: bool, mass: i64)\ndef main() -> i64\n\tvar p = SoA[Row]()'
        for initializer, assignment in (
            ('', 'p.mass = [1]'), ('', 'p.flag = [true]'),
            ('.append(Row(true, 1))', 'p.mass = Array[i64]()'),
            ('.append(Row(true, 1))', 'p.flag = [true, false]'),
            ('.append(Row(true, 1))', 'p.mass = p.mass.append(2)'),
        ):
            source.write_text(prefix + initializer + '\n\t' + assignment + '\n\tprint(999)\n\treturn 0\n', encoding='utf-8')
            for policy in policies:
                execute(emit(*policy), audit, expected=b'', trap=True)
        # The first column can also be the integer ABI (including one-field
        # records). Check the last-use transfer and the length trap on that path.
        source.write_text('rec Row(mass: i64)\ndef main() -> i64\n'
                          '\tvar p = SoA[Row]().append(Row(1))\n'
                          '\tp.mass = [7]\n\tprint(p.mass[!0])\n\treturn 0\n')
        text = emit()
        assert DIAGNOSTIC not in text
        assert re.search(r'store_array\(&[^,]+, (a\[\d+\])\);\n\1 = \(S_Array_i64 \*\)\{0\};', text), text
        execute(text, audit, expected=b'7\n')
        source.write_text('rec Row(mass: i64)\ndef rhs() -> Array[i64]\n'
                          '\tprint(321)\n\treturn [1, 2]\n'
                          'def main() -> i64\n\tvar p = SoA[Row]().append(Row(1))\n'
                          '\tp.mass = rhs()\n\tprint(999)\n\treturn 0\n')
        execute(emit(), audit, expected=b'321\n', trap=True)
        for invalid in (
            'let p = SoA[Row]()\n\tp.mass = Array[i64]()',
            'var p = SoA[Row]()\n\tp.mass = [true]',
            'var p = SoA[Row]()\n\tp.flag = [1]',
            'var p = SoA[Row]()\n\tp.mass = 1',
            'var p = SoA[Row]()\n\tp.missing = [1]',
            'var p = Array[Row]()\n\tp.mass = [1]',
        ):
            source.write_text('rec Row(flag: bool, mass: i64)\ndef main() -> i64\n\t' + invalid + '\n\treturn 0\n', encoding='utf-8')
            r = run_command([str(compiler), str(source), str(generated)], capture_output=True, timeout=30)
            assert r.returncode != 0, invalid
        # Invoke actual compiled whole-column assignment under the conservative
        # owned-argument convention. Check exact incoming and untouched buffer
        # identity, snapshots, and the ARC graph, not just equal contents.
        source.write_text('rec Row(flag: bool, mass: i64)\n'
            'def replace(p: SoA[Row], masses: Array[i64]) -> SoA[Row]\n'
            '\tvar q = p\n\tq.mass = masses\n\treturn q\n'
            'def main() -> i64\n\tlet p = SoA[Row]().append(Row(true, 7))\n'
            '\treturn replace(p, [99]).mass[!0]\n', encoding='utf-8')
        text = emit('--conservative-ownership')
        match = re.search(r'static inline (Rst1_\d+_\d+_\d+_\d+) (sf1_\d+_\d+_\d+_\d+)\(\1 p0, S_Array_i64 \*p1\) \{', text)
        assert match, 'missing emitted replacement'
        soa, function = match.groups()
        probe = r'''
#include <assert.h>
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    bool flag = true; int64_t mass = 7;
    SOA a = {.f0=s_array_make(1,&flag,sizeof flag,NULL,NULL), .f1=s_array_i64_make(1,&mass)};
    int64_t number = 99;
    S_Array_i64 *incoming = s_array_i64_make(1,&number);
    uint64_t identity = s_arc_audit_identity(incoming);
    SOA b = REPLACE(retain_SOA(a),s_array_i64_retain(incoming));
    assert(a.f0 == b.f0 && a.f1 != b.f1 && b.f1 == incoming);
    assert(identity != 0 && s_arc_audit_identity(b.f1) == identity);
    assert(a.f1->data[0] == 7 && b.f1->data[0] == 99);
    const void *roots[] = {a.f0,a.f1,b.f0,b.f1,incoming};
    s_arc_audit_check_roots(roots,5);
    s_array_i64_set(&incoming,0,9);
    assert(b.f1 != incoming && b.f1->data[0] == 99);
    roots[4] = incoming;
    s_arc_audit_check_roots(roots,5);
    release_SOA(a); release_SOA(b); s_array_i64_release(incoming);
    s_arc_audit_check_roots(NULL,0);
    return 0;
}
'''
        probe = probe.replace('REPLACE', function).replace('SOA', soa)
        probe_env = dict(env)
        probe_env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
        execute(text[:text.index('int main(')] + probe, audit, expected=b'', execution_env=probe_env)
    print('PASS whole-column replacement, length traps, nested writeback, zero-copy identities and ARC')

if __name__ == '__main__':
    main()
