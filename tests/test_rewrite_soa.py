#!/usr/bin/env python3
"""Differential grouped primitive-column storage, under all ownership modes."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import run_command
from instrument_rewrite_loans import instrument
from check_rewrite_slot_occupancy import check
from test_rewrite_array_layout import PROGRAM as MIXED, EXPECTED as MIXED_EXPECTED, POLICIES

PROGRAM = '''enum Tag
	First
	Second
rec Row(a: bool, b: i64, c: bool, tag: Tag, z: i64)
rec Other(s: string)
let Choice = Row | Other
rec Box(items: Array[Row])
def make(n: i64) -> Array[Row]
	var a = Array[Row]()
	for i in 0..n
		a = a.append(Row(i % 2 == 0, i, i % 3 == 0, Tag.Second(), -i))
	return a
def check(a: Array[Row], n: i64) -> i64
	var errors = 0
	for i in 0..n
		let x = a[!i]
		if x != Row(i % 2 == 0, i, i % 3 == 0, Tag.Second(), -i)
			errors += 1
	return errors
def update(input: Box) -> Box
	var box = input
	box.items[!0].b += 1000
	box.items[!-1] = Row(false, 91, true, Tag.First(), 92)
	box.items = box.items.append(box.items[!0])
	return box
def main() -> i64
	let a = make(257)
	let b = make(257)
	print(check(a, 257))
	print(Box(a) == Box(b))
	let box = update(Box(a))
	print(Box(a) != box)
	print(len(box.items))
	print(check(a, 257))
	print(box.items[!0].b)
	print(box.items[!-2].z)
	print(box.items[!-1].b)
	print(box.items[?-1]!.a)
	print((box.items[?258] or Row(false, 7, false, Tag.First(), 0)).b)
	print((box.items[?-259] or Row(false, 8, false, Tag.First(), 0)).b)
	let wrapped: Array[Choice] = a
	print(wrapped[!128] == Choice.Row(a[!128]))
	let temporary: Array[Choice] = make(5)
	print(temporary[!-1] == Choice.Row(Row(true, 4, false, Tag.Second(), -4)))
	let nested = [[a[!0]], [a[!-1]]]
	print(nested[!1][!0].b)
	let d = Dict[i64, Array[Row]]().insert(1, a).insert(2, box.items)
	print(d[!2][!-1].b)
	var empty = Array[Row]()
	let saved = empty
	empty = empty.append(a[!0])
	print(len(saved))
	print(empty[!0].b)
	return 0
'''
EXPECTED = b'0\ntrue\ntrue\n258\n0\n1000\n92\n1000\ntrue\n7\n8\ntrue\ntrue\n256\n1000\n0\n0\n'
# Nonzero sentinels in every field catch accidentally using a partial row
# for a multi-field observation, return, mutation, or whole-row comparison.
FIELDS = """enum Tag
	First
	Second
rec Row(a: bool, b: i64, c: Tag, d: i64)
def read_flag(a: Array[Row]) -> bool
	return a[!-1].a
def read_word(a: Array[Row]) -> i64
	return a[!0].b
def read_tag(a: Array[Row]) -> i64
	return Tag.index(a[!-1].c)
def read_last(a: Array[Row]) -> i64
	return a[!0].d
def read_two(a: Array[Row]) -> i64
	let row = a[!0]
	return row.b + row.d
def escape(a: Array[Row]) -> Row
	return a[!-1]
def branch(a: Array[Row], flag: bool) -> i64
	let row = a[!0]
	if flag
		return row.b
	return row.d
def update(a: Array[Row]) -> Row
	var row = a[!0]
	row.b += 1
	return row
def main() -> i64
	let a = [Row(true, 23, Tag.Second(), -8), Row(true, 14, Tag.First(), 11), Row(false, 91, Tag.Second(), 77)]
	print(read_flag(a))
	print(read_word(a))
	print(read_tag(a))
	print(read_last(a))
	print(read_two(a))
	print(escape(a) == Row(false, 91, Tag.Second(), 77))
	print(branch(a, true))
	print(branch(a, false))
	print(update(a) == Row(true, 24, Tag.Second(), -8))
	print(a[!0] == Row(true, 23, Tag.Second(), -8))
	return 0
