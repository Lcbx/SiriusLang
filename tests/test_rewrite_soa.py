#!/usr/bin/env python3
"""Differential grouped primitive-column storage, under all ownership modes."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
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
BOUNDS = (
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tlet a = [P(1, true)]\n\tprint(a[!1].x)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tvar a = [P(1, true)]\n\ta[!-2] = P(2, false)\n\treturn 0\n',
    'rec P(x: i64, b: bool)\ndef main() -> i64\n\tvar a = Array[P]()\n\ta[!0] = P(2, false)\n\treturn 0\n',
)


# Exercise the consuming-read ABI directly; MIR currently does not infer a
# consuming extraction for a trivial record. The miss must also consume.
RUNTIME_PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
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
    s_array_release_moved(saved);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'layout.sirius', root / 'layout.c'
        binary = executable_path(root / 'layout')
        for soa in (False, True):
            flags = ('-DSIRIUS_ARC_AUDIT',) + (('-DSIRIUS_EXPERIMENTAL_SOA',) if soa else ())
            runtime = cache.runtime(flags)
            option = ['--experimental-soa'] if soa else []
            for program, expected in ((PROGRAM, EXPECTED), (MIXED, MIXED_EXPECTED)):
                source.write_text(program, encoding='utf-8')
                for policy in POLICIES:
                    run_command([str(compiler), *option, *policy, str(source), str(generated)], check=True, timeout=120)
                    text = generated.read_text(encoding='utf-8')
                    assert ('s_array_make_soa(' in text) == soa, (soa, policy)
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


if __name__ == '__main__':
    main()
