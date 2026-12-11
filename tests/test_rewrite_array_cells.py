#!/usr/bin/env python3
"""Checked trivial-cell access, shared fallback and ordinary loop semantics."""
import os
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
from benchmark_rewrite_memory import MEMORY, checked_profile
from benchmark_rewrite_static_literals import PROFILE

SLOW = ('-DSIRIUS_ARRAY_CELL_SLOW',)
EMPTY = ('-DSIRIUS_EMPTY_I64_SENTINEL', '-DSIRIUS_LAZY_EMPTY_ARRAY_DATA')
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1',
           SIRIUS_ARC_AUDIT_REPORT='1')
PROGRAM = '''rec Plain(x: i64, y: f64, flag: bool)
rec Box(items: Array[Plain], values: Array[f64])
rec Managed(text: string)
rec Packed(x: i64, flag: bool)
enum Tag
	First
	Second

def identity(x: i64) -> i64
	return x

def increment(x: i64) -> i64
	return x + 1

def main() -> i64
	var a = [1.0, 2.0, 3.0]
	let initial = a
	var middle = a
	for i in 0..len(a)
		if i == 1
			middle = a
		a[!i] = a[!i] + 10.0
	print(initial[!0])
	print(middle[!0])
	print(middle[!1])
	print(a[!0])
	print(a[!-1])
	a[!-3] = -0.0
	print(a[!0])
	var integers = [1, 2, 3]
	let saved = integers
	for i in 0..len(integers)
		integers[!i] += 5
	integers[!-1] = -9223372036854775807 - 1
	print(saved[!-1])
	print(integers[!0])
	print(integers[!-1])
	var flags = [false, true, false]
	let old_flags = flags
	for i in 0..len(flags)
		flags[!i] = not flags[!i]
	print(old_flags[!0])
	print(flags[!-3])
	print(flags[!1])
	var box = Box([Plain(1, 2.0, true), Plain(3, 4.0, false)], [5.0, 6.0])
	let old = box
	box.items[!0] = box.items[!-1]
	box.items[!-1].x = 7
	box.values[!-1] = 9.0
	print(old.items[!0].x)
	print(old.items[!1].x)
	print(box.items[!0].x)
	print(box.items[!1].x)
	print(box.items[!1].y)
	print(box.items[!1].flag)
	print(old.values[!-1])
	print(box.values[!-1])
	var tags = [Tag.First(), Tag.Second()]
	let old_tags = tags
	tags[!0] = tags[!1]
	print(Tag.index(old_tags[!0]))
	print(Tag.index(tags[!0]))
	var callbacks = [identity, increment]
	let old_callbacks = callbacks
	callbacks[!0] = callbacks[!1]
	let first = old_callbacks[!0]
	let next = callbacks[!0]
	print(first(7))
	print(next(7))
	var packed = [Packed(1, true), Packed(2, false)]
	let old_packed = packed
	packed[!0] = packed[!1]
	print(old_packed[!0].x)
	print(packed[!0].x)
	var managed = [Managed("old"), Managed("other")]
	let old_managed = managed
	managed[!0] = managed[!1]
	print(old_managed[!0].text)
	print(managed[!0].text)
	var growing = Array[f64]()
	for i in 0..20
		growing = growing.append(f64(i))
		growing[!-1] += 1.0
	print(growing[!-1])
	print(growing[?20] or -1.0)
	return 0
'''
EXPECTED = b'1\n11\n2\n11\n13\n-0\n3\n6\n-9223372036854775808\nfalse\ntrue\nfalse\n1\n3\n3\n7\n4\nfalse\n6\n9\n0\n1\n7\n8\n1\n2\nold\nother\n20\n-1\n'

