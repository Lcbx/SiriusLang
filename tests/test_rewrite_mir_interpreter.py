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
	let utf8 = "Aé€😀"
	print(utf8.slice(1, 3))
	print(utf8.slice(3, 6))
	print(utf8.slice(6, len(utf8)))
	print(len(utf8.slice(3, 3)))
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
CASES['optional_scalar_format'] = '''def main() -> i64
	let absent_bool = bool?()
	let absent_float = f64?()
	let no = bool?(false)
	let yes = bool?(true)
	let negative_zero = f64?(-0.0)
	let fraction = f64?(0.1)
	let infinity = f64?(1.0 / 0.0)
	let nan = f64?(0.0 / 0.0)
	print(str(absent_bool))
	print(str(absent_float))
	print(str(no))
	print(str(yes))
	print(str(negative_zero))
	print(str(fraction))
	print(str(infinity))
	print(str(nan))
	print(str(i64?(-9223372036854775807 - 1)))
	print(str(i64?(9223372036854775807)))
	print(f"${absent_bool}:${no}:${yes}:${absent_float}:${negative_zero}:${fraction}")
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

CASES['string_search_and_join'] = '''def main() -> i64
	let text = "café café"
	print(text.byte_at(3) or -1)
	print(text.byte_at(-1) or -1)
	print(text.byte_at(99) or -1)
	print(text.find("café") or -1)
	print(text.find("fé") or -1)
	print(text.find("") or -1)
	print(text.find("missing") or -1)
	let empty = Array[string]()
	print("|".join(empty))
	var parts = ["a", "", "café"]
	let snapshot = parts
	parts[!0] = "changed"
	print("|".join(snapshot))
	print("".join(parts))
	return 0
'''

CASES['function_values'] = '''rec Box(callback: Fn[string, string])
def decorate(x: string) -> string
	return "[" + x + "]"
def identity(x: string) -> string
	return x
def apply(f: Fn[string, string], x: string) -> string
	return f(x)
def choose(flag: bool) -> Fn[string, string]
	if flag
		return decorate
	return identity
def recurse(f: Fn[string, string], n: i64) -> string
	if n == 0
		return f("end")
	return recurse(f, n - 1)
def zero() -> i64
	return 42
def main() -> i64
	let f = choose(true)
	print(apply(f, "value"))
	print(recurse(f, 3))
	var box = Box(f)
	let saved = box
	box.callback = identity
	let old = saved.callback
	let current = box.callback
	print(old("old"))
	print(current("new"))
	let callbacks = [f, identity]
	let lookup = Dict[string, Fn[string, string]]().insert("first", callbacks[!0])
	let found = lookup[!"first"]
	print(found("dict"))
	let fallback = callbacks[?1] or f
	print(fallback("optional"))
	let z: Fn[i64] = zero
	print(z())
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

CASES['array_arithmetic_broadcasts'] = '''def main() -> i64
	let a = [1, -2, 3]
	let original = a
	let b = -((a + [4]) * 2 - 3)
	print(b[!0])
	print(b[!1])
	print(b[!2])
	print((10 / a)[!1])
	print((10 % a)[!2])
	print(([-9223372036854775807 - 1] - 1)[!0])
	print(len(Array[i64]() / 0))
	print(len([1] + Array[i64]()))
	let floats = ([1.5, -2.0] + [0.5]) / 2.0
	print(floats[!0])
	print((-floats)[!1])
	print(original[!1])
	return 0
'''
CASES['array_map_broadcasts'] = '''def choose(flag: bool, a: i64, b: i64) -> i64
	if flag
		return a
	return b
def divide(a: i64, b: i64) -> i64
	return a / b
def nested(x: i64) -> i64
	return map_intrinsic(divide, [x + 1], 2)[!0]
def main() -> i64
	let original = [2, 4, 6]
	let mapped = map_intrinsic(choose, [true, false, true], original, [9])
	print(mapped[!0])
	print(mapped[!1])
	print(mapped[!2])
	print(map_intrinsic(nested, original)[!2])
	print(len(map_intrinsic(divide, Array[i64](), 0)))
	print(original[!1])
	return 0
'''
CASES['fused_multiply_add'] = '''def main() -> i64
	print(fma(1.7976931348623157e308, 2.0, -1.7976931348623157e308))
	print(fma(-0.0, 2.0, -0.0))
	let values = fma([1.5, 2.0, -3.0], [2.0], 1.0)
	print(values[!0])
	print(values[!1])
	print(values[!2])
	print(len(fma(Array[f64](), [1.0], 3.0)))
	return 0
'''
CASES['column_aggregate_snapshots'] = '''rec Row(count: i64, name: string, values: Array[i64])
rec Box(rows: SoA[Row])
def main() -> i64
	var rows = SoA[Row]().append(Row(1, "one", [10])).append(Row(2, "two", [20]))
	let saved = rows
	let column = rows.name
	var edited_column = column
	edited_column[!0] = "edited"
	edited_column .= append("extra")
	print(column[!0])
	print(edited_column[!0])
	print(edited_column[!2])
	let first = rows[!0]
	rows[!0] = Row(3, "three", [30, 31])
	rows.count = [7, 8]
	print(saved[!0].name)
	print(first.values[!0])
	print(column[!0])
	print(rows[!0].name)
	print(rows.count[!1])
	print((rows[?9] or first).name)
	print(Box(rows) == Box(rows))
	print(Box(rows) == Box(saved))
	var box = Box(rows)
	let old = box
	box.rows.name = ["new", "names"]
	print(box.rows[!1].name)
	print(old.rows[!1].name)
	return 0
'''

