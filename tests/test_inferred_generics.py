#!/usr/bin/env python3
"""Inferred linked-function results: concrete specializations, ARC and rejection."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command, build_runtime
from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME


def source(value: str) -> str:
    lines = []
    for line in value.strip('\n').splitlines():
        spaces = len(line) - len(line.lstrip(' '))
        assert spaces % 4 == 0, line
        lines.append('\t' * (spaces // 4) + line[spaces:])
    return '\n'.join(lines) + '\n'


VALID = [
    ({'Lib': '''export def identity(value)
    return value
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.identity(17))
    print(L.identity("hello"))
    print(L.identity(true))
    print(len(L.identity([2, 3, 5])))
    print(L.identity(10))
    return 0
'''}, b'17\nhello\ntrue\n3\n10\n', 5),
    ({'Lib': '''export def identity(value)
    return value
''', 'Middle': '''import Lib alias L
export def forward(value)
    return L.identity(value)
''', 'Main': '''import Middle alias M
def main() -> i64
    print(M.forward(3))
    print(M.forward("word"))
    print(M.forward(true))
    return 0
'''}, b'3\nword\ntrue\n', 7),
    ({'Lib': '''export def count(values)
    return len(values)
export def greeting(value)
    return "hello"
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.count([1, 2]))
    print(L.count(["hi"]))
    print(L.greeting(true))
    return 0
'''}, b'2\n1\nhello\n', 4),
    ({'Lib': '''export def select(a, b)
    return b
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.select(true, "text"))
    print(L.select("x", 99))
    return 0
'''}, b'text\n99\n', 3),
    ({'Lib': '''export def relay(x)
    return forward(x)
def forward(y)
    return y
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.relay("ok"))
    print(L.relay(64))
    return 0
'''}, b'ok\n64\n', 5),
    ({'Lib': '''export rec Box(text: string, items: Array[string])
export def snapshot(value)
    return value
''', 'Main': '''import Lib alias L
def main() -> i64
    var first = L.Box("old", ["a", "b"])
    let second = L.snapshot(first)
    first.text = "new"
    first.items[!0] = "changed"
    print(second.text)
    print(second.items[!0])
    print(first.text)
    print(first.items[!0])
    return 0
'''}, b'old\na\nnew\nchanged\n', 2),
    ({'Lib': '''export def chosen(x, flag: bool)
    if flag
        return x
    return 4
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.chosen(9, true))
    print(L.chosen(9, false))
    return 0
'''}, b'9\n4\n', 2),
    ({'Lib': '''export def fixed(x: string)
    return x
''', 'Main': '''import Lib alias L
def local(x: i64)
    return x
def main() -> i64
    print(L.fixed("fine"))
    print(local(9))
    return 0
'''}, b'fine\n9\n', 3),
    ({'Lib': '''export def duplicate(x)
    return x + x
export def decrement(x)
    return x - 1
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.duplicate(8))
    print(L.duplicate("ab"))
    print(L.decrement(11))
    return 0
'''}, b'16\nabab\n10\n', 4),
    ({'Lib': '''export def say(v)
    return "always"
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.say("one"))
    print(L.say(2))
    return 0
'''}, b'always\nalways\n', 3),
    ({'Lib': '''export def head(values)
    return values[!0]
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.head([5, 8]))
    print(L.head(["one", "two"]))
    print(L.head([true, false]))
    print(L.head([9]))
    return 0
'''}, b'5\none\ntrue\n9\n', 4),
    ({'Types': '''export rec Item(name: string, value: i64)
export rec Holder(items: Array[Item], title: string)
''', 'Lib': '''import Types alias T
export def title(box)
    return box.title
export def inner(box)
    return box.items[!0].name
''', 'Mid': '''import Lib alias L
export def forwarded(box)
    return L.inner(box)
''', 'Main': '''import Types alias T
import Lib alias L
import Mid alias M
def main() -> i64
    var items = [T.Item("old", 4)]
    let h = T.Holder(items, "before")
    let name = M.forwarded(h)
    let title = L.title(h)
    items[!0] = T.Item("new", 5)
    print(name)
    print(title)
    print(M.forwarded(h))
    return 0
'''}, b'old\nbefore\nold\n', 4),
    ({'Lib': '''export def element(values)
    return values[!0]
export def composed(box)
    return element(box.items)
''', 'Main': '''import Lib alias L
rec Box(items: Array[string], note: i64)
def main() -> i64
    let box = Box(["part"], 1)
    print(L.composed(box))
    return 0
'''}, b'part\n', 3),
    ({'Lib': '''export def read(values)
    return values[!"key"]
''', 'Main': '''import Lib alias L
def main() -> i64
    let mapping = Dict[string, string]().insert("key", "data")
    print(L.read(mapping))
    return 0
'''}, b'data\n', 2),
    ({'Lib': '''export def head(values: Array[string])
    return values[!0]
export def choice(other, box)
    return box.field
''', 'Main': '''import Lib alias L
rec Packet(field: string)
def main() -> i64
    print(L.head(["typed"]))
    print(L.choice(true, Packet("selected")))
    return 0
'''}, b'typed\nselected\n', 3),
]

INVALID = [
    ({'Lib': 'export def broken(x)\n    return broken(x)\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.broken(1)\n'}, 'cannot infer function result'),
    ({'Lib': 'export def choose(x, flag: bool)\n    if flag\n        return x\n    return 4\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    print(L.choose("word", true))\n    return 0\n'}, 'return type mismatch'),
    ({'Lib': 'export def echo(x)\n    return x\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.echo("not i64")\n'}, 'return type mismatch'),
    ({'Lib': 'export def echo(x)\n    return x\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.echo(1, 2)\n'}, 'argument count mismatch'),
    ({'Lib': 'export def impossible(x)\n    return missing\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.impossible(1)\n'}, 'unknown name: missing'),
    ({'Main': 'def main()\n    return 0\n'}, 'main must have signature'),
    ({'Lib': 'export def index(x)\n    return x\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    print(L.index([1, "x"]))\n    return 0\n'}, 'array element type mismatch'),
    ({'Lib': 'export def head(x)\n    return x[!0]\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    print(L.head(42))\n    return 0\n'}, 'checked array read requires array and i64 index'),
    ({'Lib': 'export def field(x)\n    return x.absent\n', 'Main': 'import Lib alias L\nrec Data(name: string)\ndef main() -> i64\n    print(L.field(Data("test")))\n    return 0\n'}, 'unknown record field: absent'),
    ({'Lib': 'export def head(x)\n    return x[!"wrong"]\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    print(L.head([1, 2]))\n    return 0\n'}, 'checked array read requires array and i64 index'),
    ({'Lib': 'export def optional_head(x)\n    return x[?0]\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.optional_head([1])\n'}, 'return type mismatch'),
]


# Local immutable alias inference, including nested projections, forwarding,
# managed snapshots, and names shadowed inside branches or loops.
VALID.extend([
    ({'Lib': '''export def identity(value)
    let alias = value
    return alias
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.identity(1))
    print(L.identity("hello"))
    return 0
'''}, b'1\nhello\n', 3),
    ({'Lib': '''export def name(box)
    let element = box.items[!0]
    let result = element.name
    return result
''', 'Main': '''import Lib alias L
rec Item(name: string)
rec Box(items: Array[Item])
def main() -> i64
    let box = Box([Item("alpha")])
    print(L.name(box))
    return 0
'''}, b'alpha\n', 2),
    ({'Lib': '''export def entry(mapping)
    let alias = mapping
    let value = alias[!"key"]
    return value
''', 'Main': '''import Lib alias L
def main() -> i64
    let mapping = Dict[string, string]().insert("key", "data")
    print(L.entry(mapping))
    return 0
'''}, b'data\n', 2),
    ({'Lib': '''export def part(box)
    let alias = box
    let elements = alias.items
    return elements[!0].name
export def forwarded(box)
    let value = part(box)
    return value
''', 'Main': '''import Lib alias L
rec Item(name: string)
rec Box(items: Array[Item])
def main() -> i64
    var items = [Item("old")]
    let box = Box(items)
    items[!0] = Item("new")
    print(L.forwarded(box))
    return 0
'''}, b'old\n', 3),
    ({'Lib': '''export def head(values, flag: bool)
    if flag
        let values = "inner"
        let result = values
        return result
    let result = values[!0]
    return result
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.head(["outer"], true))
    print(L.head(["outer"], false))
    return 0
'''}, b'inner\nouter\n', 2),
    ({'Lib': '''export def outer(values)
    for values in 0..2
        print(values)
    let result = values[!0]
    return result
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.outer(["outer"]))
    return 0
'''}, b'0\n1\nouter\n', 2),
    ({'Lib': '''export def first(values)
    let alias = values
    return choose(alias)
def choose(values)
    let item = values[!0]
    return item
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.first([42]))
    return 0
'''}, b'42\n', 3),
])
# Mutable bindings keep a fixed type even as their values change; the
# initializer's type projection is valid for result inference.
VALID.extend([
    ({'Lib': '''export def mutable(values)
    var item = values[!0]
    item = values[!1]
    return item
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.mutable([1, 2]))
    print(L.mutable(["old", "new"]))
    return 0
'''}, b'2\nnew\n', 3),
])
INVALID.extend([
    ({'Lib': '''export def mutable(values)
    var item = values[!0]
    item = "wrong"
    return item
''', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.mutable([1])\n'}, 'assignment type mismatch'),
    ({'Lib': '''export def escape(values)
    if true
        let item = values[!0]
    return item
''', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.escape([1])\n'}, 'unknown name: item'),
    ({'Lib': '''export def shadow(value, flag: bool)
    if flag
        let value = 3
        return value
    return value
''', 'Main': 'import Lib alias L\ndef main() -> i64\n    print(L.shadow("text", true))\n    return 0\n'}, 'return type mismatch'),
    ({'Lib': '''export def forward(value)
    let earlier = later
    let later = value
    return earlier
''', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.forward(2)\n'}, 'unknown name: later'),
    ({'Lib': '''export def wrong(value)
    let item = value[!0]
    return item
''', 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.wrong(12)\n'}, 'checked array read requires array and i64 index'),
])


# Demand-driven results are checked from concrete expressions, not from
# a parameter projection. Unused bodies remain unchecked; used bodies get
# their ordinary semantic diagnostics at instantiation.
VALID.extend([
    ({'Lib': 'export def unused(x)\n    return missing\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    return 0\n'}, b'', 1),
    ({'Lib': """export def combine(a, b)
    return a + b