"""
FIELDS_EXPECTED = b'false\n23\n1\n-8\n15\ntrue\n23\n-8\ntrue\ntrue\n'
BOUNDS = (
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tlet a = [P(1, true)]\n\tprint(a[!1].x)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tlet a = [P(1, true)]\n\tprint(a[!-2].x)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tlet a = Array[P]()\n\tprint(a[!0].x)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tvar a = [P(1, true)]\n\ta[!-2] = P(2, false)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tvar a = Array[P]()\n\ta[!0] = P(2, false)\n\treturn 0\n',
)


# Exercise the consuming-read ABI directly; MIR currently does not infer a
# consuming extraction for a trivial record. The miss must also consume.
RUNTIME_PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <string.h>
typedef struct { bool a; uint64_t b; bool c; } Row;
static const S_SoaField fields[] = {
    {offsetof(Row, a), sizeof(bool)}, {offsetof(Row, b), sizeof(uint64_t)},
    {offsetof(Row, c), sizeof(bool)}
};
static const S_SoaLayout layout = {sizeof(Row), 3, fields};
int main(int argc, char **argv) {
    (void)argv; s_rewrite_init(argc, argv);
    Row row = {true, 23, false};
    S_Array *a = s_array_make_soa(0, NULL, &layout);
    for (size_t i = 0; i < 17; ++i) {
        row.b = i;
        a = s_array_append_item_take(a, &row);
    }
    if (argc > 1) { (void)s_array_at(a, 0); return 1; }
    S_Array *saved = s_array_retain(a);
    row.b = 99;
    s_array_set_item_take(&a, 2, &row);
    assert(s_array_get_take(a, 2, &row) && row.a && row.b == 99 && !row.c);
    assert(s_array_get_take(s_array_retain(saved), 2, &row) && row.b == 2);
    assert(!s_array_get_take(s_array_retain(saved), 17, &row) && row.b == 2);
    assert(s_array_read_soa(saved, 16, &row) && row.b == 16);
    bool flag = false;
    uint64_t word = 0;
    assert(s_array_read_soa_column(saved, 16, 0, sizeof flag, &flag) && flag);
    assert(s_array_read_soa_column(saved, 16, sizeof(bool), sizeof word, &word) && word == 16);
    assert(!s_array_read_soa_column(saved, -1, sizeof(bool), sizeof word, &word) && word == 16);
    assert(!s_array_read_soa_column(saved, 17, sizeof(bool), sizeof word, &word) && word == 16);
    assert(s_array_read_soa_column(saved, 16, sizeof(bool) + sizeof(uint64_t), sizeof flag, &flag) && !flag);
    /* Odd literal and cloned capacities are deliberately unaligned. */
    Row literal[] = {{true, 23, false}, {false, 44, true}, {true, 61, false}};
    S_Array *odd = s_array_make_soa(3, literal, &layout);
    S_Array *empty = s_array_make_soa(0, NULL, &layout);
    S_SoaColumn column = s_array_soa_column(empty, sizeof(bool), sizeof word);
    assert(!column.data && !column.length);
    s_array_release(empty);
    column = s_array_soa_column(odd, sizeof(bool), sizeof word);
    assert(column.length == 3 && column.data);
    size_t index = s_soa_column_index(column, -3);
    memcpy(&word, column.data + index * sizeof word, sizeof word);
    assert(word == 23);
    index = s_soa_column_index(column, -1);
    memcpy(&word, column.data + index * sizeof word, sizeof word);
    assert(word == 61);
    S_Array *snapshot = s_array_retain(odd);
    row.b = 99;
    s_array_set_item_take(&odd, 1, &row);
    /* Reacquire after mutation; both independently owned arrays still agree
       with their respective logical values. */
    column = s_array_soa_column(odd, sizeof(bool), sizeof word);
    memcpy(&word, column.data + sizeof word, sizeof word);
    assert(word == 99);
    column = s_array_soa_column(snapshot, sizeof(bool), sizeof word);
    memcpy(&word, column.data + sizeof word, sizeof word);
    assert(word == 44);
    odd = s_array_append_item_take(odd, &row);
    column = s_array_soa_column(odd, sizeof(bool), sizeof word);
    assert(column.length == 4);
    memcpy(&word, column.data + 3 * sizeof word, sizeof word);
    assert(word == 99);
    /* Direct scalar update clones a shared group once, then stores in-place.
       Sibling fields and the previous snapshot retain their values. */
    S_Array *previous = s_array_retain(odd);
    word = 1234;
    s_array_set_soa_column(&odd, -1, sizeof(bool), sizeof word, &word);
    assert(odd != previous && s_array_is_unique(odd));
    assert(s_array_read_soa(odd, 3, &row) && row.b == 1234);
    assert(s_array_read_soa(previous, 3, &row) && row.b == 99);
    S_Array *identity = odd;
    flag = !row.a;
    s_array_set_soa_column(&odd, -1, 0, sizeof flag, &flag);
    assert(odd == identity);
    assert(s_array_read_soa(odd, 3, &row) && row.a == flag && row.b == 1234);
    assert(s_array_read_soa(previous, 3, &row) && row.a != flag && row.b == 99);
    s_array_release(previous);
    s_array_release(snapshot);
    s_array_release(odd);
    s_array_release_moved(saved);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    verifier = cache.rewrite_driver('soa-projection-ir', DRIVERS / 'soa_projection_ir.sirius', extra_modules=MODULES)
    result = run_command([str(verifier)], capture_output=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'layout.sirius', root / 'layout.c'
        binary = executable_path(root / 'layout')
        for soa in (False, True):
            flags = ('-DSIRIUS_ARC_AUDIT',) + (('-DSIRIUS_EXPERIMENTAL_SOA',) if soa else ())
            runtime = cache.runtime(flags)
            option = ['--experimental-soa'] if soa else []
            for program, expected in ((PROGRAM, EXPECTED), (MIXED, MIXED_EXPECTED), (FIELDS, FIELDS_EXPECTED)):
                source.write_text(program, encoding='utf-8')
                for policy in POLICIES:
                    run_command([str(compiler), *option, *policy, str(source), str(generated)], check=True, timeout=120)
                    text = generated.read_text(encoding='utf-8')
                    assert ('s_array_make_soa(' in text) == soa, (soa, policy)
                    if program == FIELDS:
                        # Exclude helper definitions: prove selected field calls
                        # really occur in the emitted function bodies.
                        body = text[text.index('S_MIR_FUNCTION('):]
                        selected = set(re.findall(r'array_get_\d+_field_(\d+)\(', body))
                        assert selected == (set('0123') if soa else set()), (soa, policy, selected)
                        assert re.search(r'array_get_\d+\(', body), (soa, policy)
                        assert ('s_array_soa_column(' in text) == soa
                        assert ('s_soa_column_index(' in text) == soa
                    if soa and program == MIXED:
                        # Managed record, nested array and optional cells remain AoS.
                        assert 's_array_make(' in text and 'copy_item_' in text
                    compile_c(cc, generated, binary, runtime, extra_flags=flags)
                    result = run_command([str(binary)], capture_output=True, timeout=30)
                    assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (soa, policy, result)
            for program in BOUNDS:
                source.write_text(program, encoding='utf-8')
                run_command([str(compiler), *option, str(source), str(generated)], check=True)
                compile_c(cc, generated, binary, runtime, extra_flags=flags)
                result = run_command([str(binary)], capture_output=True, timeout=30)
                assert result.returncode != 0 and b'index out of bounds' in result.stderr, result
        flags = ('-DSIRIUS_ARC_AUDIT', '-DSIRIUS_EXPERIMENTAL_SOA')
        runtime = cache.runtime(flags)
        source.write_text(PROGRAM, encoding='utf-8')
        option = ['--experimental-soa']
        for dense, reuse in (([], ['--reuse-slots']), (['--combined-drops'], ['--combined-reuse'])):
            run_command([str(compiler), *option, '--slot-audit', *dense, str(source), str(generated)], check=True)
            reference = generated.read_text(encoding='utf-8')
            run_command([str(compiler), *option, *reuse, str(source), str(generated)], check=True)
            text = generated.read_text(encoding='utf-8')
            assert check(reference, text)['instructions'] > 0
            audited, stats = instrument(text)
            assert stats['definitions'] > 0 and stats['use_sites'] > 0
            generated.write_text(audited, encoding='utf-8')
            compile_c(cc, generated, binary, runtime, extra_flags=flags + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
            env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, EXPECTED, b'Sirius ARC audit: clean exit\n'), result
        generated.write_text(RUNTIME_PROBE, encoding='utf-8')
        for extra in ((), ('-DSIRIUS_LAZY_EMPTY_ARRAY_DATA',)):
            compile_c(cc, generated, binary, cache.runtime(flags + extra), extra_flags=flags + extra)
            result = run_command([str(binary)], capture_output=True, timeout=30)
            assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
            result = run_command([str(binary), 'row-pointer'], capture_output=True, timeout=30)
            assert result.returncode != 0 and b'no addressable row' in result.stderr, result
        print('PASS AoS/SoA: six policies, growth, snapshots, equality, rewraps, managed fallbacks and bounds')
        print('PASS SoA independent loan/occupancy checks and consuming runtime ABI')
        print('PASS SoA single-field eligibility, nonadjacent/CFG barriers, multi-read and multi-definition rejection')


if __name__ == '__main__':
    main()