# Verify exact handle identity when unique, detachment when shared, and check
# invalid indices without speculative writes. The helpers are internal C ABI,
# not user-facing pointers. Direct probes also cover invalid layout inputs.
PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <math.h>
#include <string.h>
static void copy_word(void *dst, const void *src) { memcpy(dst, src, sizeof(double)); }
static void drop_word(void *dst) { (void)dst; }
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    const double cells[] = {1.0, -0.0, 3.0};
    const int64_t integers[] = {1, 2, 3};
    S_Array *a = s_array_make(3, cells, sizeof(double), NULL, NULL);
    S_Array_i64 *b = s_array_i64_make(3, integers);
    double x = 4.5;
    if (argc > 1) {
        if (!strcmp(argv[1], "min-read")) (void)s_array_trivial_at(a, INT64_MIN, sizeof x);
        if (!strcmp(argv[1], "min-write")) s_array_i64_write_cell(&b, INT64_MIN, 1);
        if (!strcmp(argv[1], "positive-read")) (void)s_array_i64_read_cell(b, 3);
        if (!strcmp(argv[1], "negative-write")) s_array_trivial_set(&a, -4, &x, sizeof x);
        if (!strcmp(argv[1], "wrong-width")) (void)s_array_trivial_at(a, 0, sizeof(bool));
        if (!strcmp(argv[1], "managed")) {
            S_Array *managed = s_array_make(3, cells, sizeof(double), copy_word, drop_word);
            s_array_trivial_set(&managed, 0, &x, sizeof x);
        }
        if (!strcmp(argv[1], "empty")) {
            S_Array_i64 *empty = s_array_i64_make(0, NULL);
            (void)s_array_i64_read_cell(empty, -1);
        }
        if (!strcmp(argv[1], "empty-generic")) {
            S_Array *empty = s_array_make(0, NULL, sizeof(double), NULL, NULL);
            s_array_trivial_set(&empty, 0, &x, sizeof x);
        }
        if (!strcmp(argv[1], "null")) (void)s_array_trivial_at(NULL, 0, sizeof x);
        if (!strcmp(argv[1], "null-i64")) (void)s_array_i64_read_cell(NULL, 0);
        return 2;
    }
    assert(signbit(*(const double *)s_array_trivial_at(a, -2, sizeof x)));
    assert(s_array_i64_read_cell(b, -3) == 1);
    S_Array *unique_a = a;
    S_Array_i64 *unique_b = b;
    s_array_trivial_set(&a, -1, &x, sizeof x);
    s_array_i64_write_cell(&b, -1, 4);
    assert(a == unique_a && b == unique_b);
    S_Array *old_a = s_array_retain(a);
    S_Array_i64 *old_b = s_array_i64_retain(b);
    x = 8.5;
    s_array_trivial_set(&a, -1, &x, sizeof x);
    s_array_i64_write_cell(&b, -1, 8);
    assert(a != old_a && b != old_b);
    assert(*(const double *)s_array_trivial_at(a, -1, sizeof x) == 8.5);
    assert(*(const double *)s_array_trivial_at(old_a, -1, sizeof x) == 4.5);
    assert(s_array_i64_read_cell(b, -1) == 8 && s_array_i64_read_cell(old_b, -1) == 4);
    const void *roots[] = {a, b, old_a, old_b};
    s_arc_audit_check_roots(roots, 4);
    s_array_release(old_a); s_array_release(a);
    s_array_i64_release(old_b); s_array_i64_release(b);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-cells-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
        source.write_text(PROGRAM)
        def emit(*opts):
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text()
        def native(text, flags, expected=EXPECTED, trap=None):
            generated.write_text(text)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert normalize_newlines(r.stdout) == expected, r
            if trap is not None:
                assert r.returncode == 1 and trap in r.stderr, r
            else:
                assert r.returncode == 0, r
                assert normalize_newlines(r.stderr) == (b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
            return r
        for policy in POLICIES:
            text = emit(*policy)
            for call in ('s_array_i64_read_cell(', 's_array_i64_write_cell(', 's_array_trivial_at(', 's_array_trivial_set('):
                assert call in text, (policy, call)
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + SLOW)
        reuse = emit('--reuse-slots')
        slots = emit('--slot-audit')
        check_slots(slots, reuse)
        loans = emit('--loan-audit', '--reuse-slots')
        check_loans(reuse, loans)
        native(loans, ARC_FLAGS)
        native(slots, ARC_FLAGS)
        text = emit()
        native(text, ARC_FLAGS + EMPTY)
        # Same generated code and exact ownership/byte reports with slow or
        # fast helpers. The direct shared fallback must not skip accounting.
        reports = []
        for extra in ((), SLOW):
            flags = PROFILE + MEMORY + extra
            generated.write_text(text)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([binary], capture_output=True, timeout=30)
            assert r.returncode == 0 and normalize_newlines(r.stdout) == EXPECTED, r
            reports.append(checked_profile(r.stderr))
        assert reports[0] == reports[1], reports
        # The legacy SoA flag must still scatter instead of addressing rows.
        native(emit('--experimental-soa'), ARC_FLAGS + ('-DSIRIUS_EXPERIMENTAL_SOA',))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(text, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Preserve source evaluation order: plain store evaluates RHS before
        # index validation; compound assignment reads the old cell first.
        for op, expected in (('=', b'1\n2\n'), ('+=', b'1\n')):
            source.write_text('''def index() -> i64
	print(1)
	return -2

def value() -> f64
	print(2)
	return 2.0

def main() -> i64
	var a = [1.0]
	a[!index()] ''' + op + ''' value()
	return 0
''')
            bad = emit()
            for extra in ((), SLOW):
                native(bad, extra, expected=expected, trap=b'index out of bounds')
        probe = root/'probe.c'
        probe.write_text(PROBE)
        for extra in ((), SLOW, EMPTY):
            flags = ARC_FLAGS + extra
            compile_c(cc, probe, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([binary], env=dict(ENV, SIRIUS_ARC_AUDIT_ROOT_INTERVAL="0",
                                SIRIUS_ARC_AUDIT_MIR_INTERVAL="0"), capture_output=True, timeout=30)
            assert r.returncode == 0 and not r.stdout and b"clean exit" in r.stderr, r
            for case in ('min-read', 'min-write', 'positive-read', 'negative-write', 'wrong-width',
                         'managed', 'empty', 'empty-generic', 'null', 'null-i64'):
                r = run_command([binary, case], capture_output=True, timeout=30)
                diagnostic = (b'invalid trivial array storage' if case in ('wrong-width', 'managed') else
                              b'null array' if case == 'null-i64' else b'index out of bounds')
                assert r.returncode == 1 and diagnostic in r.stderr and not r.stdout, (case, r)
        print('PASS checked trivial cells: six policies, slow-path parity, ARC/CoW, loan/slot verification, bounds and ABI guards')


if __name__ == '__main__':
    main()
