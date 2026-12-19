#!/usr/bin/env python3
"""Structural literals use canonical layouts, source-order evaluation and ordinary ownership."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import module_compile_flags, ownership_policies, run_command
from rewrite_paths import ENTRY, MODULES
from check_rewrite_loan_operands import check as check_loans

MODULE = '''export rec Item(z: string, a: Array[i64])
export def make(value)
	return {z = value, a = [1, 2]}
export def count(item) -> i64
	return len(item.a)
'''
PROGRAM = '''import Other alias O
rec Item(a: Array[i64], z: string)
rec Empty()
rec Left(n: i64)
rec Right(text: string)
let Choice = Left | Right
rec Wrapper(choice: Choice)
rec Inner(values: Array[string])
rec Outer(inner: Inner)
rec A(x: i64)
rec B(x: i64)
let Ambiguous = A | B
def mark(n: i64) -> i64
	print(n)
	return n
def identity(x: Item) -> Item
	return x
def empty() -> Item
	return {z = "empty", a = []}
def wrap() -> Wrapper
	return {choice = {n = 9}}
def main() -> i64
	let order = {z = mark(1), a = mark(2)}
	print(order.z)
	print(order.a)
	let e: Empty = {}
	print(e == Empty())
	var item: Item = {z = "original", a = [3, 4]}
	let saved = item
	item.a[!0] = 8
	print(saved.a[!0])
	print(item.a[!0])
	print(identity({a = [], z = "typed"}).z)
	print(len(empty().a))
	item = {z = "assigned", a = []}
	print(len(item.a))
	let nested: Outer = {inner = {values = []}}
	print(len(nested.inner.values))
	let rows: Array[Item] = [{a = [], z = "first"}, {z = "second", a = [7]}]
	print(rows[!1].a[!0])
	let other: O.Item = O.make("imported")
	print(other.z)
	print(O.count({a = [1, 2, 3], z = "count"}))
	let a = {name = "x", data = [1]}
	let b = {data = [1], name = "x"}
	print(a == b)
	let c = wrap()
	print(Choice.index(c.choice))
	let union: Choice = {text = "right"}
	print(Choice.index(union))
	let first = [ {name = "row", data = [1, 2]} ]
	var second = first
	second[!0].data[!0] = 99
	print(first[!0].data[!0])
	print(second[!0].data[!0])
	let message = f"value=${{x = 5}.x}"
	print(message)
	return 0
'''
EXPECTED = b'1\n2\n1\n2\ntrue\n3\n8\ntyped\n0\n0\n0\n7\nimported\n3\ntrue\n0\n1\n1\n99\nvalue=5\n'
INVALID = [
    ('let x = {a = 1, a = 2}', 'duplicate or invalid record literal field'),
    ('let x = {a}', 'expected'),
    ('let x = {1 = 2}', 'expected record field name'),
    ('let x = {a = 1,}', 'expected record field after comma'),
    ('let x = {a = []}', 'empty array literal'),
    ('let x: Item = {z = "x"}', 'type mismatch'),
    ('let x: Item = {a = [1], z = 2}', 'record field type mismatch'),
    ('let x: Item = {a = [1], z = "x", extra = 1}', 'type mismatch'),
    ('let x: Ambiguous = {x = 1}', 'ambiguous union injection'),
    ('let x = {a = 1}\n\tx.a = 2', 'immutable'),
    ('let x = {a = 1}\n\tprint(x.b)', 'unknown record field'),
]


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / 'Other.sirius').write_text(MODULE)
        source = root / 'Main.sirius'
        source.write_text(PROGRAM)
        generated, binary = root / 'generated.c', executable_path(root / 'native')

        def emit(policy=(), audit=False):
            generated.unlink(missing_ok=True)
            command = [compiler, *(['--loan-audit'] if audit else []),
                       *module_compile_flags(policy), root, 'Main', generated]
            return run_command(command, capture_output=True, timeout=90)

        def native(extra=()):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), result

        for policy in policies:
            for audit in (False, True):
                result = emit(policy, audit)
                assert result.returncode == 0, (policy, audit, result)
                text = generated.read_text()
                if audit:
                    check_loans(plain, text)
                else:
                    plain = text
                native()
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        header = PROGRAM.split('def mark(')[0]
        for statement, diagnostic in INVALID:
            source.write_text(header + 'def main() -> i64\n\t' + statement + '\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and not generated.exists(), (statement, result)
            assert diagnostic.encode() in result.stderr + result.stdout, (statement, result)
        print('PASS structural literals, contextual types, generic module results, ARC/loans and invalid literals')


if __name__ == '__main__':
    main()
