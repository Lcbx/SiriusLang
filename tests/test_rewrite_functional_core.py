#!/usr/bin/env python3
"""Ordinary generic functional helpers: order, empty inputs and managed snapshots."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_loan_operands import check as check_loans

CALLBACKS = '''export rec Item(text: string, values: Array[i64])
export def positive(value: i64) -> bool
	return value > 0
export def decimal(acc: i64, digit: i64) -> i64
	return acc * 10 + digit
export def wrong_result(acc: i64, digit: i64) -> string
	return str(acc + digit)
export def selected(item: Item) -> bool
	return len(item.values) > 1
export def rejected(item: Item) -> bool
	return false
export def accepted(item: Item) -> bool
	return true
export def choose(flag: bool) -> Fn[Item, bool]
	if flag
		return selected
	return rejected
export def digits(acc: string, digit: i64) -> string
	return acc + str(digit)
export def collect(acc: Array[string], item: Item) -> Array[string]
	return acc.append(item.text)
export def decorate(item: Item, context: Item) -> Item
	return Item(context.text + item.text, context.values.append(len(item.values)))
export def combine(left: string, right: i64) -> Item
	return Item(left + str(right), [right])
export def trap_predicate(item: Item) -> bool
	let empty = Array[i64]()
	return empty[!0] == 0
export def trap_fold(acc: string, digit: i64) -> string
	let empty = Array[string]()
	return empty[!0]
export def trap_context(item: Item, context: Item) -> Item
	let empty = Array[Item]()
	return empty[!0]
export def trap_zip(left: string, right: i64) -> Item
	let empty = Array[Item]()
	return empty[!0]
export def square(index: i64) -> i64
	return index * index
export def make_item(index: i64) -> Item
	return Item(str(index), [index])
export def trap_generate(index: i64) -> Item
	let empty = Array[Item]()
	return empty[!0]
export def indexed(index: i64, item: Item) -> Item
	return Item(str(index) + item.text, item.values.append(index))
export def trap_indexed(index: i64, item: Item) -> Item
	let empty = Array[Item]()
	return empty[!0]
export def trap_after_first(item: Item) -> bool
	if len(item.values) == 1
		let empty = Array[i64]()
		return empty[!0] == 0
	return len(item.values) == 2
export def impure(item: Item) -> bool
	print(item.text)
	return true
'''
HEADER = '''import Std.FunctionalCore alias F
import Callbacks alias C
'''
BODY = '''def main() -> i64
	let positive = F.filter([-1, 2, 0, 3], C.positive)
	print(len(positive))
	print(positive[!1])
	print(F.fold([1,2,3], 0, C.decimal))
	print(F.scan([1,2,3], 0, C.decimal)[!2])
	let input = [C.Item("a", [1,2]), C.Item("b", [3]), C.Item("c", [4,5])]
	let empty = Array[C.Item]()
	let predicate = C.choose(true)
	var chosen = F.filter(input, predicate)
	print(len(chosen))
	print(chosen[!0].text + chosen[!1].text)
	chosen[!0].values[!0] = 99
	print(input[!0].values[!0])
	print(len(F.filter(input, C.rejected)))
	print(len(F.filter(input, C.accepted)))
	print(len(F.filter(empty, C.trap_predicate)))
	print(F.fold([1,2,3], "start", C.digits))
	print(F.fold(Array[i64](), "seed", C.trap_fold))
	let initial = ["seed"]
	var accumulated = F.fold(input, initial, C.collect)
	print(accumulated[!3])
	accumulated[!0] = "changed"
	print(initial[!0])
	var prefixes = F.scan(input, initial, C.collect)
	print(len(prefixes))
	print(len(prefixes[!0]))
	print(len(prefixes[!2]))
	print(prefixes[!3][!3])
	prefixes[!2][!0] = "changed"
	print(prefixes[!1][!0])
	print(prefixes[!3][!0])
	print(initial[!0])
	let zero = F.scan(Array[i64](), "seed", C.trap_fold)
	print(len(zero))
	print(zero[!0])
	let digits = F.scan([1,2,3], "", C.digits)
	print(digits[!1])
	print(digits[!2])
	print(digits[!3])
	let context = C.Item("prefix", [9])
	var decorated = F.map_with_context(input, context, C.decorate)
	print(decorated[!1].text)
	print(decorated[!0].values[!1])
	decorated[!0].values[!0] = 99
	print(decorated[!1].values[!0])
	print(context.values[!0])
	print(len(F.map_with_context(empty, context, C.trap_context)))
	let pair = F.zip_with(["x", "y", "z"], [1,2], C.combine)
	print(len(pair))
	print(pair[!1].text)
	let other = F.zip_with(["x"], [1,2], C.combine)
	print(len(other))
	print(other[!0].values[!0])
	print(len(F.zip_with(Array[string](), [1], C.trap_zip)))
	print(len(F.zip_with(["x"], Array[i64](), C.trap_zip)))
	print(F.generate(4, C.square)[!3])
	var generated = F.generate(3, C.make_item)
	print(len(generated))
	print(generated[!2].text)
	generated[!0].values[!0] = 99
	print(generated[!1].values[!0])
	print(len(F.generate(0, C.trap_generate)))
	print(len(F.generate(-2, C.trap_generate)))
	var indexed = F.map_indexed(input, C.indexed)
	print(indexed[!2].text)
	print(indexed[!2].values[!2])
	indexed[!0].values[!0] = 77
	print(input[!0].values[!0])
	print(len(F.map_indexed(empty, C.trap_indexed)))
	print(F.count_if(input, predicate))
	print(F.count_if(empty, C.trap_predicate))
	print(F.count_if([-1, 0, 2, 3], C.positive))
	print(F.find_index(input, C.selected))
	print(F.find_index(input, C.rejected))
	print(F.find_index(empty, C.trap_predicate))
	print(F.find_index([-2, 0, 5, 6], C.positive))
	print(F.any(input, predicate))
	print(F.any(input, C.rejected))
	print(F.any(empty, C.trap_predicate))
	print(F.all(input, C.accepted))
	print(F.all(input, C.selected))
	print(F.all(empty, C.trap_predicate))
	let true_first = [C.Item("first", [1,2]), C.Item("trap", [1])]
	let false_first = [C.Item("first", [1,2,3]), C.Item("trap", [1])]
	print(F.any(true_first, C.trap_after_first))
	print(F.find_index(true_first, C.trap_after_first))
	print(F.all(false_first, C.trap_after_first))
	return 0
'''
EXPECTED = b'2\n3\n123\n12\n2\nac\n1\n0\n3\n0\nstart123\nseed\nc\nseed\n4\n1\n3\nc\nseed\nseed\nseed\n1\nseed\n1\n12\n123\nprefixb\n2\n9\n9\n0\n2\ny2\n1\n1\n0\n0\n' + b'9\n3\n2\n1\n0\n0\n2c\n2\n1\n0\n2\n0\n2\n0\n-1\n-1\n2\ntrue\nfalse\nfalse\ntrue\nfalse\ntrue\ntrue\n0\nfalse\n'
INVALID = (
    ('F.generate(2, C.selected)', 'generic argument type mismatch'),
    ('F.generate("bad", C.square)', 'argument type mismatch'),
    ('F.map_indexed([1], C.indexed)', 'generic argument type mismatch'),
    ('F.map_indexed([1], C.square)', 'generic argument type mismatch'),
    ('F.count_if([1], C.square)', 'generic argument type mismatch'),
    ('F.find_index([1], C.selected)', 'generic argument type mismatch'),
    ('F.any([1], C.square)', 'generic argument type mismatch'),
    ('F.all([C.Item("a", [1])], C.impure)', None),
    ('F.filter([1], C.selected)', 'generic argument type mismatch'),
    ('F.filter([C.Item("a", [1])], C.impure)', None),
    ('F.filter([C.Item("a", [1])], C.collect)', 'generic argument type mismatch'),
    ('F.fold([1], 0, C.digits)', 'generic argument type mismatch'),
    ('F.scan([1], 0, C.digits)', 'generic argument type mismatch'),
    ('F.fold([1], 0, C.wrong_result)', 'generic argument type mismatch'),
    ('F.scan([1], 0, C.wrong_result)', 'generic argument type mismatch'),
    ('F.map_with_context([C.Item("a", [1])], "bad", C.decorate)', 'generic argument type mismatch'),
    ('F.zip_with([1], [2], C.combine)', 'generic argument type mismatch'),
)


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-functional-core-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/FunctionalCore.sirius', root/'Std/FunctionalCore.sirius')
        (root/'Callbacks.sirius').write_text(CALLBACKS)
        source = root/'Main.sirius'
        source.write_text(HEADER + BODY)
        generated, binary = root/'generated.c', executable_path(root/'native')

        def emit(policy=(), audit=False):
            generated.unlink(missing_ok=True)
            command = [compiler, *(['--loan-audit'] if audit else []),
                       '--compile-modules' + (policy[0][1:] if policy else ''), root, 'Main', generated]
            return run_command(command, capture_output=True, timeout=90)

        def native(extra=()):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), result

        for policy in POLICIES:
            for audit in (False, True):
                result = emit(policy, audit)
                assert result.returncode == 0, (policy, audit, result)
                text = generated.read_text()
                assert 's_map_' not in text
                if audit:
                    check_loans(plain, text)
                else:
                    plain = text
                native()
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        for expression, message in INVALID:
            source.write_text(HEADER + f'def main() -> i64\n\tlet invalid = {expression}\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and not generated.exists(), (expression, result)
            if message:
                assert message.encode() in result.stderr + result.stdout, (expression, result)
        print('PASS ordinary functional helpers, managed snapshots, empty inputs and invalid signatures across all ownership policies')


if __name__ == '__main__':
    main()
