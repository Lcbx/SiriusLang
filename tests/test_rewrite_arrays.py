#!/usr/bin/env python3
"""Check the rewrite's first Array[i64] runtime path and CoW ownership."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import build_runtime, run_args as invoke
from build_support import BuildCache, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES as REWRITE_MODULES, DRIVERS, compile_rewrite_c




def main() -> None:
    cache = BuildCache(require_cc())
    modules = REWRITE_MODULES
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=modules)
    verifier = cache.rewrite_driver('rewrite-array-ir', DRIVERS / 'array_ir_test_driver.sirius', extra_modules=modules)
    checked = invoke(verifier)
    assert (checked.returncode, normalize_newlines(checked.stdout), checked.stderr) == (0, b'PASS arrays IR\n', b''), checked
    cases = [
        ('''def main() -> i64
\tlet values = [3, 0, -6]
\tprint(len(values))
\tprint(values[!0])
\tprint(values[!-1])
\tprint(values[!-3])
\treturn 0
''', b'3\n3\n-6\n3\n'),
        ('''def main() -> i64
\tlet empty: Array[i64] = Array[i64]()
\tlet next = empty.append(5).append(7)
\tprint(len(empty))
\tprint(len(next))
\tprint(next[!-1])
\treturn 0
''', b'0\n2\n7\n'),
        ('''def changed(source: Array[i64]) -> Array[i64]
\tvar result = source
\tresult[!0] = 41
\treturn result.append(99)
def main() -> i64
\tvar a = [1, 2, 3]
\tlet snapshot = a
\ta[!0] = 9
\ta[!-1] += 5
\ta = changed(a)
\tprint(snapshot[!0])
\tprint(snapshot[!-1])
\tprint(a[!0])
\tprint(a[!-2])
\tprint(a[!-1])
\treturn 0
''', b'1\n3\n41\n8\n99\n'),
        ('''def total(values: Array[i64]) -> i64
\tvar sum = 0
\tfor item in values
\t\tsum += item
\treturn sum
def main() -> i64
\tlet values = [1, 2, 3, 4]
\tprint(total(values))
\tfor item in values
\t\tif item == 2
\t\t\tcontinue
\t\tprint(item)
\tprint(total(Array[i64]()))
\treturn 0
''', b'10\n1\n3\n4\n0\n'),
        ('''def main() -> i64
\tvar data = [0, 1, 2]
\tlet saved = data
\tfor i in 0..5
\t\tdata = data.append(i)
\tfor item in data
\t\tif item == 3
\t\t\tbreak
\t\tprint(item)
\tprint(len(data))
\tprint(len(saved))
\treturn 0
''', b'0\n1\n2\n0\n1\n2\n8\n3\n'),
        ('''def choose_index() -> i64
\tprint(99)
\treturn 1
def main() -> i64
\tvar a = [7, 8]
\ta[!choose_index()] += 4
\tprint(a[!1])
\tvar total = 0
\tfor item in a
\t\ttotal += item
\t\ta = a.append(item)
\tprint(total)
\tprint(len(a))
\treturn 0
''', b'99\n12\n19\n4\n'),
        ('''def mirror(xs: Array[i64]) -> Array[i64]
\treturn xs
def main() -> i64
\tvar xs = mirror([10, 20])
\tlet a = xs
\txs[!0] = xs[!1]
\txs[!1] = xs[!0]
\tprint(a[!0])
\tprint(xs[!0])
\tprint(xs[!1])
\treturn 0
''', b'10\n20\n20\n'),
        # Expected types flow through typed bindings, parameters, returns,
        # constructors, nested literals, and explicitly typed optional payloads.
        ('''rec Box(items: Array[string])
rec Item(value: i64)
def empty() -> Array[Item]
	return []
def size(values: Array[bool]) -> i64
	return len(values)
def main() -> i64
	let integers: Array[i64] = []
	var words: Array[string] = []
	let saved = words
	words = words.append("managed")
	let box = Box([])
	let nested: Array[Array[string]] = [[], ["inner"], []]
	let present = Array[string]?([])
	print(len(integers))
	print(len(saved))
	print(words[!0])
	print(len(box.items))
	print(len(empty()))
	print(size([]))
	print(len(nested[!0]))
	print(nested[!1][!0])
	print(len(nested[!2]))
	print(len(present!))
	return 0
''', b'0\n0\nmanaged\n0\n0\n0\n0\ninner\n0\n0\n'),
        ('''rec A(value: i64)
rec B(value: string)
let U = A | B
def take(values: Array[U], n: i64) -> i64
	return len(values) + n
def main() -> i64
	let items: Array[U] = []
	let filled = items.append(B("ok"))
	print(len(items))
	print(U.index(filled[!0]))
	print(take([], 7))
	return 0
''', b'0\n1\n7\n'),
        # Equal-length near-matches must not be interpreted as built-in type
        # names; nested annotations in record declarations still pre-intern.
        ('''rec Arrax(value: i64)
rec Dicx(value: i64)
rec Box(rows: Dict[string, Array[i64]])
def main() -> i64
	let ArrayX = Arrax(3)
	let DictX = Dicx(4)
	let rows = Dict[string, Array[i64]]().insert("x", [7])
	let box = Box(rows)
	print(ArrayX.value + DictX.value)
	print(box.rows[!"x"][!0])
	print(f"${ArrayX.value}:${DictX.value}")
	return 0
''', b'7\n7\n3:4\n'),
    ]
    # String arrays are valid now; managed ownership is also checked in
    # test_rewrite_managed_arrays.py. Keep this suite for integer regressions.
    invalid = [
        'let x = []\n\treturn 0',
        'let x: i64 = []\n\treturn 0',
        'let x: Array[i64] = [[]]\n\treturn 0',
        'let x = [[], []]\n\treturn 0',
        'print(len([]))\n\treturn 0',
        'let x = [1, true]\n\treturn 0',
        'let x: Array[i64] = 3\n\treturn 0',
        'let x = [1]\n\tprint(str(x))\n\treturn 0',
        'let x = [1]\n\tprint(x)\n\treturn 0',
        'let x = [1]\n\tprint(x[!true])\n\treturn 0',
        'let x = 3\n\tprint(x[!0])\n\treturn 0',
        'let x = [1]\n\tx[!0] = 2\n\treturn 0',
        'var x = [1]\n\tx[!0] = false\n\treturn 0',
        'var x = [1]\n\tx[!true] = 2\n\treturn 0',
        'var x = [1]\n\tx[!0] += "bad"\n\treturn 0',
        'let x = [1]\n\tprint(x.append("bad")[!0])\n\treturn 0',
        'for x in 3\n\t\tprint(x)\n\treturn 0',
        'for x in [[1]]\n\t\tprint(x)\n\treturn 0',
        'let x = [1,]\n\treturn 0',
        'let x: Array[string] = Array[i64]()\n\treturn 0',
    ]
    traps = [
        'print([1, 2][!2])',
        'print([1, 2][!-3])',
        'var a = [1, 2]\n\ta[!2] = 8',
        'var a = [1, 2]\n\ta[!-3] += 8',
        'print(Array[i64]()[!-1])',
    ]
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        audit = base / 'audit-runtime.o'
        build_runtime(cache.cc, audit, '-DSIRIUS_ARC_AUDIT')
        source = base / 'input.sirius'
        output = base / 'output.c'
        binary = base / 'output'
        for index, (text, expected) in enumerate(cases):
            source.write_text(text)
            emitted = invoke(compiler, source, output)
            assert emitted.returncode == 0, (index, 'emission', emitted)
            compile_rewrite_c(cache.cc, output, binary, audit)
            native = invoke(binary)
            assert (native.returncode, normalize_newlines(native.stdout), native.stderr) == (0, expected, b''), (index, 'native', native)
        print(f'PASS Array[i64]: {len(cases)} audited native cases', flush=True)
        for index, body in enumerate(invalid):
            source.write_text('def main() -> i64\n\t' + body + '\n')
            result = invoke(compiler, source, output)
            assert result.returncode == 1 and b'ERROR ' in result.stderr, (index, result)
            if index < 5:
                assert b'empty array literal requires an array context' in result.stderr, (index, result)
        print(f'PASS Array[i64]: {len(invalid)} invalid programs rejected', flush=True)
        for index, body in enumerate(traps):
            source.write_text('def main() -> i64\n\t' + body + '\n\treturn 0\n')
            emitted = invoke(compiler, source, output)
            assert emitted.returncode == 0, (index, 'emission', emitted)
            compile_rewrite_c(cache.cc, output, binary, audit)
            native = invoke(binary)
            assert native.returncode == 1 and b'index out of bounds' in native.stderr, (index, 'native', native)
        print(f'PASS Array[i64]: {len(traps)} runtime bounds traps', flush=True)


if __name__ == '__main__':
    main()
