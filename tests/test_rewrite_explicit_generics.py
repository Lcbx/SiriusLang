#!/usr/bin/env python3
"""Explicit static type arguments, including result/body-only variables."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES

LIBRARY = '''export enum Status
	Ready
	Busy
export def empty[T]() -> Array[T]
	return Array[T]()
export def absent[S, T](source: S) -> Optional[T]
	return T?()
export def inferred[T]()
	return Array[T]()
export def forward[T]()
	return inferred[T]()
export def body_only[T](x: i64) -> i64
	return len(Array[T]()) + x
export def count[T]() -> i64
	return len(T)
export def mixed[T](x) -> Array[T]
	return Array[T]()
export def identity[T](x: T) -> T
	return x
export def first[T](xs: Array[T]) -> Optional[T]
	return xs[?0]
export def apply[T, R](f: Fn[T, R], x: T) -> R
	return f(x)
export def recursive[T](n: i64) -> Array[T]
	if n > 0
		return recursive[T](n - 1)
	return Array[T]()
'''
HEADER = '''import Utility alias U
import Utility alias V
rec Managed(text: string, values: Array[i64])
enum Color
	Red
	Green
	Blue
def identity[T](x: T) -> T
	return x
def local[T]() -> Array[T]
	return U.empty[T]()
def plus(x: i64) -> i64
	return x + 1
def ordinary(x: i64) -> i64
	return x
'''
PROGRAM = '''def main() -> i64
	var a = U.empty[i64]()
	var b = V.empty[string]()
	a .= append(7)
	b .= append("hello")
	print(a[!0])
	print(b[!0])
	let missing_number = U.absent[i64, i64](1)
	let missing_text = U.absent[i64, string](1)
	print(missing_number or 9)
	print(missing_text or "missing")
	var managed = U.forward[Managed]()
	managed .= append(Managed("old", [1]))
	let saved = managed
	managed[!0].text = "new"
	print(saved[!0].text)
	print(managed[!0].text)
	var numbers = U.forward[i64]()
	numbers .= append(8)
	print(numbers[!0])
	print(U.count[Color]())
	print(U.count[V.Status]())
	print(U.body_only[string](10))
	print(U.body_only[i64](10))
	print(U.identity[i64](12))
	print(V.identity(13))
	print(identity[string]("local"))
	print(U.first[string]([]) or "empty")
	print(U.apply[i64, i64](plus, 14))
	print(U.apply[i64, i64](identity, 15))
	print(len(U.mixed[string](1)))
	print(len(local[Array[Managed]]()))
	print(len(U.recursive[Managed](2)))
	return 0
'''
EXPECTED = b'7\nhello\n9\nmissing\nold\nnew\n8\n3\n2\n10\n10\n12\n13\nlocal\nempty\n15\n15\n0\n0\n0\n'
INVALID = [
    ('U.empty()', 'supply explicit type arguments'),
    ('U.mixed(1)', 'supply explicit type arguments'),
    ('U.absent(1)', 'supply explicit type arguments'),
    ('U.empty[i64, string]()', 'explicit type argument count mismatch'),
    ('U.absent[i64](1)', 'explicit type argument count mismatch'),
    ('U.empty[Missing]()', 'unknown explicit type argument'),
    ('U.empty[U.Missing]()', 'unknown explicit type argument'),
    ('U.absent[string, i64](1)', 'generic argument type mismatch'),
    ('U.identity[string](1)', 'generic argument type mismatch'),
    ('U.identity[i64]()', 'argument count mismatch'),
    ('U.first[string]([1])', 'array element type mismatch'),
    ('ordinary[i64](1)', 'explicit type argument count mismatch'),
    ('Managed[string]("x", [1])', 'explicit type arguments require a named generic function'),
    ('U.count[i64]()', 'unknown name: T'),
    ('U.empty[]()', 'expected type name'),
]


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='explicit-generics-') as td:
        root = Path(td)
        (root/'Utility.sirius').write_text(LIBRARY)
        source, generated, binary = root/'Main.sirius', root/'generated.c', executable_path(root/'native')
        def emit(*opts):
            generated.unlink(missing_ok=True)
            policy = next((arg for arg in opts if arg in {p[0] for p in POLICIES if p}), '')
            flags = [arg for arg in opts if arg != policy]
            return run_command([compiler, *flags, '--compile-modules' + (policy[1:] if policy else ''), root, 'Main', generated], capture_output=True, timeout=90)
        source.write_text(HEADER + PROGRAM)
        for policy in POLICIES:
            result = emit(*policy)
            assert result.returncode == 0, (policy, result)
            flags = ARC_FLAGS
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(Path(__file__).resolve().parents[1]/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), result
        assert emit().returncode == 0
        original = generated.read_bytes()
        assert emit().returncode == 0 and generated.read_bytes() == original
        # Explicit and inferred calls share the same fully-inferable instance.
        source.write_text('import Utility alias U\ndef main() -> i64\n\tprint(U.identity[i64](1))\n\tprint(U.identity(2))\n\treturn 0\n')
        assert emit().returncode == 0
        definitions = re.findall(rb'^static inline [^\n]* f\d+\([^\n]*\) \{', generated.read_bytes(), re.MULTILINE)
        assert len(definitions) == 2, definitions
        # Non-inferable bindings distinguish otherwise identical argument and result signatures.
        source.write_text('import Utility alias U\ndef main() -> i64\n\tprint(U.body_only[string](1))\n\tprint(U.body_only[i64](1))\n\tprint(U.body_only[string](2))\n\treturn 0\n')
        assert emit().returncode == 0
        definitions = re.findall(rb'^static inline [^\n]* f\d+\([^\n]*\) \{', generated.read_bytes(), re.MULTILINE)
        assert len(definitions) == 3, definitions
        for expression, diagnostic in INVALID:
            source.write_text(HEADER + 'def main() -> i64\n\tlet invalid = ' + expression + '\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and diagnostic.encode() in result.stderr and not generated.exists(), (expression, result)
        source.write_text(HEADER + 'def main() -> i64\n\tlet f: Fn[Array[i64]] = U.empty\n\treturn 0\n')
        result = emit()
        assert result.returncode == 1 and b'generic function reference signature mismatch' in result.stderr, result
        source.write_text(HEADER + 'def main() -> i64\n\tlet f: Fn[i64, i64] = ordinary\n\treturn f[i64](1)\n')
        result = emit()
        assert result.returncode == 1 and b'explicit type arguments require a named generic function' in result.stderr, result
    print('PASS explicit generic calls: non-inferable parameters, cache identity, imports, recursion, callbacks, diagnostics and native ARC/CoW')


if __name__ == '__main__':
    main()