export def optional_head(values)
    return values[?0]
export def local(value)
    let x: f64 = f64(value)
    return [x, x + 1.0]
export def choose(values, flag: bool)
    if flag
        return values
    return []
""", 'Main': """import Lib alias L
def main() -> i64
    print(L.combine(2, [1, 2])[!1])
    print(L.combine([1, 2], 2)[!1])
    print(L.optional_head(["ok"]) or "empty")
    print(L.optional_head(Array[string]()) or "empty")
    print(L.local(5)[!1])
    print(len(L.choose(["a"], true)))
    print(len(L.choose(["a"], false)))
    return 0
"""}, b'4\n4\nok\nempty\n6\n1\n0\n', 6),
    ({'Lib': """export def make[K, V](key: K, value: V) -> Dict[K, V]
    return Dict[K, V]().insert(key, value)
""", 'Mid': """import Lib alias L
export def forward(key, value)
    return L.make(key, value)
""", 'Main': """import Mid alias M
def main() -> i64
    let a = M.forward("key", 12)
    let b = M.forward(7, "old")
    var c = b
    c = c.insert(7, "new")
    print(a[!"key"])
    print(b[!7])
    print(c[!7])
    return 0
"""}, b'12\nold\nnew\n', 5),
    ({'Lib': """rec Private(value: i64)
