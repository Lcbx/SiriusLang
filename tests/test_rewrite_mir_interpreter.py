#!/usr/bin/env python3
"""Differential MIR interpretation (scalars, strings and recursive aggregates) against native C."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import RUNTIME_C, RUNTIME, compile_rewrite_c
from test_support import run_command

CASES = {
    'calls_and_branches': '''def choose(x: i64, y: i64) -> i64
\tif x >= y
\t\treturn x
\treturn y
def fib(n: i64) -> i64
\tif n < 2
\t\treturn n
\treturn fib(n - 1) + fib(n - 2)
def main() -> i64
\tprint(choose(-3, 5))
\tprint(fib(10))
\treturn 0
''',
    'loops': '''def sum_even(n: i64) -> i64
\tvar result = 0
\tfor x in 0..n
\t\tif x % 2 == 0
\t\t\tresult += x
\treturn result
def main() -> i64
\tprint(sum_even(200))
\treturn 0
''',
    'short_circuit': '''def main() -> i64
\tprint(false and (1 / 0 > 0))
\tprint(true or (1 / 0 > 0))
\tprint(not false)
\tprint(5 <= 6)
\treturn 0
''',
    'wrap_and_shifts': '''def main() -> i64
\tlet min = -9223372036854775807 - 1
\tprint(min - 1)
\tprint(-1 >> 1)
\tprint(1 << 63)
\tprint((7 & 5) | 2)
\tprint(-7 % 3)
\treturn 0
''',
    'floating': '''def scale(a: f64, b: f64) -> f64
\treturn a / b
def main() -> i64
\tprint(0.1 + 0.2)
\tprint(-0.0)
\tprint(1.0 / 0.0)
\tprint(-1.0 / 0.0)
\tprint(0.0 / 0.0)
\tprint(2.4703282292062327e-324)
\tprint(2.4703282292062328e-324)
\tprint(1.7976931348623157e308)
\tprint(scale(12.5, 2.0))
\tprint(i64(-3.9))
\tprint(f64(9007199254740993))
\treturn 0
''',
    'float_relations': '''def main() -> i64
\tlet nan = 0.0 / 0.0
\tprint(nan == nan)
\tprint(nan != nan)
\tprint(nan < 0.0)
\tprint(nan <= 0.0)
\tprint(nan > 0.0)
\tprint(nan >= 0.0)
\tprint(-0.0 == 0.0)
\treturn 0
''',
    'stderr_output': '''def main() -> i64
\teprint(42)
\teprint(true)
\teprint(-0.0)
\tprint(17)
\treturn 0
''',
    'return_code': '''def main() -> i64
\treturn 17
''',
    'no_output': '''def main() -> i64
\tvar n = 0
\tfor i in 0..5
\t\tn += i
\treturn n
''',
}

# Inline records use canonical field order, independent of the C layout.
CASES['nested_records'] = '''rec Inner(x: i64, valid: bool)
rec Outer(n: i64, inner: Inner, z: f64)
def bump(p: Outer) -> Outer
	var q = p
	q.inner.x += 3
	q.n = 8
	return q
def main() -> i64
	let a = Outer(4, Inner(6, true), 1.5)
	let b = bump(a)
	print(a.inner.x)
	print(b.inner.x)
	print(b.n)
	print(b.inner.valid)
	print(a == b)
	print(a == a)
	return 0
'''
CASES['managed_record_snapshot'] = '''rec Inner(name: string, n: i64)
rec Outer(inner: Inner, label: string)
def make(x: string) -> Outer
	return Outer(Inner(x, 12), "tag")
def update(p: Outer) -> Outer
	var q = p
	q.inner.name += "!"
	q.inner.n += 5
	return q
def main() -> i64
	let a = make("abc")
	let b = update(a)
	print(a.inner.name)
	print(b.inner.name)
	print(b.inner.n)
	print(a.inner == b.inner)
	print(a.inner.name == "abc")
	print("one" + "two" + "three")
	print(len(b.inner.name))
	print(b.inner.name.starts_with("abc"))
	print(b.inner.name.ends_with("!"))
	print(b.inner.name.slice(1, 3))
	return 0
'''
CASES['empty_record'] = '''rec Empty()
rec Container(a: Empty, value: f64, b: Empty)
def id(x: Container) -> Container
	return x
def main() -> i64
	let x = Container(Empty(), 2.5, Empty())
	let y = id(x)
	print(x == y)
	print(x.a == y.b)
	print(y.value)
	return 0
'''
CASES['record_field_order'] = '''rec R(z: i64, a: string, y: f64)
def main() -> i64
	let first = R(7, "foo", -0.0)
	var copy = first
	copy.z = 9
	copy.a = "bar"
	print(first.z)
	print(first.a)
	print(copy.z)
	print(copy.a)
	print(first.y == copy.y)
	return 0
'''
CASES['strings_and_format'] = '''def format(x: i64, yes: bool, value: f64) -> string
	return f"n=${x}; flag=${yes}; value=${value}"
def main() -> i64
	let s = "ab\\0cd"
	print(len(s))
	print(s.slice(2, 4) == "\\0c")
	print("ab" < "ac")
	print(format(12, false, 1.5))
	return 0
'''

# Ordinary array representation is deliberately independent of native ARC/CoW.
# Cover scalar and record cells, checked negative indexing, snapshots, empty
# arrays (including zero-width records), calls, loops, and capacity creation.
CASES['array_snapshot_i64'] = '''def mutate(values: Array[i64]) -> Array[i64]
	var result = values
	result[!0] = 50
	result[!-1] += 7
	return result.append(99)
def main() -> i64
	var xs = [1, 2, 3]
	let snapshot = xs
	xs = mutate(xs)
	print(snapshot[!0])
	print(snapshot[!-1])
	print(xs[!0])
	print(xs[!-2])
	print(xs[!-1])
	print(len(xs))
	return 0
'''
CASES['array_managed_strings'] = '''def rename(xs: Array[string]) -> Array[string]
	var ys = xs
	ys[!0] += "!"
	return ys.append("new")
def main() -> i64
	let a = ["old", "middle"]
	let b = rename(a)
	print(a[!0])
	print(b[!0])
	print(b[!-1])
	print(len(a))
	print(len(b))
	return 0
'''
CASES['array_bool_f64'] = '''def main() -> i64
	var flags: Array[bool] = [true, false]
	let original = flags
	flags[!1] = true
	print(original[!1])
	print(flags[!-1])
	var numbers = [0.1, -0.0, 1.5]
	let old = numbers
	numbers[!0] = 2.25
	numbers = numbers.append(-3.5)
	print(old[!0])
	print(numbers[!0])
	print(numbers[!-1])
	return 0
'''
CASES['array_records'] = '''rec Inner(text: string, value: f64)
rec Item(id: i64, inner: Inner)
def update(values: Array[Item]) -> Array[Item]
	var copy = values
	copy[!0] = Item(9, Inner("changed", 0.25))
	return copy.append(Item(10, Inner("added", 3.5)))
def main() -> i64
	let first = [Item(1, Inner("original", 1.5)), Item(2, Inner("second", 2.5))]
	let next = update(first)
	print(first[!0].inner.text)
	print(next[!0].inner.text)
	print(next[!-1].id)
	print(next[!-1].inner.value)
	print(first[!1].inner.value)
	return 0
'''
CASES['array_empty_records'] = '''rec Empty()
def main() -> i64
	var xs: Array[Empty] = []
	let original = xs
	xs = xs.append(Empty()).append(Empty())
	xs[!-1] = Empty()
	print(len(xs))
	print(len(original))
	print(xs[!0] == Empty())
	return 0
'''
CASES['array_loop_and_capacity'] = '''def capacity() -> i64
	print(17)
	return 4
def sum(values: Array[i64]) -> i64
	var result = 0
	for item in values
		result += item
	return result
def main() -> i64
	var items = Array[i64].with_capacity(capacity())
	let empty = items
	for i in 0..5
		items = items.append(i * 3)
	print(len(empty))
	print(len(items))
	print(sum(items))
	return 0
'''

# Variable-width nested array elements and array-valued record fields use
# ordinary verified MIR operations and canonical type descriptors. Their value
# snapshots must match the independent native backend despite different ARC.
CASES['nested_arrays'] = '''def extend(rows: Array[Array[i64]]) -> Array[Array[i64]]
	var copy = rows
	copy[!0] = copy[!0].append(99)
	copy = copy.append([5, 6, 7])
	return copy
def main() -> i64
	let a: Array[Array[i64]] = [[1], [2,3]]
	let b = extend(a)
	print(len(a[!0]))
	print(len(b[!0]))
	print(a[!0][!-1])
	print(b[!0][!-1])
	print(len(a))
	print(len(b))
	print(b[!-1][!-1])
	return 0
'''
CASES['record_array_fields'] = '''rec Row(items: Array[i64], more: Array[Array[i64]])
def copy_and_change(value: Row) -> Row
	var changed = value
	changed.items = changed.items.append(9)
	changed.more = changed.more.append([12, 13])
	return changed
def main() -> i64
	let first = Row([1, 2, 3], [[4], [5, 6]])
	let second = copy_and_change(first)
	print(len(first.items))
	print(len(second.items))
	print(first.items[!-1])
	print(second.items[!-1])
	print(len(first.more))
	print(len(second.more))
	print(len(second.more[!-1]))
	print(second.more[!-1][!-1])
	print(first == first)
	print(first == second)
	return 0
'''
CASES['nested_record_paths'] = '''rec Payload(names: Array[string], matrix: Array[Array[i64]])
rec Outer(id: i64, data: Payload)
def edit(original: Outer) -> Outer
	var copy = original
	copy.data.names = copy.data.names.append("added")
	copy.data.matrix[!0] = [8, 9]
	return copy
def main() -> i64
	let first = Outer(4, Payload(["before"], [[1], [2, 3]]))
	let second = edit(first)
	print(first.data.names[!0])
	print(second.data.names[!-1])
	print(first.data.matrix[!0][!0])
	print(second.data.matrix[!0][!-1])
	print(first.data == second.data)
	print(first.id == second.id)
	return 0
'''
CASES['arrays_of_array_records'] = '''rec Row(numbers: Array[i64], word: string)
def change(rows: Array[Row]) -> Array[Row]
	var other = rows
	other[!0] = Row([4, 5, 6], "new")
	return other.append(Row([], "empty"))
def main() -> i64
	let first = [Row([1], "old"), Row([2, 3], "kept")]
	let second = change(first)
	print(len(first[!0].numbers))
	print(len(second[!0].numbers))
	print(second[!0].numbers[!-1])
	print(first[!0].word)
	print(second[!0].word)
	print(len(second[!-1].numbers))
	return 0
'''

CASES['deep_nested_writeback'] = '''rec Leaf(name: string)
rec Forest(trees: Array[Array[Leaf]])
def main() -> i64
	var f = Forest([[Leaf("a")], [Leaf("b")]])
	let snapshot = f
	f.trees[!0][!0].name = "new"
	print(snapshot.trees[!0][!0].name)
	print(f.trees[!0][!0].name)
	var rows = [["a"]]
	let original = rows
	rows[!0][!0] = "z"
	print(original[!0][!0])
	print(rows[!0][!0])
	return 0
'''

# Tagged values share the existing verified MIR, canonical variant metadata,
# and recursive preorder value storage. Exercise enum order, optional presence,
# union labels, grouped payload projections and managed-value snapshots.
CASES['enum_tags_and_groups'] = '''enum Color
	Red
	Green
	Blue
def classify(color: Color) -> i64
	match color
		(Red | Green)()
			return 10
		Blue
			return 20
def main() -> i64
	let a = Color.Green()
	print(Color.index(a))
	print(classify(Color.Red()))
	print(classify(a))
	print(classify(Color.Blue()))
	print(a == Color.Green())
	print(a != Color.Red())
	let values = [Color.Red(), Color.Green()]
	print(Color.index(values[!-1]))
	return 0
'''
CASES['optional_defaults_and_format'] = '''def fallback() -> i64
	print(72)
	return 99
def main() -> i64
	let a = i64?(0)
	let b = i64?()
	print(a or fallback())
	print(b or fallback())
	print(a!)
	print(f"${a}; ${b}")
	print(bool?(false) or true)
	print(bool?() or true)
	print(a == i64?(0))
	print(a == b)
	return 0
'''
CASES['nested_optional_snapshots'] = '''def main() -> i64
	let empty = Optional[i64]?()
	let some_none = Optional[i64]?(i64?())
	let some_some = Optional[i64]?(i64?(5))
	print((empty or i64?(99)) or 12)
	print((some_none or i64?(99)) or 12)
	print((some_some or i64?(99)) or 12)
	let saved = some_none
	print(saved == some_none)
	print(saved != some_some)
	return 0
'''
CASES['optional_managed_arrays'] = '''rec Entry(title: string, values: Array[string])
def change(x: Optional[Entry]) -> Optional[Entry]
	let original = x or Entry("empty", [])
	var modified = original
	modified.values = modified.values.append("new")
	return Entry?(modified)
def main() -> i64
	let original = Entry?(Entry("hello", ["first"]))
	let updated = change(original)
	print(original!.values[!0])
	print(len(original!.values))
	print(updated!.values[!-1])
	print(len(updated!.values))
	print(Entry?() == Entry?())
	print(original != updated)
	return 0
'''
CASES['optional_array_index'] = '''def main() -> i64
	let xs = [["left"], ["right", "last"]]
	let first = xs[?0] or ["missing"]
	print(first[!0])
	print((xs[?-1] or ["missing"])[!-1])
	print((xs[?7] or ["fallback"])[!0])
	print(len(xs[?7] or Array[string]()))
	return 0
'''
CASES['union_grouped_fields'] = '''rec First(values: Array[string], label: string)
rec Second(label: Array[string], values: string)
rec Other(note: string)
let U = First | Second | Other
def show(item: U) -> i64
	match item
		(First | Second)(words, name)
			var copy = words
			copy[!0] = "changed"
			print(words[!0])
			print(copy[!0])
			print(name)
			return len(words)
		Other(note)
			print(note)
			return 0
def main() -> i64
	let x = U.First(First(["old"], "first"))
	let y = U.Second(Second(["other"], "second"))
	print(show(x))
	print(show(y))
	print(show(U.Other(Other("last"))))
	print(U.index(y))
	return 0
'''
CASES['union_comparison_and_snapshots'] = '''rec A(value: string, xs: Array[Array[i64]])
rec B(value: string, xs: Array[Array[i64]])
let U = A | B
rec Box(items: Array[U], current: Optional[U])
def main() -> i64
	let original: U = U.A(A("old", [[1, 2]]))
	let other: U = U.B(B("old", [[1, 2]]))
	print(original == original)
	print(original != other)
	let boxed = Box([original, other], U?(original))
	var modified = boxed
	modified.items[!0] = U.B(B("new", [[8]]))
	print(U.index(boxed.items[!0]))
	print(U.index(modified.items[!0]))
	print(boxed.current == modified.current)
	print(boxed == modified)
	print(boxed.items[!0] == boxed.current!)
	return 0
'''
CASES['union_contextual_arrays'] = '''rec A(value: i64)
rec B(value: i64)
let U = A | B
def choose(flag: bool) -> U
	if flag
		return A(3)
	return B(4)
def main() -> i64
	let xs: Array[Array[U]] = [[A(1)], [B(2), A(3)]]
	let saved = xs
	var changed = xs
	changed[!0] = [U.B(B(5))]
	print(U.index(saved[!0][!0]))
	print(U.index(changed[!0][!0]))
	print(U.index(xs[!1][!0]))
	print(U.index(choose(true)))
	print(U.index(choose(false)))
	return 0
'''

CASES['stored_aggregate_rewrap'] = '''rec A(n: i64, word: string)
rec B(n: bool)
let U = A | B
def main() -> i64
	let original = A(2, "hello")
	let wrapped: U = original
	let optional: Optional[U] = A?(original)
	let values: Array[A] = [original, A(3, "second")]
	let converted: Array[U] = values
	print(U.index(wrapped))
	print(U.index(optional!))
	print(U.index(converted[!0]))
	print(U.index(converted[!1]))
	print(U.index(B(true)))
	print(original.word)
	return 0
'''

CASES['dictionary_snapshots'] = '''rec Box(items: Dict[string, Array[i64]])
def main() -> i64
	var box = Box(Dict[string, Array[i64]]().insert("first", [1, 2]))
	let saved = box
	box.items .= insert("first", [8, 9, 10])
	box.items .= insert("second", [3])
	print(saved.items[!"first"][!0])
	print(box.items[!"first"][!-1])
	print(len(saved.items))
	print(len(box.items))
	print((box.items[?"missing"] or [42])[!0])
	print((box.items[?"second"] or [42])[!0])
	print(saved == box)
	return 0
'''
CASES['dictionary_equality_iteration'] = '''def main() -> i64
	let a = Dict[i64, Array[string]]().insert(1, ["one"]).insert(-2, ["two", "x"])
	let b = Dict[i64, Array[string]]().insert(-2, ["two", "x"]).insert(1, ["one"])
	let c = b.insert(1, ["changed"])
	print(a == b)
	print(a != c)
	var total = 0
	var snapshot = a
	for key in snapshot
		total += key + len(snapshot[!key])
		snapshot = snapshot.insert(9, ["new"])
	print(total)
	print(len(snapshot))
	return 0
'''
CASES['dictionary_rewrap_nested'] = '''rec A(n: i64)
rec B(n: bool)
let U = A | B
def main() -> i64
	let original = Dict[string, Array[A]]().insert("a", [A(7), A(8)])
	let converted: Dict[string, Array[U]] = original
	let nested = Dict[i64, Dict[string, Array[U]]]().insert(4, converted)
	print(U.index(nested[!4][!"a"][!1]))
	print(original[!"a"][!0].n)
	print(nested == nested)
	return 0
'''
CASES['dictionary_edge_cases'] = '''def identity(d: Dict[string, f64]) -> Dict[string, f64]
	return d
def main() -> i64
	let empty = Dict[string, f64]()
	var count = 0
	for key in empty
		count += 1
	print(count)
	let a = identity(empty.insert("a", 1.0))
	let b = empty.insert("b", 1.0)
	print(a == b)
	let nan = 0.0 / 0.0
	let with_nan = empty.insert("nan", nan)
	print(with_nan == with_nan)
	print(with_nan != with_nan)
	return 0
'''

# Numeric literals are already rounded during lowering. Check that the MIR
# evaluator reconstructs the same binary64 values as the C backend at exponent
# boundaries and halfway-rounding cases (printing exposes the final value).
FLOAT_LITERALS = (
    '0.0', '-0.0', '0.1', '-0.1', '1.00000000000000011102230246251565404236316680908203125',
    '1.00000000000000011102230246251565404236316680908203126',
    '1.00000000000000033306690738754696212708950042724609375',
    '1e-10', '-1e-100', '1e-200', '1e-300', '-1e-310',
    '4.9406564584124654e-324', '-4.9406564584124654e-324',
    '2.4703282292062327e-324', '2.4703282292062328e-324',
    '2.2250738585072011e-308', '2.2250738585072014e-308',
    '1.7976931348623157e308', '-1.7976931348623157e308',
    '1.7976931348623159e308', '1e-999999', '1e999999',
)
CASES['float_boundaries'] = ('def main() -> i64\n'
                             + ''.join('\tprint(' + literal + ')\n' for literal in FLOAT_LITERALS)
                             + '\treturn 0\n')

# Diagnostics intentionally differ (native panics vs interpreter errors).
TRAPS = {
    'dictionary_missing': ('def main() -> i64\n\treturn Dict[string, i64]()[!"missing"]\n', 'missing dictionary key'),
    'division_zero': ('def main() -> i64\n\treturn 1 / 0\n', 'division by zero'),
    'int_overflow': ('def main() -> i64\n\treturn (-9223372036854775807 - 1) / -1\n', 'integer overflow'),
    'shift_range': ('def main() -> i64\n\treturn 1 << 64\n', 'shift count out of range'),
    'float_cast': ('def main() -> i64\n\treturn i64(0.0 / 0.0)\n', 'f64 to i64 out of range'),
    'array_read_oob': ('def main() -> i64\n\treturn [1, 2][!2]\n', 'index out of bounds'),
    'array_read_negative_oob': ('def main() -> i64\n\treturn [1, 2][!-3]\n', 'index out of bounds'),
    'array_write_oob': ('def main() -> i64\n\tvar xs = [1]\n\txs[!1] = 7\n\treturn 0\n', 'index out of bounds'),
    'array_oversized_capacity': ('def main() -> i64\n\tlet xs = Array[i64].with_capacity(9223372036854775807)\n\treturn len(xs)\n', 'array too large'),
    'array_min_index': ('def main() -> i64\n\treturn [1, 2][!-9223372036854775807 - 1]\n', 'index out of bounds'),
    'nested_array_read_oob': ('def main() -> i64\n\tlet xs = [[1], [2, 3]]\n\treturn xs[!0][!1]\n', 'index out of bounds'),
    'record_field_array_write_oob': ('rec R(xs: Array[i64])\ndef main() -> i64\n\tvar x = R([1])\n\tx.xs[!1] = 9\n\treturn 0\n', 'index out of bounds'),
    'array_negative_capacity': ('def main() -> i64\n\tlet xs = Array[i64].with_capacity(-1)\n\treturn len(xs)\n', 'negative array capacity'),
    'string_slice': ('def main() -> i64\n\tlet s = "abc"\n\tprint(s.slice(2, 1))\n\treturn 0\n', 'string slice out of bounds'),
    'missing_optional': ('def main() -> i64\n\treturn i64?()!\n', 'missing optional value'),
}

UNSUPPORTED = {
    'function_handle': ('def id(x: i64) -> i64\n\treturn x\ndef main() -> i64\n\tlet f = id\n\treturn f(1)\n', 'slot type is not interpreted'),
    'native_block': ('''inline C """
