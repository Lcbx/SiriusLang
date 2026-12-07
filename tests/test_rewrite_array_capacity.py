#!/usr/bin/env python3
"""Typed empty reservations: length, CoW, ARC, exact capacity and diagnostics."""
import json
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
from benchmark_rewrite_array_sites import SITE_FLAGS, instrument, parse_sites

PROGRAM = '''rec Packed(x: i64, flag: bool)
rec Box(text: string, values: Array[i64])

def capacity() -> i64
	print(17)
	return 3

def main() -> i64
	var ints = Array[i64].with_capacity(capacity())
	print(len(ints))
	print(Box("", ints) == Box("", Array[i64]()))
	print(ints[?0] or -1)
	for i in 0..4
		ints = ints.append(i + 10)
	let saved = ints
	ints[!-1] = 90
	print(saved[!-1])
	print(ints[!-1])
	var floats = Array[f64].with_capacity(2)
	let empty = floats
	floats = floats.append(1.5).append(2.5)
	print(len(empty))
	print(floats[!-1])
	var flags = Array[bool].with_capacity(1)
	flags = flags.append(true).append(false)
	print(flags[!-1])
	var words = Array[string].with_capacity(5)
	words = words.append("a")
	let old = words
	words = words.append("b")
	words[!0] = "z"
	print(old[!0])
	print(words[!-1])
	var rows = Array[Box].with_capacity(7)
	rows = rows.append(Box("box", ints))
	print(rows[!0].text)
	print(rows[!0].values[!-1])
	var packed = Array[Packed].with_capacity(3)
	packed = packed.append(Packed(5, true)).append(Packed(6, false))
	print(packed[!1].x)
	print(packed[!0].flag)
	let zero = Array[i64].with_capacity(0)
	print(len(zero.append(8)))
	let unused = Array[Box].with_capacity(9)
	print(len(unused))
	return 0
'''
EXPECTED = b'17\n0\ntrue\n-1\n13\n90\n0\n2.5\nfalse\na\nb\nbox\n90\n6\ntrue\n1\n0\n'
SLOW = ('-DSIRIUS_ARRAY_APPEND_SLOW',)
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    S_Array_i64 *a = s_array_i64_with_capacity(17);
    S_Array *b = s_array_with_capacity(17, sizeof(double), NULL, NULL);
    assert(a->length == 0 && a->capacity == 17);
    assert(b->length == 0 && b->capacity == 17);
    S_Array_i64 *original_a = a;
    void *data = b->data;
    for (int i = 0; i < 17; ++i) {
        a = s_array_i64_append_cell(a, i);
        double x = i + .5;
        b = s_array_trivial_append(b, &x, sizeof x);
    }
    assert(a == original_a && b->data == data && a->length == 17 && b->length == 17);
    assert(a->capacity == 17 && b->capacity == 17);
    assert(a->data[16] == 16 && *(const double *)s_array_at(b, 16) == 16.5);
    s_array_i64_release(a);
    s_array_release(b);
    return 0;
}
'''


APPEND_PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <math.h>
static void copy_double(void *dst, const void *src) { memcpy(dst, src, sizeof(double)); }
static void drop_double(void *item) { (void)item; }
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    S_Array_i64 *a = s_array_i64_with_capacity(3);
    S_Array *b = s_array_with_capacity(3, sizeof(double), NULL, NULL);
    double x = -0.0;
    if (argc > 1) {
        if (!strcmp(argv[1], "width")) (void)s_array_trivial_append(b, &x, sizeof(bool));
        if (!strcmp(argv[1], "managed")) {
            S_Array *managed = s_array_with_capacity(3, sizeof x, copy_double, drop_double);
            (void)s_array_trivial_append(managed, &x, sizeof x);
        }
        if (!strcmp(argv[1], "null")) (void)s_array_trivial_append(NULL, &x, sizeof x);
        return 2;
    }
    S_Array_i64 *before_a = a;
    S_Array *before_b = b;
    void *data = b->data;
    a = s_array_i64_append_cell(a, INT64_MIN);
    b = s_array_trivial_append(b, &x, sizeof x);
    assert(a == before_a && b == before_b && b->data == data);
    assert(a->length == 1 && b->length == 1);
    S_Array_i64 *old_a = s_array_i64_retain(a);
    S_Array *old_b = s_array_retain(b);
    x = 7.5;
    a = s_array_i64_append_cell(a, 2);
    b = s_array_trivial_append(b, &x, sizeof x);
    assert(a != old_a && b != old_b && old_a->length == 1 && old_b->length == 1);
    assert(old_a->data[0] == INT64_MIN && signbit(*(const double *)old_b->data));
    for (int i = 2; i < 12; ++i) {
        a = s_array_i64_append_cell(a, i + 1);
        x = i + .5;
        b = s_array_trivial_append(b, &x, sizeof x);
    }
    assert(a->length == 12 && b->length == 12 && a->data[11] == 12);
    assert(*(const double *)s_array_at(b, 11) == 11.5);
    assert(signbit(*(const double *)b->data));
    s_array_i64_release(a); s_array_i64_release(old_a);
    s_array_release(b); s_array_release(old_b);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='array-capacity-') as td:
        root = Path(td)
        source, generated, binary = root/'main.sirius', root/'main.c', executable_path(root/'native')
        source.write_text(PROGRAM)
        def emit(*opts):
            generated.unlink(missing_ok=True)
            result = run_command([compiler, *opts, source, generated], capture_output=True, timeout=90)
            assert result.returncode == 0, result
            return generated.read_text()
        def native(code, flags, expected=EXPECTED, error=None):
            generated.write_text(code)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            assert normalize_newlines(r.stdout) == expected, r
            if error is not None:
                assert r.returncode == 1 and error in r.stderr, r
            else:
                assert r.returncode == 0, r
                if ARC_FLAGS[0] in flags:
                    assert normalize_newlines(r.stderr) == b'Sirius ARC audit: clean exit\n', r
            return r
        for policy in POLICIES:
            text = emit(*policy)
            assert 's_array_i64_with_capacity(' in text and 's_array_with_capacity(' in text
            assert 's_array_i64_append_cell(' in text and 's_array_trivial_append(' in text
            native(text, ARC_FLAGS)
            native(text, ARC_FLAGS + SLOW)
        reuse = emit('--reuse-slots')
        loans = emit('--loan-audit', '--reuse-slots')
        slots = emit('--slot-audit')
        check_loans(reuse, loans)
        check_slots(slots, reuse)
        native(loans, ARC_FLAGS)
        native(slots, ARC_FLAGS)
        text = emit()
        native(text, ARC_FLAGS + ('-DSIRIUS_EMPTY_I64_SENTINEL', '-DSIRIUS_LAZY_EMPTY_ARRAY_DATA'))
        native(emit('--experimental-soa'), ARC_FLAGS + ('-DSIRIUS_EXPERIMENTAL_SOA',))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(text, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Independent site and byte ledgers must count spare capacity as slack.
        profiled, sites = instrument(emit('--escape-report'))
        report = parse_sites(native(profiled, MEMORY + PROFILE + SITE_FLAGS).stderr, sites)
        assert any(row['constructor'] == 'with_capacity' and row['max_capacity'] == 9 and row['max_length'] == 0 for row in report['sites']), report
        r = native(PROBE, MEMORY + PROFILE, b'')
        profile = checked_profile(r.stderr)
        assert profile['ownership']['i64_grow'] == profile['ownership']['array_grow'] == 0, profile
        assert profile == checked_profile(native(PROBE, MEMORY + PROFILE + SLOW, b'').stderr)
        probe_flags = ((), SLOW, ('-DSIRIUS_EMPTY_I64_SENTINEL', '-DSIRIUS_LAZY_EMPTY_ARRAY_DATA'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            probe_flags += (('-fsanitize=address,undefined', '-fno-omit-frame-pointer'),)
        for extra in probe_flags:
            flags = ARC_FLAGS + extra
            generated.write_text(APPEND_PROBE)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            env = dict(ENV, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='0', SIRIUS_ARC_AUDIT_MIR_INTERVAL='0')
            r = run_command([binary], env=env, capture_output=True, timeout=30)
            assert r.returncode == 0 and not r.stdout and b'clean exit' in r.stderr, r
            for case, diagnostic in [('width', b'invalid trivial array storage'), ('managed', b'invalid trivial array storage'), ('null', b'null array')]:
                r = run_command([binary, case], env=env, capture_output=True, timeout=30)
                assert r.returncode == 1 and diagnostic in r.stderr, (case, r)
        # Clone-site instrumentation must attribute shared-buffer slow-path
        # calls to the inline helper's generated source line, not runtime site 0.
        source.write_text('''def main() -> i64
	var a = [1.0, 2.0]
	let old = a
	a = a.append(3.0)
	let middle = a
	a[!0] = 4.0
	print(old[!0])
	print(middle[!0])
	print(a[!0])
	return 0