export def infer(x, n: i64)
    return anchor(x, n)
def anchor(x, n: i64) -> i64
    if n > 0
        return infer(x, n - 1)
    return Private(8).value
""", 'Main': """import Lib alias L
def main() -> i64
    print(L.infer("x", 3))
    return 0
"""}, b'8\n', 3),
    ({'A': 'export def same(x)\n    return x + x\n',
      'B': 'export def same(x)\n    return [x]\n',
      'Main': """import A alias X
import B alias Y
def main() -> i64
    print(X.same(5))
    print(Y.same(5)[!0])
    print(X.same(7))
    return 0
"""}, b'10\n5\n14\n', 3),

])
INVALID.extend([
    ({'Lib': """export def first(x)
    return second(x)
def second(x)
    return first(x)
""", 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.first(1)\n'}, 'recursive inference requires -> annotation'),
    ({'Lib': """export def recurse(x, n: i64)
    if n == 0
        return x
    return recurse(x, n - 1)
""", 'Main': 'import Lib alias L\ndef main() -> i64\n    return L.recurse(1, 2)\n'}, 'recursive inference requires -> annotation'),
    ({'Lib': 'export def recurse(x)\n    return recurse([x])\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    return L.recurse(1)\n'}, 'generic result resolution limit exceeded'),
    ({'Lib': 'export def unused(x)\n    return missing\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    if false\n        return L.unused(1)\n    return 0\n'}, 'Lib.unused:2: unknown name: missing'),
])


# The iterative resolver handles deep dependencies without native checker
# recursion. Generic instances still consume the independent instance budget.
def inference_chain(count, anchor=None):
    body = ''
    for i in range(count):
        target = f'forward_{i + 1}(x)' if i + 1 < count else 'x'
        annotation = ' -> i64' if i == anchor else ''
        body += f'def forward_{i}(x){annotation}\n    return {target}\n'
    return body + 'def main() -> i64\n    print(forward_0(7))\n    return 0\n'


VALID.extend([
    ({'Main': inference_chain(16)}, b'7\n', 17),
    ({'Main': inference_chain(128)}, b'7\n', 129),
    ({'Main': inference_chain(24, anchor=12)}, b'7\n', 25),
])
INVALID.extend([
    ({'Main': inference_chain(129)}, 'generic result resolution limit exceeded'),
    ({'Main': ''.join(f'def instance_{i}(x)\n    return x\n' for i in range(129))
      + 'def main() -> i64\n' + ''.join(f'    let x{i} = instance_{i}(1)\n' for i in range(129))
      + '    return 0\n'}, 'generic result resolution limit exceeded'),
])


# Ordinary inferred functions use the same checker as generic instances.
# Cover forward calls, private declarations, function values, native map,
# inferred-to-generic forwarding and concrete signatures exported to callers.
VALID.extend([
    ({'Lib': """rec Private(value: i64)
