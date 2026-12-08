#!/usr/bin/env python3
"""Named type patterns and independent structural monomorphization."""
import os
import re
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
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

LIBRARY = '''rec Private(value: i64)
export def identity[T](value: T) -> T
	let local: T = value
	return local
export def pair[T](first: T, second: T) -> Array[T]
	return Array[T]().append(first).append(second)
export def wrap[T](values: Array[T]) -> Array[Array[T]]
	return Array[Array[T]]().append(values)
export def lookup[K, V](values: Dict[K, V], key: K) -> Optional[V]
	return values.get(key)
export def fallback[T](value: Optional[T], other: T) -> T
	return value or other
export def row[T](values: SoA[T]) -> T
	return values[!0]
export def apply[T, R](callback: Fn[T, R], value: T) -> R
	return callback(value)
export def countdown[T](value: T, n: i64) -> T
	if n > 0
		return countdown(value, n - 1)
	return value
export def mixed[T](unused, value: T) -> T
	return value
export def private_value[T](value: T, other: Private) -> T
	return value
export def use_private[T](value: T) -> T
	return private_value(value, Private(0))
export def zero[R](callback: Fn[R]) -> R
	return callback()
export def tail_length(animal) -> f64
	return animal.tail_length
'''

HEADER = '''import Utility alias U
import Utility alias V
import Std.FunctionalCore alias F
rec Dog(barking: f64, tail_length: f64)
rec Cat(laziness: f64, tail_length: f64)
rec EquivalentDog(tail_length: f64, barking: f64)
rec NoTail(value: i64)
rec WrongTail(tail_length: i64)
rec Managed(text: string, values: Array[i64])
rec Row(mass: i64, valid: bool)
def widen(x: i64) -> f64
	return f64(x) + 0.5
def negate(x: i64) -> bool
	return x < 0
def constant() -> i64
	return 17
def forward(values, callback)
	return F.map(values, callback)
def named_forward[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]
	return F.map(values, callback)
'''
BODY = '''def main() -> i64
	print(U.tail_length(Dog(1.0, 2.0)))
	print(U.tail_length(Cat(1.0, 3.0)))
	print(V.tail_length(EquivalentDog(4.0, 1.0)))
	print(U.identity(3))
	print(V.identity(4))
	print(U.identity(true))
	print(U.pair(Dog(1.0, 5.0), EquivalentDog(6.0, 1.0))[!1].tail_length)
	var input = [Managed("old", [1])]
	let saved = input
	var nested = U.wrap(input)
	nested[!0][!0].text = "new"
	print(saved[!0].text)
	print(nested[!0][!0].text)
	print(U.lookup(Dict[string, Managed]().insert("k", saved[!0]), "k")!.text)
	print(U.fallback(string?(), "fallback"))
	print(U.row(SoA[Row]().append(Row(7, true))).mass)
	print(U.apply(widen, 8))
	print(U.countdown("recursive", 3))
	print(U.mixed(false, "mixed"))
	print(U.use_private("private"))
	print(U.zero(constant))
	print(named_forward([1, 2], widen)[!1])
	print(forward([-1], negate)[!0])
	print(len(F.map(Array[i64](), widen)))
	return 0
'''
EXPECTED = b'2\n3\n4\n3\n4\ntrue\n6\nold\nnew\nold\nfallback\n7\n8.5\nrecursive\nmixed\nprivate\n17\n2.5\ntrue\n0\n'

