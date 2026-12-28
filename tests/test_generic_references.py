#!/usr/bin/env python3
"""Contextual generic references, deferred Fn patterns and aggregate library results."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import module_compile_flags, ownership_policies, run_command
from check_rewrite_loan_operands import check as check_loans

CALLBACKS = '''export def identity[T](value: T) -> T
	return value
export def box[T](value: T)
	let local: T = value
	return {value = local}
export def named_identity[T](value: T)
	return value
export def named_recurse[T](value: T)
	return named_recurse(value)
export def named_wrong[T](value: T)
	return false
export def named_bad[T](value: T)
	return value.missing
export def named_conflict[T](value: T)
	if true
		return value
	return false
export def unbox(value)
	return value.value
export def positive(value) -> bool
	return value > 0
export def wrong(value: string, unused) -> string
	return value
export def impure(value)
	print(value)
	return value
export def recurse(value)
	return recurse(value)
export def trap(value)
	let empty = Array[i64]()
	return empty[!0]
export def trap_predicate(value) -> bool
	let empty = Array[i64]()
	return empty[!0] == 0
export def has_data(value) -> bool
	return len(value.data) > 0
'''
HEADER = '''import Std.Functional alias F
import Callbacks alias C
rec Item(text: string, data: Array[i64])
def apply[T, R](callback: Fn[T, R], value: T)
	return callback(value)
def chain[T, U, R](after: Fn[U, R], before: Fn[T, U], value: T)
	return after(before(value))
def wrap[T](value: T) -> Array[T]
	return [value]
def use(f: Fn[i64, i64]) -> i64
	return f(17)
def typed_return() -> Fn[string, string]
	return C.named_identity
def ambiguous[T, R](f: Fn[T, R]) -> bool
	return true
def inferred()
	let a = chain(C.unbox, C.box, 23)
	let b = chain(C.unbox, C.box, "b")
	return {a = a, b = b}
def blind(value, callback)
	return callback(value)
'''
BODY = '''def main() -> i64
	let f: Fn[i64, i64] = C.named_identity
	print(f(42))
	print(use(C.identity))
	let g = typed_return()
	print(g("typed"))
	print(apply(C.identity, wrap(30))[!0])
	print(C.named_identity(15))
	print(apply(C.identity, 16))
	let both = inferred()
	print(both.a)
	print(both.b)
	print(F.map([1, 2], C.box)[!1].value)
	print(len(F.map(Array[string](), C.trap)))
	print(F.count_if([-1, 2], C.positive))
	let values = [Item("a", [1]), Item("b", [2])]
	var pairs = F.zip(values, ["first", "second", "extra"])
	print(len(pairs))
	print(pairs[!1].right)
	pairs[!0].left.data[!0] = 9
	print(values[!0].data[!0])
	print(pairs[!0].left.data[!0])
	print(len(F.zip(Array[Item](), [1])))
	print(len(F.zip([1], Array[string]())))
	let indices = F.enumerate(values)
	print(indices[!1].index)
	print(indices[!0].value.text)
	print(len(F.enumerate(Array[Item]())))
	let parts = F.partition([-2, 1, 0, 3], C.positive)
	print(parts.matched[!1])
	print(parts.unmatched[!0])
	let empty = F.partition(Array[i64](), C.positive)
	print(len(empty.matched) + len(empty.unmatched))
	var managed = F.partition(values.append(Item("empty", [])), C.has_data)
	managed.matched[!0].data[!0] = 77
	print(values[!0].data[!0])
	print(managed.matched[!0].data[!0])
	print(managed.unmatched[!0].text)
	let no_values = F.partition(Array[Item](), C.trap_predicate)
	print(len(no_values.matched) + len(no_values.unmatched))
	return 0
'''
EXPECTED = b'42\n17\ntyped\n30\n15\n16\n23\nb\n2\n0\n1\n2\nsecond\n1\n9\n0\n0\n1\na\n0\n3\n-2\n0\n1\n77\nempty\n0\n'
INVALID = (
    ('let bad = C.named_identity', 'function value requires concrete signature'),
    ('let bad = C.named_recurse(1)', 'recursive inference requires -> annotation'),
    ('let bad: Fn[i64, i64] = C.named_wrong', 'type mismatch'),
    ('let bad = C.named_bad(1)', 'unknown record field'),
    ('let bad = C.named_conflict(1)', 'return type mismatch'),
    ('let bad = F.partition([1], C.named_identity)', 'generic argument type mismatch'),
    ('let bad = C.identity', 'function value requires concrete signature'),
    ('let bad = ambiguous(C.identity)', 'cannot infer generic function reference parameter types'),
    ('let bad: Fn[i64, string] = C.identity', 'type mismatch'),
    ('let bad = F.map([1], C.wrong)', 'generic function reference signature mismatch'),
    ('let bad = F.zip_with([1], [2], C.wrong)', 'generic function reference signature mismatch'),
    ('let bad = F.filter([1], C.identity)', 'generic argument type mismatch'),
    ('let bad = F.map([1], C.recurse)', 'recursive inference requires -> annotation'),
    ('let bad = F.map([1], C.impure)', 'must be pure'),
    ('let bad = blind(1, C.identity)', 'function value requires concrete signature'),
    ('let bad = chain(C.unbox, C.identity, 3)', 'unknown record field'),
)


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-functional-core-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/Functional.sirius', root/'Std/Functional.sirius')
        (root/'Callbacks.sirius').write_text(CALLBACKS)
        source = root/'Main.sirius'
        source.write_text(HEADER + BODY)
        generated, binary = root/'generated.c', executable_path(root/'native')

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
                assert 's_map_' not in text
                if audit:
                    check_loans(plain, text)
                else:
                    plain = text
                native()
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        for expression, message in INVALID:
            source.write_text(HEADER + f'def main() -> i64\n\t{expression}\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and not generated.exists(), (expression, result)
            if message:
                assert message.encode() in result.stderr + result.stdout, (expression, result)
        print('PASS generic function references, structural zip/enumerate/partition, ARC/loans and invalid signatures')


if __name__ == '__main__':
    main()
