#!/usr/bin/env python3
"""Typed empty reservations: length, CoW, ARC, exact capacity and diagnostics."""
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
        a = s_array_i64_append_take(a, i);
        double x = i + .5;
        b = s_array_append_item_take(b, &x);
    }
    assert(a == original_a && b->data == data && a->length == 17 && b->length == 17);
    assert(a->capacity == 17 && b->capacity == 17);
    assert(a->data[16] == 16 && *(const double *)s_array_at(b, 16) == 16.5);
    s_array_i64_release(a);
    s_array_release(b);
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
            native(text, ARC_FLAGS)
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