export def apply(x: i64)
    let f = callback
    return f(x)
export def callback(x: i64)
    return Private(x + 1).value
export def make(x: i64)
    return wrap(x, true)
def wrap(x, flag)
    return Dict[i64, bool]().insert(x, flag)
export def mapped(xs: Array[i64])
    return map_intrinsic(callback, xs)
export def get_callback()
    return callback
""", 'Main': """import Lib alias L
def main() -> i64
    let f = L.callback
    let g = L.get_callback()
    print(L.apply(4))
    print(f(5))
    print(g(6))
    print(L.make(8)[!8])
    print(L.mapped([8, 9])[!1])
    return 0
"""}, b'5\n6\n7\ntrue\n10\n', 7),
    ({'Main': """def inferred(x: i64)
    return anchor(x)
def anchor(x: i64) -> i64
    if x == 0
        return 42
    return inferred(x - 1)
def main() -> i64
    print(inferred(4))
    return 0
"""}, b'42\n', 3),
    # Ordinary inferred signatures must not consume the generic limit.
    ({'Main': ''.join(f'def ordinary_{i}()\n    return {i}\n' for i in range(129))
      + 'def identity(x)\n    return x\ndef main() -> i64\n    print(identity(ordinary_128()))\n    return 0\n'}, b'128\n', 131),
])
INVALID.extend([
    ({'Main': 'def unused(x: i64)\n    return missing\ndef main() -> i64\n    return 0\n'}, 'unknown name: missing'),
    ({'Main': 'def a(x: i64)\n    return b(x)\ndef b(x: i64)\n    return a(x)\ndef main() -> i64\n    return 0\n'}, 'recursive inference requires -> annotation'),
    ({'Main': 'def first()\n    return second\ndef second()\n    return first\ndef main() -> i64\n    return 0\n'}, 'recursive inference requires -> annotation'),
    ({'Main': 'def a(x: i64)\n    return generic(x)\ndef generic(x)\n    return a(x)\ndef main() -> i64\n    return 0\n'}, 'recursive inference requires -> annotation'),
    ({'Main': 'def wrong(x: bool)\n    if x\n        return 1\n    return "text"\ndef main() -> i64\n    return 0\n'}, 'return type mismatch'),
])


# Ordinary inferred signatures are not bounded by the generic limit.
def ordinary_chain(count, anchor=None):
    return re.sub(r'^(def forward_\d+)\(x\)', r'\1(x: i64)', inference_chain(count, anchor), flags=re.MULTILINE)


VALID.extend([
    ({'Main': ordinary_chain(16)}, b'7\n', 17),
    ({'Main': ordinary_chain(512)}, b'7\n', 513),
    ({'Main': ordinary_chain(24, anchor=12)}, b'7\n', 25),
])
# Exercise a deep cycle, both with and without a concrete result anchor.
def cyclic_chain(count, anchor=None):
    body = ''
    for i in range(count):
        annotation = ' -> i64' if i == anchor else ''
        body += f'def chain_{i}(x: i64){annotation}\n    if x == 0\n        return 7\n    return chain_{(i+1) % count}(x-1)\n'
    return body + 'def main() -> i64\n    print(chain_0(60))\n    return 0\n'

VALID.append(({'Main': cyclic_chain(64, anchor=40)}, b'7\n', 65))
INVALID.append(({'Main': cyclic_chain(64)}, 'recursive inference requires -> annotation'))
# A function reference can suspend a body, not only a direct call. Multiple
# missing dependencies must be retried in order and share cached results.
VALID.append(({'Main': """def start(x: i64)
    let f = left
    let g = right
    return f(x) + g(x)