# Diagnostics intentionally differ (native panics vs interpreter errors).
TRAPS = {
	'array_shape': ('def main() -> i64\n\tlet x = [1, 2] + [1, 2, 3]\n\treturn len(x)\n', 'array shape mismatch'),
	'array_divide_zero': ('def main() -> i64\n\tlet x = [4, 5] / [2, 0]\n\treturn len(x)\n', 'division by zero'),
	'array_divide_overflow': ('def main() -> i64\n\tlet x = [-9223372036854775807 - 1] / -1\n\treturn len(x)\n', 'integer overflow'),
	'map_shape': ('def f(a: i64, b: i64) -> i64\n\treturn a / b\ndef main() -> i64\n\tlet x = map_intrinsic(f, [1, 2], [0, 0, 0])\n\treturn len(x)\n', 'array shape mismatch'),
	'map_trap': ('def f(a: i64) -> i64\n\treturn 1 / a\ndef main() -> i64\n\tlet x = map_intrinsic(f, [1, 0])\n\treturn len(x)\n', 'division by zero'),
	'fma_shape': ('def main() -> i64\n\tlet x = fma([1.0, 2.0], [1.0, 2.0, 3.0], 1.0)\n\treturn len(x)\n', 'array shape mismatch'),
	'column_mismatch': ('rec Row(x: i64, y: string)\ndef main() -> i64\n\tvar rows = SoA[Row]().append(Row(1, "a"))\n\tprint(rows.x[!0])\n\trows.y = ["a", "b"]\n\tprint(99)\n\treturn 0\n', 'SoA column length mismatch'),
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
    'string_slice': ('def main() -> i64\n\tlet s = "é"\n\tprint(s.slice(1, 3))\n\treturn 0\n', 'string slice out of bounds'),
    'string_slice_split_start': ('def main() -> i64\n\tprint("😀".slice(2, 4))\n\treturn 0\n', 'string slice offset splits a UTF-8 code point'),
    'string_slice_split_end': ('def main() -> i64\n\tprint("€".slice(0, 2))\n\treturn 0\n', 'string slice offset splits a UTF-8 code point'),
    'string_slice_split_empty': ('def main() -> i64\n\tprint("é".slice(1, 1))\n\treturn 0\n', 'string slice offset splits a UTF-8 code point'),
    'missing_optional': ('def main() -> i64\n\treturn i64?()!\n', 'missing optional value'),
}

CASES['unused_native'] = '''inline C """
int64_t native_value(int64_t x) { return x + 1; }
"""
extern C def native_value(x: i64) -> i64
def main(args: Array[string]) -> i64
\tif len(args) == 0
\t\treturn native_value(1)
\tlet callback: Fn[i64, i64] = native_value
\tprint(len(map_intrinsic(native_value, Array[i64]())))
\tprint(7)
\treturn 0
'''

FOREIGN_CALLS = {
    'direct': 'return native_value(7)',
    'indirect': 'let f: Fn[i64, i64] = native_value\n\treturn f(7)',
    'elementwise': 'return map_intrinsic(native_value, [7])[!0]',
}

