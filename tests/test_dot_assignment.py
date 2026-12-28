#!/usr/bin/env python3
"""Compound dot calls reuse ordinary calls and once-evaluated assignment paths."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import ownership_modes, build_runtime, run_list as run
from build_support import BuildCache, require_cc
from benchmark_ownership import parse_profile
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c

PROGRAM = '''rec Point(x: i64, y: i64)
rec Box(point: Point, words: Array[string])
def move(this: Point, dx: i64, dy: i64) -> Point
	return Point(this.x + dx, this.y + dy)
def twice(this: Point) -> Point
	return Point(this.x * 2, this.y * 2)
def index() -> i64
	print(71)
	return 0
def delta() -> i64
	print(72)
	return 4
def main() -> i64
	var p = Point(1, 2)
	let old = p
	p .= move(3, 5).twice()
	print(p.x)
	print(p.y)
	print(old.x)
	let shifted = p.move(1, 2)
	print(shifted.x)
	var boxes = [Box(p, ["old"])]
	let snapshot = boxes
	boxes[!index()].point .= move(delta(), 1)
	boxes[!0].words .= append("new").append("last")
	print(boxes[!0].point.x)
	print(snapshot[!0].point.x)
	print(boxes[!0].words[!2])
	print(len(snapshot[!0].words))
	var a = [1]
	let copy = a
	a .= append(a[!0] + 1)
	print(len(a))
	print(len(copy))
	var d = Dict[string, i64]()
	d .= insert("key", 9)
	print(d[!"key"])
	var text = "abcd"
	text .= slice(1, 3)
	print(text)
	var rows = SoA[Point]().append(Point(2, 3))
	let previous = rows
	rows .= append(Point(4, 5))
	rows[!0] .= move(5, 6)
	print(rows.x[!0])
	print(previous.x[!0])
	print(len(rows))
	return 0
'''
EXPECTED = b'8\n14\n1\n9\n71\n72\n12\n8\nlast\n1\n2\n1\n9\nbc\n7\n2\n2\n'

INVALID = [
    ('immutable root', 'def main() -> i64\n\tlet a = [1]\n\ta .= append(2)\n\treturn 0\n', b'immutable binding'),
    ('immutable path', 'rec Box(a: Array[i64])\ndef main() -> i64\n\tlet b = Box([1])\n\tb.a .= append(2)\n\treturn 0\n', b'immutable binding'),
    ('wrong result', 'def main() -> i64\n\tvar a = "abcd"\n\ta .= starts_with("a")\n\treturn 0\n', b'dot-call assignment result type mismatch'),
    ('wrong indexed result', 'def main() -> i64\n\tvar a = ["abcd"]\n\ta[!0] .= starts_with("a")\n\treturn 0\n', b'dot-call assignment result type mismatch'),
    ('wrong field result', 'rec Box(a: string)\ndef main() -> i64\n\tvar b = Box("a")\n\tb.a .= starts_with("a")\n\treturn 0\n', b'dot-call assignment result type mismatch'),
    ('wrong first parameter', 'def update(x: i64) -> i64\n\treturn x + 1\ndef main() -> i64\n\tvar a = 1\n\ta .= update()\n\treturn 0\n', b'first parameter named this'),
    ('missing arguments', 'def main() -> i64\n\tvar a = [1]\n\ta .= append\n\treturn 0\n', b'expected dot-call arguments'),
    ('not a call chain', 'def main() -> i64\n\tvar a = [1]\n\ta .= append(2) + [3]\n\treturn 0\n', b'newline'),
    ('unknown method', 'def main() -> i64\n\tvar a = 1\n\ta .= unknown()\n\treturn 0\n', b'first parameter named this'),
    ('union injection disallowed', '''rec A(n: i64)
rec B(s: string)
let Result = A | B
def as_a(this: Result) -> A
	return A(1)
def main() -> i64
	var x: Result = Result.A(A(2))
	x .= as_a()
	return 0
''', b'dot-call assignment result type mismatch'),
    ('parameter immutable', 'def bad(a: Array[i64]) -> Array[i64]\n\ta .= append(2)\n\treturn a\ndef main() -> i64\n\treturn 0\n', b'immutable binding'),
    ('ambiguous callable field', """rec Box(update: Fn[i64, i64])