INVALID_CALLS = [
    ('let x = U.pair(1, true)', 'generic argument type mismatch'),
    ('let x = U.pair(Dog(1.0, 2.0), Cat(1.0, 2.0))', 'generic argument type mismatch'),
    ('let x = U.apply(widen, true)', 'generic argument type mismatch'),
    ('let x = U.apply(constant, 1)', 'generic argument type mismatch'),
    ('let x = U.wrap(1)', 'generic argument type mismatch'),
    ('let x = U.lookup(Dict[i64, string](), "k")', 'generic argument type mismatch'),
    ('let x = U.fallback(i64?(), false)', 'generic argument type mismatch'),
    ('let x = U.row([Row(1, true)])', 'generic argument type mismatch'),
    ('let x = U.tail_length(NoTail(1))', 'unknown record field'),
    ('let x = U.tail_length(WrongTail(1))', 'return type mismatch'),
    ('let x = F.map([1.0], widen)', 'generic argument type mismatch'),
    ('let x = U.identity', 'function value requires concrete scalar signature'),
    ('let x = U.identity(1, 2)', 'argument count mismatch'),
    ('let x: T = 1', 'unknown type'),
]
INVALID_DECLARATIONS = [
    ('def invalid[T, T](x: T) -> T\n\treturn x\n', 'duplicate or reserved type parameter'),
    ('def invalid[i64](x: i64) -> i64\n\treturn x\n', 'duplicate or reserved type parameter'),
    ('def invalid[T, R](x: T) -> R\n\treturn x\n', 'type parameters must be inferable'),
    ('def invalid[T](x: T)\n\treturn x\n', 'require an ordinary function with a return annotation'),
    ('def invalid[T](x: T) -> Missing\n\treturn x\n', 'unknown type'),
    ('def invalid[T](x: T, y: Dict[bool, i64]) -> T\n\treturn x\n', 'invalid generic type annotation'),
    ('extern C def invalid[T](x: T) -> T\n', 'require an ordinary function'),
]


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='named-generics-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/FunctionalCore.sirius', root/'Std/FunctionalCore.sirius')
        (root/'Utility.sirius').write_text(LIBRARY)
        source, generated, binary = root/'Main.sirius', root/'generated.c', executable_path(root/'native')
        def emit(*opts):
            generated.unlink(missing_ok=True)
            policy = next((arg for arg in opts if arg in {p[0] for p in POLICIES if p}), '')
            flags = [arg for arg in opts if arg != policy]
            return run_command([compiler, *flags, '--compile-modules' + (policy[1:] if policy else ''), root, 'Main', generated], capture_output=True, timeout=90)
        def native(extra=()):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), result
        source.write_text(HEADER + BODY)
        for policy in POLICIES:
            result = emit(*policy)
            assert result.returncode == 0, (policy, result)
            assert 's_map_' not in generated.read_text()
            native()
        assert emit('--reuse-slots').returncode == 0
        reused = generated.read_text()
        assert emit('--loan-audit', '--reuse-slots').returncode == 0
        check_loans(reused, generated.read_text())
        native()
        assert emit('--slot-audit').returncode == 0
        check_slots(generated.read_text(), reused)
        native()
        assert emit().returncode == 0
        original = generated.read_bytes()
        assert emit().returncode == 0 and generated.read_bytes() == original
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Two concrete identity types and two concrete tail layouts, despite
        # repeated calls through aliases and equivalent records. Only main
        # plus these four instances should survive template compaction.
        source.write_text(HEADER + """def main() -> i64
	print(U.identity(1))
	print(V.identity(2))
	print(U.identity(true))
	print(U.tail_length(Dog(1.0, 2.0)))
	print(V.tail_length(EquivalentDog(3.0, 1.0)))
	print(U.tail_length(Cat(1.0, 4.0)))
	return 0
""")
        assert emit().returncode == 0
        definitions = re.findall(rb'^static inline [^\n]* f\d+\([^\n]*\) \{', generated.read_bytes(), re.MULTILINE)
        # HEADER also contains three concrete callback declarations.
        assert len(definitions) == 8, definitions
        for body, diagnostic in INVALID_CALLS:
            source.write_text(HEADER + 'def main() -> i64\n\t' + body + '\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and diagnostic.encode() in result.stderr and not generated.exists(), (body, result)
        for declaration, diagnostic in INVALID_DECLARATIONS:
            source.write_text(declaration + 'def main() -> i64\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and diagnostic.encode() in result.stderr and not generated.exists(), (declaration, result)
        source.write_text('def broken[T](x: T) -> T\n\treturn false\ndef main() -> i64\n\treturn broken(1)\n')
        result = emit()
        assert result.returncode == 1 and b'return type mismatch' in result.stderr, result
    print('PASS named generics: nested patterns, callbacks, imports, structural specialization, ARC, CoW and diagnostics')


if __name__ == '__main__':
    main()