MODULE_CASES = {
    'unused_native_library': {
        'Lib': '''inline C """
int64_t native_value(int64_t x) { return x + 1; }
"""
export extern C def native_value(x: i64) -> i64
export def pure_value() -> i64
\treturn 19
''',
        'Main': '''import Lib alias L
def main() -> i64
\tprint(L.pure_value())
\treturn 0
''',
    },
    'linked_values_and_generics': {
        'Lib': '''export rec Box(items: Array[string])
export def wrap(x)
\treturn [x]
export def decorate(x: string) -> string
\treturn "<" + x + ">"
export def make() -> Box
\treturn Box(["one"])
''',
        'Middle': '''import Lib alias L
export def callback() -> Fn[string, string]
\treturn L.decorate
export def forward(x: string) -> string
\treturn L.wrap(x)[!0]
''',
        'Main': '''import Lib alias L
import Middle alias M
def main() -> i64
\tlet original = L.make()
\tvar changed = original.items
\tchanged .= append("two")
\tlet f = M.callback()
\tprint(f(M.forward(original.items[!0])))
\tprint(len(original.items))
\tprint(len(changed))
\tprint(L.wrap(9)[!0])
\treturn 17
''',
    },
}


def run(args, timeout=100):
    return run_command([str(arg) for arg in args], capture_output=True, timeout=timeout)


