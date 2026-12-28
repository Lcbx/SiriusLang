#!/usr/bin/env python3
"""First-class column arrays: value semantics, canonical typing and native audits."""
import os
import re
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from test_support import ownership_policies, run_command
from rewrite_paths import ENTRY, MODULES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''enum Tag
	First
	Second
rec Row(flag: bool, mass: i64, tag: Tag)
rec Box(rows: SoA[Row])
def make() -> SoA[Row]
	return SoA[Row]().append(Row(true, 7, Tag.First())).append(Row(false, 8, Tag.Second()))
def project(p: SoA[Row])
	return p.mass
def temporary() -> Array[i64]
	return make().mass
def size(p: Array[i64]) -> i64
	return len(p)
def main() -> i64
	var rows = make()
	let masses: Array[i64] = rows.mass
	var copy = rows.mass
	let flags: Array[bool] = rows.flag
	let tags: Array[Tag] = rows.tag
	print(size(masses))
	print(flags[!-1])
	print(Tag.index(tags[!-1]))
	rows.mass[!0] = 100
	print(masses[!0])
	print(rows.mass[!0])
	copy[!1] = 200
	copy = copy.append(300)
	print(rows.mass[!1])
	print(copy[!-1])
	print(len(rows))
	rows = rows.append(Row(true, 90, Tag.First()))
	print(len(masses))
	print(len(rows))
	print(project(rows)[!-1])
	print(project(rows)[!0])
	print(temporary()[!1])
	let nested = Box(rows).rows.mass
	print(nested[!0])
	let empty = SoA[Row]().mass
	print(len(empty))
	print(rows.mass[?0] or -1)
	print(rows.mass[?100] or -1)
	let packed = [masses, nested]
	print(packed[!0][!0])
	let d = Dict[i64, Array[i64]]().insert(1, rows.mass)
	print(d[!1][!-1])
	return 0
'''
EXPECTED = b'2\nfalse\n1\n7\n100\n8\n300\n2\n2\n3\n90\n100\n8\n100\n0\n100\n-1\n7\n90\n'


# Use an actual nested loan and a last-use owning projection. The selected
# column transfers while its managed sibling is destroyed.
OWNERSHIP = '''rec Row(label: string, mass: i64)
rec Box(rows: SoA[Row])
def array_size(p: Array[i64]) -> i64
	return len(p)
def size(p: Box) -> i64
	return len(p.rows.mass) + array_size(p.rows.mass)
def consume(p: SoA[Row]) -> Array[i64]
	var q = p
	q.mass[!0] = 8
	return q.mass
def main() -> i64
	let a = SoA[Row]().append(Row(str(7), 7))
	print(size(Box(a)))
	let b = consume(a)
	print(b[!0])
	return 0
'''


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'projection.sirius', root / 'projection.c'
        binary = executable_path(root / 'projection')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, expected=EXPECTED):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
        for policy in policies:
            text = emit(*policy)
            # Actual projection from a SoA field retains an ordinary array.
            assert 's_array_i64_retain(' in text and 's_array_retain(' in text
            execute(text, ())
            execute(text, audit)
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Cross-module result inference and generic specialization.
        (root / 'Rows.sirius').write_text('export rec Row(mass: i64, flag: bool)\n'
            'export def project(p: SoA[Row])\n\treturn p.mass\n'
            'export def generic(p)\n\treturn p.flag\n', encoding='utf-8')
        (root / 'Main.sirius').write_text('import Rows alias R\n'
            'def main() -> i64\n\tlet p = SoA[R.Row]().append(R.Row(42, true))\n'
            '\tprint(R.project(p)[!0])\n\tprint(R.generic(p)[!0])\n\treturn 0\n', encoding='utf-8')
        run_command([str(compiler), '--compile-modules', str(root), 'Main', str(generated)], check=True, timeout=120)
        execute(generated.read_text(), audit, expected=b'42\ntrue\n')
        # Invoke the actual emitted projection from C. The ordinary array
        # returned by Sirius must be the same object, with exactly one new
        # reference, and detach on mutation in either direction.
        source.write_text('rec Row(flag: bool, mass: i64)\n'
            'def projection(p: SoA[Row]) -> Array[i64]\n\treturn p.mass\n'
            'def main() -> i64\n\tlet a = SoA[Row]().append(Row(true, 7))\n'
            '\tlet b = projection(a)\n\treturn b[!0]\n', encoding='utf-8')
        text = emit()
        match = re.search(r'static inline S_Array_i64 \*(sf1_\d+_\d+_\d+_\d+)\((Rst1_\d+_\d+_\d+_\d+) p0\) \{', text)
        assert match, 'missing emitted projection'
        function, soa = match.groups()
        probe = r'''
#include <assert.h>
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    bool flag = true; int64_t mass = 7;
    SOA a = {.f0=s_array_make(1,&flag,sizeof flag,NULL,NULL), .f1=s_array_i64_make(1,&mass)};
    uint64_t before = s_arc_audit_identity(a.f1);
    assert(before != 0 && a.f1->refcount == 1);
    S_Array_i64 *b = PROJECTION(a);
    assert(a.f1 == b && s_arc_audit_identity(b) == before && b->refcount == 2);
    const void *roots[] = {a.f0,a.f1,b};
    s_arc_audit_check_roots(roots,3);
    s_array_i64_set(&b,0,9);
    assert(a.f1 != b && a.f1->data[0] == 7 && b->data[0] == 9);
    roots[2] = b;
    s_arc_audit_check_roots(roots,3);
    release_SOA(a);
    assert(b->data[0] == 9 && b->refcount == 1);
    s_array_i64_release(b);
    s_arc_audit_check_roots(NULL,0);
    return 0;
}
'''
        probe = probe.replace('PROJECTION', function).replace('SOA', soa)
        generated.write_text(text[:text.index('int main(')] + probe)
        compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
        probe_env = dict(env)
        probe_env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
        r = run_command([str(binary)], env=probe_env, capture_output=True, timeout=30)
        assert (r.returncode, r.stdout, normalize_newlines(r.stderr)) == (0, b'', b'Sirius ARC audit: clean exit\n'), r
        # Both optimizations use the ordinary field pipeline; verify actual
        # emitted operations as well as native values and independent audits.
        source.write_text(OWNERSHIP, encoding='utf-8')
        expected = b'2\n8\n'
        text = emit()
        assert re.search(r'borrowed\d+\.f\d+\.f\d+->length;', text), 'missing direct path length'
        assert re.search(r'borrowed\d+ = borrowed\d+\.f\d+\.f\d+;', text), 'missing flattened column loan'
        assert re.search(r'S_Array_i64 \*taken = \w+\[\d+\]\.f\d+;', text), 'missing consuming field extraction'
        for policy in policies:
            execute(emit(*policy), audit, expected=expected)
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(text, audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'), expected=expected)
    print('PASS first-class SoA projections, independent snapshots, native ownership modes and module inference')

if __name__ == '__main__':
    main()