def left(x: i64)
    return leaf(x)
def right(x: i64)
    return leaf(x) + 1
def leaf(x: i64)
    return x * 2
def main() -> i64
    print(start(3))
    return 0
"""}, b'13\n', 5))


# Cached ordinary bodies finish in dependency order, but their conversions,
# match fields and generic requests must be published in source order. The
# annotated function between them must still be checked normally.
VALID.append(({'Main': """rec Word(text: string)
rec Number(value: i64)
let U = Word | Number
def forward(flag: bool)
    return consume(choose(flag)[!0]) + tag(0, Word("x"))
def explicit(x: i64) -> i64
    return tag(x, Number(x))
def choose(flag: bool)
    if flag
        let values: Array[U] = [Word("first")]
        return values
    return [Number(7), Word("last")]
def consume(item: U)
    match item
        Word(text)
            return len(text)
        Number(value)
            return value
def tag(ignored, item: U) -> i64
    return U.index(item)
def main() -> i64
    print(forward(true))
    print(forward(false))
    print(explicit(9))
    return 0
"""}, b'5\n7\n1\n', 6))
INVALID.append(({'Main': """def inferred()
    return [true]
def annotated() -> i64
    return "wrong"
def main() -> i64
    return 0
"""}, 'return type mismatch'))


# Three suspensions in one inferred body: preserve a return-derived union
# context, nested lexical scopes, managed values, function
# references, generic requests and conversions across the resumed prefix.
VALID.append(({'Main': """rec Word(text: string)
rec Number(value: i64)
let U = Word | Number
def root(flag: bool)
    let initial: Array[U] = [Word("old")]
    if flag
        return initial
    var values = initial
    let n = first(2)
    if n > 0
        let transform = second
        let wrapped = wrap(transform(n))
        values = values.append(Number(third(wrapped[!0])))
    return values
def first(x: i64)
    return x + 1