def check_capacity_boundaries(root, compiler, cache, runtime):
    # Ask the host C compiler for the actual emitted cell layouts; allocating
    # near these limits is impractical, so only overflow cases run natively.
    probe = root / 'capacity-layout.c'
    binary = executable_path(root / 'capacity-layout')
    probe.write_text('''#include "sirius_rewrite_runtime.h"
#include <stdio.h>
typedef struct { bool a; uint64_t b; bool c; } R;
typedef struct { bool has_value; R value; } OptionalR;
typedef struct { bool a; } A;
typedef struct { uint64_t a; bool b; } B;
typedef struct { uint64_t tag; union { A a; B b; } data; } U;
int main(void) {
    printf("%zu %zu %zu %zu %zu %zu %zu %zu %zu\\n", sizeof(S_Array_i64),
           sizeof(int64_t), sizeof(bool), sizeof(double), sizeof(S_String *),
           sizeof(R), sizeof(OptionalR), sizeof(U), sizeof(S_Array *));
    return 0;
}
''', encoding='utf-8')
    compile_rewrite_c(cache.cc, probe, binary, runtime)
    result = run([binary])
    assert result.returncode == 0, result
    header, *widths = map(int, result.stdout.split())
    types = ['i64', 'bool', 'f64', 'string', 'R', 'Optional[R]', 'U', 'Array[i64]']
    # SIZE_MAX belongs to the host ABI, obtained from the native compiler.
    probe.write_text('''#include <stdint.h>
#include <stdio.h>
int main(void) { printf("%zu\\n", SIZE_MAX); return 0; }
''', encoding='utf-8')
    compile_rewrite_c(cache.cc, probe, binary, runtime)
    result = run([binary])
    assert result.returncode == 0, result
    size_max = int(result.stdout)
    signed_max = (1 << 63) - 1
    declarations = ('rec R(a: bool, b: i64, c: bool)\n'
                    'rec A(a: bool)\nrec B(a: i64, b: bool)\nlet U = A | B\n')
    branches = []
    cases = []
    for type_name, width in zip(types, widths):
        limit = min(signed_max, (size_max - (header if type_name == 'i64' else 0)) // width)
        for capacity, overflow in ((limit, False), (limit + 1, True)):
            if capacity > signed_max:
                continue
            case = str(len(cases))
            branches.append(f'\tif args[!1] == "{case}"\n\t\tlet xs = Array[{type_name}].with_capacity({capacity})\n\t\tprint(len(xs))\n\t\treturn 0\n')
            cases.append((case, type_name, capacity, overflow))
    source = root / 'capacity-boundaries.sirius'
    generated = root / 'capacity-boundaries.c'
    binary = executable_path(root / 'capacity-boundaries')
    source.write_text(declarations + 'def main(cli_args) -> i64\n\tlet args = cli_args\n' + ''.join(branches) + '\treturn 1\n', encoding='utf-8')
    compiled = run([compiler, source, generated])
    assert compiled.returncode == 0, compiled.stderr
    compile_rewrite_c(cache.cc, generated, binary, runtime)
    for case, type_name, capacity, overflow in cases:
        interpreted = run([compiler, '--interpret', source, '--', case])
        if overflow:
            native = run([binary, case])
            assert native.returncode != 0 and b'array too large' in native.stderr, (type_name, capacity, native)
            assert interpreted.returncode != 0 and b'array too large' in interpreted.stderr, (type_name, capacity, interpreted)
        else:
            assert interpreted.returncode == 0 and normalize_newlines(interpreted.stdout) == b'0\n', (type_name, capacity, interpreted)


def check_find_boundaries(root, compiler, cache, runtime):
    source = root / 'find-boundaries.sirius'
    generated = root / 'find-boundaries.c'
    binary = executable_path(root / 'find-boundaries')
    haystack_path, needle_path = root / 'haystack.txt', root / 'needle.txt'
    source.write_text('''def main(cli_args) -> i64
\tlet args = cli_args
\tlet haystack = read_text(args[!1]) else return 2
\tlet needle = read_text(args[!2]) else return 3
\tprint(haystack.find(needle) or -1)
\treturn 0
''', encoding='utf-8')
    compiled = run([compiler, source, generated])
    assert compiled.returncode == 0, compiled.stderr
    compile_rewrite_c(cache.cc, generated, binary, runtime)
    # Raw text reads supply byte sequences that valid source literals cannot express.
    for haystack, needle, offset in (
        (b'\xc3\xa9', b'\xa9', -1),  # Match would start inside é.
        (b'\xc3\xa9', b'\xc3', -1),  # Match would end inside é.
        (b'\xc3\xa9\xc3', b'\xc3', 2),  # Skip the split match and keep searching.
        (b'\xa9', b'', 0),
        (b'', b'', 0),
        ('éé'.encode(), 'é'.encode(), 0),
        ('é€😀\0é'.encode(), '😀\0é'.encode(), 5),
    ):
        haystack_path.write_bytes(haystack)
        needle_path.write_bytes(needle)
        for command in ([binary], [compiler, '--interpret', source, '--']):
            result = run([*command, haystack_path, needle_path])
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
                0, f'{offset}\n'.encode(), b''), (haystack, needle, result)


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime()
    with tempfile.TemporaryDirectory(prefix='sirius-mir-interpreter-') as tmp:
        root = Path(tmp)
        check_find_boundaries(root, compiler, cache, runtime)
        check_capacity_boundaries(root, compiler, cache, runtime)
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
            if name == 'optional_scalar_format':
                expected_stdout = (
                    b'None\nNone\nSome(false)\nSome(true)\nSome(-0)\n'
                    b'Some(0.10000000000000001)\nSome(inf)\nSome(nan)\n'
                    b'Some(-9223372036854775808)\nSome(9223372036854775807)\n'
                    b'None:Some(false):Some(true):None:Some(-0):Some(0.10000000000000001)\n'
                )
                assert actual == (0, expected_stdout, b''), actual
        for name, (program, diagnostic) in TRAPS.items():
            source.write_text(program, encoding='utf-8')
            interpreted = run([compiler, '--interpret', source])
            compiled = run([compiler, source, c_path])
            assert compiled.returncode == 0, (name, compiled.stderr)
            compile_rewrite_c(cache.cc, c_path, executable, runtime)
            native = run([executable])
            assert native.returncode != 0 and diagnostic.encode() in native.stderr, (name, native)
            assert interpreted.returncode == 1 and interpreted.stderr.startswith(b'ERROR ') and diagnostic.encode() in interpreted.stderr, (name, interpreted)
            assert normalize_newlines(interpreted.stdout) == normalize_newlines(native.stdout), (name, interpreted, native)
        for name, expression in FOREIGN_CALLS.items():
            source.write_text('extern C def native_value(x: i64) -> i64\n'
                              'def main() -> i64\n\tprint(17)\n\t' + expression + '\n', encoding='utf-8')
            interpreted = run([compiler, '--interpret', source])
            assert interpreted.returncode == 1 and b'foreign C call cannot be interpreted: native_value' in interpreted.stderr, (name, interpreted)
            assert normalize_newlines(interpreted.stdout) == b'17\n', (name, interpreted.stdout)
        # Program arguments propagate through calls, and I/O results and bytes
        # agree with native execution, including missing files and empty text.
        source.write_text('''def execute_io(args: Array[string]) -> i64
\tprint(len(args))
\tprint(args[!3])
\tprint(args[!4])
\tlet text = read_text(args[!1]) else return 21
\tprint(write_text(args[!2], text))
\tprint(read_text(args[!2]) or "missing")
\tprint(read_text(args[!5]) or "missing")
\tprint(write_text(args[!5], text))
\treturn 0
def main(cli_args) -> i64
\treturn execute_io(cli_args)
''', encoding='utf-8')
        input_path = root / 'input file.txt'
        output_path = root / 'output file.txt'
        missing_path = root / 'missing directory' / 'file.txt'
        compiled = run([compiler, source, c_path])
        assert compiled.returncode == 0, compiled.stderr
        compile_rewrite_c(cache.cc, c_path, executable, runtime)
        for contents in (b'', 'hello \u00e9\n'.encode('utf-8')):
            input_path.write_bytes(contents)
            args = [input_path, output_path, '', 'spaces and \u00e9', missing_path]
            interpreted = run([compiler, '--interpret', source, '--', *args])
            interpreted_bytes = output_path.read_bytes()
            output_path.unlink()
            native = run([executable, *args])
            assert (interpreted.returncode, interpreted.stdout, interpreted.stderr) == (native.returncode, native.stdout, native.stderr), (interpreted, native)
            assert interpreted_bytes == output_path.read_bytes() == contents
        # argv[0] identifies the source or entry, and the separator is optional
        # when there are no program arguments.
        source.write_text('def main(cli_args) -> i64\n\tprint(cli_args[!0])\n\treturn 0\n', encoding='utf-8')
        for extra in ([], ['--']):
            result = run([compiler, '--interpret', source, *extra])
            assert result.returncode == 0 and result.stdout.strip().decode('utf-8') == str(source), result
        source.write_text('def main(argv: Array[string]) -> i64\n\tvar copy = argv\n\tcopy[!1] = "changed"\n\tprint(argv[!1])\n\tprint(copy[!1])\n\treturn 0\n', encoding='utf-8')
        result = run([compiler, '--interpret', source, '--', 'original'])
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'original\nchanged\n', b''), result
        unintended_output = root / 'must-not-be-generated.c'
        invalid_args = run([compiler, '--interpret', source, unintended_output])
        assert invalid_args.returncode == 2 and b'usage:' in invalid_args.stderr and not unintended_output.exists(), invalid_args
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
        modules = root / 'modules'
        modules.mkdir()
        for name, sources in MODULE_CASES.items():
            for module, text in sources.items():
                (modules / (module + '.sirius')).write_text(text, encoding='utf-8')
            interpreted = run([compiler, '--interpret-modules', modules, 'Main'])
            compiled = run([compiler, '--compile-modules', modules, 'Main', c_path])
            assert compiled.returncode == 0, (name, compiled.stderr)
            compile_rewrite_c(cache.cc, c_path, executable, runtime)
            native = run([executable])
            actual = (interpreted.returncode, normalize_newlines(interpreted.stdout), normalize_newlines(interpreted.stderr))
            expected = (native.returncode, normalize_newlines(native.stdout), normalize_newlines(native.stderr))
            assert actual == expected, (name, actual, expected)
        # Loading, semantic checks and unsupported operations must all fail
        # before the entry point has any observable output.
        for name, sources, diagnostic in (
            ('missing', {'Main': 'import Missing alias M\ndef main() -> i64\n\tprint(1)\n\treturn 0\n'}, 'cannot read module'),
            ('cycle', {'Main': 'import Other alias O\ndef main() -> i64\n\tprint(1)\n\treturn 0\n', 'Other': 'import Main alias M\n'}, 'cyclic source import'),
            ('invalid', {'Main': 'import Lib alias L\ndef main() -> i64\n\tprint(1)\n\treturn L.missing()\n', 'Lib': 'export def ok() -> i64\n\treturn 0\n'}, 'unknown or ambiguous function'),
        ):
            for module, text in sources.items():
                (modules / (module + '.sirius')).write_text(text, encoding='utf-8')
            result = run([compiler, '--interpret-modules', modules, 'Main'])
            assert result.returncode == 1 and diagnostic.encode() in result.stderr and not result.stdout, (name, result)
        (modules / 'Main.sirius').write_text('def main(cli_args) -> i64\n\tlet args = cli_args\n\tprint(args[!0])\n\tprint(args[!1])\n\treturn 0\n', encoding='utf-8')
        result = run([compiler, '--interpret-modules', modules, 'Main', '--', 'module argument'])
        assert result.returncode == 0 and normalize_newlines(result.stdout) == b'Main\nmodule argument\n', result
        (modules / 'Main.sirius').write_text('def main() -> i64\n\tprint("${marker}")\n\treturn 0\n', encoding='utf-8')
        warning = run([compiler, '--warnings-as-errors', '--interpret-modules', modules, 'Main'])
        assert warning.returncode == 1 and b'unescaped interpolation marker' in warning.stderr and not warning.stdout, warning
    print(f'PASS MIR interpreter: {len(CASES)} native differentials, '
          f'{len(TRAPS)} checked traps, {len(FOREIGN_CALLS)} foreign call rejections, invalid source, linked modules')


if __name__ == '__main__':
    main()