def identity(x: i64) -> i64
	return x
def update(this: Box) -> Box
	return this
def main() -> i64
	var box = Box(identity)
	box .= update()
	return 0
""", b'ambiguous dot-call'),
    ('destructuring excluded', 'def main() -> i64\n\tvar a = 1\n\t{a} .= update()\n\treturn 0\n', b'ERROR'),
]

GENERIC = '''import Utility alias U
rec Point(x: i64, y: i64)
rec Holder(point: Point)
def identity[T](this: T) -> T
	return this
def twice(this)
	return {x = this.x * 2, y = this.y * 2}
def x_coord(this: Point) -> i64
	return this.x
def to_point(this: i64) -> Point
	return Point(this, this + 1)
def main() -> i64
	var p = Point(5, 7)
	p .= identity().twice()
	print(p.x)
	print(p.y)
	let q = p.identity()
	print(q.x)
	print(U.number())
	let U = Holder(q)
	print(U.point.twice().x)
	p .= x_coord().to_point()
	print(p.y)
	return 0
'''


# Exercise the same source-level growth optimizations with and without sugar.
GROWTH = '''rec Row(value: i64, label: string)
rec Part(items: Array[string], mapping: Dict[string, string], arrays: Array[Array[i64]], rows: SoA[Row])
rec State(part: Part)
def main() -> i64
	var s = State(Part([str(0)], Dict[string, string]().insert("key", "old"), [[1]], SoA[Row]()))
	let index = 0
	for k in 0..32
		s.part.items = s.part.items.append(str(k))
		s.part.mapping = s.part.mapping.insert("key", str(k))
		s.part.arrays[!index] = s.part.arrays[!index].append(k)
		s.part.rows = s.part.rows.append(Row(k, str(k)))
	print(len(s.part.items))
	print(s.part.mapping[!"key"])
	print(len(s.part.arrays[!0]))
	print(s.part.rows[!-1].label)
	return 0
'''

# Parent-observing arguments must run before mutation. The checked index is
# effectful, so it must run exactly once and before the argument.
EFFECTFUL_GROWTH = '''rec State(arrays: Array[Array[i64]])
def index() -> i64
	print(71)
	return 0
def argument(s: State) -> i64
	print(len(s.arrays[!0]))
	return 9
def main() -> i64
	var s = State([[1]])
	let saved = s
	s.arrays[!index()] .= append(argument(s))
	print(s.arrays[!0][!-1])
	print(len(saved.arrays[!0]))
	return 0
'''


def growth_profiles(cache, compiler, root, source, generated, binary, audit, modes):
    profile_modes = [mode for mode in modes if mode in ('', '--reuse-slots')]
    profile = build_runtime(cache.cc, root / 'profile.o', '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE')
    for indexed in (False, True):
        for shared in (False, True):
            text = GROWTH
            expected = b'33\n31\n33\n31\n'
            if shared:
                text = text.replace('\tlet index = 0', '\tlet saved = s\n\tlet index = 0')
                text = text.replace('\treturn 0', '\tprint(len(saved.part.items))\n\tprint(saved.part.mapping[!"key"])\n\tprint(len(saved.part.arrays[!0]))\n\tprint(len(saved.part.rows))\n\treturn 0')
                expected += b'1\nold\n1\n0\n'
            if indexed:
                text = text.replace('var s = State(', 'var s = [State(').replace('SoA[Row]()))', 'SoA[Row]()))]').replace('s.part.', 's[!0].part.').replace('saved.part.', 'saved[!0].part.')
            sugar, n = re.subn(r'(?m)^(\t+)(s\S+) = \2\.(append|insert)\(', r'\1\2 .= \3(', text)
            assert n == 4, text
            for mode in profile_modes:
                profiles = []
                for program in (text, sugar):
                    source.write_text(program, encoding='utf-8')
                    r = run([compiler, *([mode] if mode else []), source, generated])
                    assert r.returncode == 0, (indexed, shared, mode, r)
                    compile_rewrite_c(cache.cc, generated, binary, profile)
                    r = run([binary])
                    assert r.returncode == 0 and normalize_newlines(r.stdout) == expected, (indexed, shared, mode, r)
                    profiles.append(parse_profile(r.stderr))
                for field in ('i64_clone', 'array_clone', 'dict_clone', 'i64_copied', 'array_copied', 'dict_copied'):
                    assert profiles[0][field] == profiles[1][field], (indexed, shared, mode, field, profiles)
                if not shared and not indexed:
                    assert all(profiles[1][kind + '_clone'] == 0 for kind in ('array', 'i64', 'dict')), profiles
    if profile_modes:
        print('PASS ordinary and compound growth: exact CoW clone/copy equivalence, nested arrays, SoA and dictionaries')
    for mode in modes:
        source.write_text(EFFECTFUL_GROWTH, encoding='utf-8')
        r = run([compiler, *([mode] if mode else []), source, generated])
        assert r.returncode == 0, (mode, r)
        compile_rewrite_c(cache.cc, generated, binary, audit)
        r = run([binary])
        assert (r.returncode, normalize_newlines(r.stdout), r.stderr) == (0, b'71\n1\n9\n1\n', b''), (mode, r)
    print('PASS effectful compound index and parent-observing argument')


def main():
    modes = ownership_modes('default', 'conservative', 'scope-drops', 'reuse-slots')
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        audit = build_runtime(cache.cc, root / 'audit.o', '-DSIRIUS_ARC_AUDIT')
        source, generated = root / 'input.sirius', root / 'output.c'
        binary = executable_path(root / 'program')
        source.write_text(PROGRAM, encoding='utf-8')
        for mode in modes:
            r = run([compiler, *([mode] if mode else []), source, generated])
            assert r.returncode == 0, (mode, r)
            compile_rewrite_c(cache.cc, generated, binary, audit)
            r = run([binary])
            assert (r.returncode, normalize_newlines(r.stdout), r.stderr) == (0, EXPECTED, b''), (mode, r)
        print('PASS compound dot calls: selected modes, evaluated-once paths, calls and CoW')
        for name, program, diagnostic in INVALID:
            source.write_text(program, encoding='utf-8')
            r = run([compiler, source, generated])
            assert r.returncode == 1 and diagnostic in r.stderr, (name, r)
        print(f'PASS {len(INVALID)} invalid compound dot calls')
        source.write_text('''def bad_index() -> i64
	print(71)
	return 2
def argument() -> i64
	print(72)
	return 2
def main() -> i64
	var a = [[1]]
	a[!bad_index()] .= append(argument())
	return 0
''', encoding='utf-8')
        r = run([compiler, source, generated])
        assert r.returncode == 0, r
        compile_rewrite_c(cache.cc, generated, binary, audit)
        r = run([binary])
        assert r.returncode != 0 and b'index out of bounds' in r.stderr, r
        assert normalize_newlines(r.stdout) == b'71\n', r
        print('PASS checked target bounds trap')
        modules = root / 'modules'
        modules.mkdir()
        (modules / 'Main.sirius').write_text(GENERIC, encoding='utf-8')
        (modules / 'Utility.sirius').write_text('export def number() -> i64\n\treturn 3\n', encoding='utf-8')
        r = run([compiler, '--compile-modules', modules, 'Main', generated])
        assert r.returncode == 0, r
        compile_rewrite_c(cache.cc, generated, binary, audit)
        r = run([binary])
        assert (r.returncode, normalize_newlines(r.stdout), r.stderr) == (0, b'10\n14\n10\n3\n20\n11\n', b''), r
        print('PASS generic and structural extension-call specialization')
        growth_profiles(cache, compiler, root, source, generated, binary, audit, modes)


if __name__ == '__main__':
    main()