int native_value(void) { return 7; }
"""
extern C def native_value() -> i64
def main() -> i64
\treturn native_value()
''', 'native C blocks'),
}


def run(args, timeout=100):
    return run_command([str(arg) for arg in args], capture_output=True, timeout=timeout)


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime()
    with tempfile.TemporaryDirectory(prefix='sirius-mir-interpreter-') as tmp:
        root = Path(tmp)
        executable = executable_path(root / 'native')
        c_path = root / 'native.c'
        source = root / 'source.sirius'
        for name, program in CASES.items():
            source.write_text(program, encoding='utf-8')
            interpreted = run([compiler, '--interpret', source])
            compiled = run([compiler, source, c_path])
            assert compiled.returncode == 0, (name, compiled.stderr)
            compile_rewrite_c(cache.cc, c_path, executable, runtime)
            native = run([executable])
            actual = (interpreted.returncode, normalize_newlines(interpreted.stdout), normalize_newlines(interpreted.stderr))
            expected = (native.returncode, normalize_newlines(native.stdout), normalize_newlines(native.stderr))
            assert actual == expected, (name, actual, expected)
        for name, (program, diagnostic) in TRAPS.items():
            source.write_text(program, encoding='utf-8')
            interpreted = run([compiler, '--interpret', source])
            compiled = run([compiler, source, c_path])
            assert compiled.returncode == 0, (name, compiled.stderr)
            compile_rewrite_c(cache.cc, c_path, executable, runtime)
            native = run([executable])
            assert native.returncode != 0 and diagnostic.encode() in native.stderr, (name, native)
            assert interpreted.returncode != 0 and diagnostic.encode() in interpreted.stderr, (name, interpreted)
        for name, (program, diagnostic) in UNSUPPORTED.items():
            source.write_text(program, encoding='utf-8')
            interpreted = run([compiler, '--interpret', source])
            assert interpreted.returncode == 1 and diagnostic.encode() in interpreted.stderr, (name, interpreted)
            assert not interpreted.stdout, (name, interpreted.stdout)
        # Limits only constrain interpretation; both are explicit diagnostics.
        for name, program, diagnostic in (
            ('recursive_depth', 'def recurse(n: i64) -> i64\n\treturn recurse(n + 1)\ndef main() -> i64\n\treturn recurse(0)\n', 'call depth exceeded'),
            ('loop_steps', 'def main() -> i64\n\tvar x = 0\n\twhile x >= 0\n\t\tx += 1\n\treturn x\n', 'step limit exceeded'),
        ):
            source.write_text(program, encoding='utf-8')
            interpreted = run([compiler, '--interpret', source], timeout=100)
            assert interpreted.returncode == 1 and diagnostic.encode() in interpreted.stderr, (name, interpreted)
        # Invalid programs are checked before any interpreter output.
        source.write_text('def main() -> i64\n\tprint(1)\n\treturn unknown\n', encoding='utf-8')
        invalid = run([compiler, '--interpret', source])
        assert invalid.returncode != 0 and not invalid.stdout and b'ERROR' in invalid.stderr, invalid
    print(f'PASS MIR interpreter: {len(CASES)} native differentials, '
          f'{len(TRAPS)} checked traps, {len(UNSUPPORTED)} capability rejections, invalid source')


if __name__ == '__main__':
    main()