''')
        emit()
        report = run_command([sys.executable, ROOT/'tools/profile_rewrite_clone_sites.py', '--cc', cc, generated], capture_output=True, timeout=90)
        assert report.returncode == 0, report
        sites = json.loads(report.stdout)['sites']
        for helper in ('s_array_trivial_append', 's_array_trivial_set'):
            assert any(row['line'] > 0 and helper+'(' in row['code'] and row['clones'] == 1 for row in sites), sites
        for expr, error in (('Array[i64].with_capacity(-1)', b'negative array capacity'),
                            ('Array[string].with_capacity(-1)', b'negative array capacity'),
                            ('Array[i64].with_capacity(9223372036854775807)', b'array too large'),
                            ('Array[f64].with_capacity(9223372036854775807)', b'array too large'),
                            ('Array[i64].with_capacity(4)[!0]', b'index out of bounds')):
            source.write_text(f'def main() -> i64\n\tlet a = {expr}\n\treturn 0\n')
            native(emit(), (), b'', error)
        for expr in ('Array[i64].with_capacity(true)', 'Array[f64].with_capacity(1.0)',
                     'Array[i64].with_capacity()', 'Array[i64].with_capacity(1, 2)',
                     'Array[Unknown].with_capacity(1)', 'SoA[Packed].with_capacity(1)'):
            source.write_text(f'rec Packed(x: i64, flag: bool)\ndef main() -> i64\n\tlet a = {expr}\n\treturn 0\n')
            generated.unlink(missing_ok=True)
            r = run_command([compiler, source, generated], capture_output=True, timeout=90)
            assert r.returncode == 1 and not generated.exists(), (expr, r)
    print('PASS array capacity: exact reservation, six policies, ARC, layout, ledgers and invalid programs')


if __name__ == '__main__':
    main()