def second(x: i64)
    return x * 2
def wrap(x)
    return [x]
def third(x: i64)
    return x + 4
def main() -> i64
    let first = root(true)
    let result = root(false)
    print(len(first))
    print(len(result))
    match result[!1]
        Word(text)
            print(text)
        Number(value)
            print(value)
    return 0
"""}, b'1\n2\n10\n', 6))
# A suspended parent may have a child with its own multiple dependencies;
# only the parent retains a continuation. A later invalid child reports the
# same contextual source location rather than leaking tentative signatures.
INVALID.append(({'Main': """def root(x: i64)
    let a = first(x)
    let b = second(a)
    return bad(b)
def first(x: i64)
    return x + 1
def second(x: i64)
    return inner_a(x) + inner_b(x)
def inner_a(x: i64)
    return x + 2
def inner_b(x: i64)
    return x + 3
def bad(x: i64)
    return missing
def main() -> i64
    return root(1)
"""}, 'Main.root:4: Main.bad:14: unknown name: missing'))
# Late generic requests use the same worklist, even when the ordinary
# result roots are already done. Each leaf interns a larger array type.
VALID.append(({'Main': """def root(x)
    let a = leaf(x)
    let b = leaf([a])
    return len(leaf([b]))
def leaf(x)
    return [x]
def main() -> i64
    print(root(3))
    return 0
"""}, b'1\n', 5))


# Suspend inside a match alternative, then at an intrinsic-map callback.
# Coverage, payload bindings and conversions must survive both resumes.
VALID.append(({'Main': """rec Word(text: string)
rec Number(value: i64)
let U = Word | Number
def root(item: U)
    var total = first(1)
    match item
        Word(text)
            total += second(len(text))
            let values = map_intrinsic(third, [total, 2])
            total += values[!0]
        Number(value)
            total += value
    return total
def first(x: i64)
    return x + 1
def second(x: i64)
    return x * 2
def third(x: i64)
    return x + 1
def main() -> i64
    print(root(Word("abc")))
    print(root(Number(7)))
    return 0
"""}, b'17\n9\n', 5))


def run(*args):
    return run_command([str(arg) for arg in args], capture_output=True, timeout=100)


def main():
    cache = BuildCache(require_cc())
    # Reuse the generic compiler cache across both suites.
    compiler = cache.rewrite_driver('rewrite-generics-v1', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-inferred-generics-') as tmp:
        root = Path(tmp)
        generated = root / 'generated.c'
        runtime = root / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        for number, (files, expected, count) in enumerate(VALID):
            for name, text in files.items():
                (root / f'{name}.sirius').write_text(source(text))
            result = run(compiler, '--compile-modules', root, 'Main', generated)
            assert result.returncode == 0, (number, result.stderr)
            output = generated.read_bytes()
            result = run(compiler, '--compile-modules', root, 'Main', generated)
            assert result.returncode == 0 and generated.read_bytes() == output, (number, result.stderr)
            definitions = len(re.findall(rb'^static inline [^\n]*\bsf1_\d+_\d+_\d+_\d+\([^\n]*\) \{', output, re.MULTILINE))
            assert definitions == count, (number, definitions, count)
            binary = executable_path(root / f'case_{number}')
            execute([cache.cc, *C_FLAGS, '-Wno-unused-function', '-DSIRIUS_ARC_AUDIT',
                     '-I', str(RUNTIME), str(generated), str(runtime),
                     *link_flags(cache.cc), '-o', str(binary)])
            actual = run(binary)
            assert actual.returncode == 0 and normalize_newlines(actual.stdout) == expected and not actual.stderr, (number, actual)
        for number, (files, fragment) in enumerate(INVALID):
            for name, text in files.items():
                (root / f'{name}.sirius').write_text(source(text))
            result = run(compiler, '--compile-modules', root, 'Main', generated)
            assert result.returncode == 1 and fragment.encode() in result.stderr, (number, result)
    print(f'PASS inferred generic results: {len(VALID)} ARC-audited valid, {len(INVALID)} invalid, deterministic C')


if __name__ == '__main__':
    main()
