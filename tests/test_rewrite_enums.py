#!/usr/bin/env python3
"""Payload-free enum tags: type safety, declaration order, aggregates, and ARC."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import build_runtime, run_args as run
from build_support import BuildCache, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES as REWRITE_MODULES, DRIVERS, compile_rewrite_c

MODULES = REWRITE_MODULES




VALID = [
    ('bootstrap-portable enum construction', '''enum Kind
	Start
	Finish
rec Descriptor(kind: Kind, value: i64)
def choose(flag: bool) -> Descriptor
	var kind: Kind = Start()
	if flag
		let selected_kind: Kind = Finish()
		kind = selected_kind
	return Descriptor(kind, 7)
def main() -> i64
	print(Kind.index(Descriptor(Start(), 0).kind))
	print(Kind.index(choose(true).kind))
	print(Kind.index(choose(false).kind))
	return 0
''', b'0\n1\n0\n'),
    ('ordered indices and labels', '''enum Color
\tBlue
\tRed
\tGreen
def main() -> i64
\tlet red: Color = Red()
\tprint(Color.index(Blue))
\tprint(Color.index(red))
\tprint(Color.index(Color.Green()))
\tprint(Color.index(Red()))
\treturn 0
''', b'0\n1\n2\n1\n'),
    ('enum comparisons and returning function values', '''enum Color
\tRed
\tGreen
\tBlue
def choose(x: Color) -> Color
\tif x == Red()
\t\treturn Color.Blue()
\treturn x
def main() -> i64
\tlet x = choose(Color.Red())
\tprint(x == Color.Blue())
\tprint(x != Red())
\tprint(Color.index(x))
\treturn 0
''', b'true\ntrue\n2\n'),
    ('enum field array dictionary and optional ARC CoW', '''enum Color
\tRed
\tGreen
\tBlue
rec State(color: Color, names: Array[Color], selected: Optional[Color])
def main() -> i64
\tvar colors = [Color.Red(), Color.Blue()]
\tlet snapshot = colors
\tcolors[!0] = Color.Green()
\tlet state = State(colors[!0], colors, Color?(Color.Red()))
\tlet d = Dict[string, Color]().insert("first", state.color)
\tprint(Color.index(d[!"first"]))
\tprint(Color.index(snapshot[!0]))
\tprint(Color.index(state.names[!0]))
\tprint(Color.index(state.selected!))
\tprint(Color.index(colors[?9] or Color.Blue()))
\treturn 0
''', b'1\n0\n1\n0\n2\n'),
    ('same label sequence structural enum type', '''enum First
\tA
\tB
enum Second
\tA
\tB
def use(x: First) -> i64
\treturn First.index(x)
def main() -> i64
\tprint(use(Second.B()))
\treturn 0
''', b'1\n'),
    ('index prefers local values over label names', '''enum Color
\tRed
\tBlue
def main() -> i64
\tlet Red = Color.Blue()
\tprint(Color.index(Red))
\tprint(Color.index(Color.Red()))
\treturn 0
''', b'1\n0\n'),
    ('immutable array and dictionary snapshots', '''enum State
\tStart
\tFinish
def take(items: Array[State]) -> State
\treturn items[!0]
def main() -> i64
\tvar a = [State.Start()]
\tlet b = a
\ta = a.append(Finish())
\ta[!0] = Finish()
\tlet values = Dict[i64, State]().insert(2, take(b))
\tprint(State.index(values[?2] or Finish()))
\tprint(State.index(a[!0]))
\treturn 0
''', b'0\n1\n'),
    ('type cardinality and ordinary value shadowing', '''enum Color
	Blue
	Red
	Green
rec Success(value: i64)
rec Failure(message: string)
let Result = Success | Failure
def size() -> i64
	return len(Color) + len(Result)
def main() -> i64
	print(size())
	print(len((Color)))
	let Color = "hello"
	print(len(Color))
	let Result = [1, 2, 3, 4]
	print(len(Result))
	return 0
''', b'5\n3\n5\n4\n'),
    ('enum values order, iteration, typing and CoW', '''enum Color
	Blue
	Red
	Green
def values() -> Array[Color]
	return Color.values()
def main() -> i64
	var colors = values()
	let snapshot = colors
	colors[!0] = Color.Green()
	print(Color.index(colors[!0]))
	print(len(snapshot))
	for c in snapshot
		print(Color.index(c))
	for c in Color.values()
		print(Color.index(c))
	print(Color.index(Color.values()[!0]))
	return 0
''', b'2\n3\n0\n1\n2\n0\n1\n2\n0\n'),
    ('subenum sets, order, matching, singleton, structural identity and CoW', '''enum Royals
	King
	Queen
	Prince
	Princess
let Children = Royals.Princess | Royals.Prince | Royals.Prince
let Adults = Royals - Children
let KingOnly = Adults - Adults.Queen
let Combined = Children | Adults | KingOnly
let SameChildren = Combined.Prince | Children.Princess
rec Family(child: Children, adult: Adults)
def main() -> i64
	print(len(Children))
	print(Children.index(Prince))
	print(Children.index(Children.Princess()))
	print(Adults.index(Adults.Queen()))
	print(len(KingOnly))
	print(KingOnly.index(KingOnly.King()))
	let full: Royals = Combined.Queen()
	print(Royals.index(full))
	let family = Family(SameChildren.Prince(), Adults.King())
	match family.child
		Children.Prince
			print(7)
		Children.Princess
			print(8)
	match KingOnly.King()
		KingOnly.King
			print(9)
	var kids = Children.values()
	let snapshot = kids
	kids[!0] = Children.Princess()
	print(Children.index(snapshot[!0]))
	print(Children.index(kids[!0]))
	print(len(Children))
	print(Royals.index(Prince()))
	return 0
''', b'2\n0\n1\n1\n1\n0\n1\n7\n9\n0\n1\n2\n2\n'),
]

INVALID = [
    ('single label', 'enum Color\n\tRed\ndef main() -> i64\n\treturn 0\n', b'enum requires two distinct'),
    ('duplicate label', 'enum Color\n\tRed\n\tRed\ndef main() -> i64\n\treturn 0\n', b'enum requires two distinct'),
    ('reserved enum name', 'enum main\n\tRed\n\tBlue\ndef main() -> i64\n\treturn 0\n', b'duplicate or reserved enum'),
    ('duplicate enum name', 'enum Color\n\tRed\n\tBlue\nenum Color\n\tA\n\tB\ndef main() -> i64\n\treturn 0\n', b'duplicate or reserved enum'),
    ('unknown label', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Color.Green()\n\treturn 0\n', b'unknown enum label'),
    ('unknown enum', 'def main() -> i64\n\tlet x = Unknown.Red()\n\treturn 0\n', b'unknown enum'),
    ('constructor payload forbidden', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Red(1)\n\treturn 0\n', b'argument count mismatch'),
    ('qualified constructor payload forbidden', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Color.Red(1)\n\treturn 0\n', b'ERROR'),
    ('mismatched signature', 'enum Color\n\tRed\n\tBlue\ndef take(x: Color) -> i64\n\treturn 0\ndef main() -> i64\n\treturn take(1)\n', b'argument type mismatch'),
    ('wrong index source', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tprint(Color.index(1))\n\treturn 0\n', b'enum index requires matching'),
    ('wrong index label', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tprint(Color.index(Green))\n\treturn 0\n', b'unknown enum index label'),
    ('enum ordered comparison', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tprint(Red() < Blue())\n\treturn 0\n', b'invalid comparison'),
    ('different label order', 'enum Left\n\tA\n\tB\nenum Right\n\tB\n\tA\ndef take(x: Left) -> i64\n\treturn 0\ndef main() -> i64\n\treturn take(Right.A())\n', b'argument type mismatch'),
    ('not an integer', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\treturn Red()\n', b'return type mismatch'),
    ('not printable', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tprint(Red())\n\treturn 0\n', b'printing enum'),
    ('not convertible to string implicitly', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet text = str(Red())\n\treturn 0\n', b'str(enum)'),
    ('ambiguous bare label', 'enum One\n\tRed\n\tBlue\nenum Two\n\tRed\n\tGreen\ndef main() -> i64\n\tlet x = Red()\n\treturn 0\n', b'unknown or ambiguous'),
    ('duplicate label name function', 'enum Color\n\tRed\n\tBlue\ndef Red() -> i64\n\treturn 1\ndef main() -> i64\n\treturn Red()\n', b'function name conflicts with enum label'),
    ('record name clashes with label', 'enum Color\n\tRed\n\tBlue\nrec Red(value: i64)\ndef main() -> i64\n\treturn 0\n', b'record name conflicts with enum label'),
    ('misusing label as value', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Red\n\treturn 0\n', b'unknown name'),
    ('enum value is not a cardinality', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\treturn len(Color.Red())\n', b'len requires'),
    ('type name is not a value', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Color\n\treturn 0\n', b'unknown name'),
    ('record cardinality rejected', 'rec Point(x: i64)\ndef main() -> i64\n\treturn len(Point)\n', b'unknown name'),
    ('union values rejected', 'rec A(n: i64)\nrec B(s: string)\nlet Result = A | B\ndef main() -> i64\n\tlet x = Result.values()\n\treturn 0\n', b'unknown enum'),
    ('values with argument rejected', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet x = Color.values(1)\n\treturn 0\n', b'unknown union'),
    ('values reserved as enum label', 'enum Color\n\tvalues\n\tRed\ndef main() -> i64\n\treturn 0\n', b'reserved enum label'),
    ('shadowing enum with scalar is not type len', 'enum Color\n\tRed\n\tBlue\ndef main() -> i64\n\tlet Color = 12\n\treturn len(Color)\n', b'len requires'),
    ('subenum unknown label', 'enum Color\n\tRed\n\tBlue\nlet Bad = Color.Red | Color.Green\ndef main() -> i64\n\treturn 0\n', b'unknown enum set label'),
    ('subenum empty', 'enum Color\n\tRed\n\tBlue\nlet Bad = Color - Color\ndef main() -> i64\n\treturn 0\n', b'empty enum set'),
    ('subenum subtract missing', 'enum Color\n\tRed\n\tGreen\n\tBlue\nlet Pair = Color.Red | Color.Blue\nlet Bad = Pair - Color.Green\ndef main() -> i64\n\treturn 0\n', b'removes absent label'),
    ('subenum unrelated parents', 'enum Color\n\tRed\n\tBlue\nenum Other\n\tRed\n\tGreen\nlet Bad = Color.Red | Other.Green\ndef main() -> i64\n\treturn 0\n', b'share a canonical parent'),
    ('subenum out-of-set constructor', 'enum Color\n\tRed\n\tGreen\n\tBlue\nlet Pair = Color.Red | Color.Blue\ndef main() -> i64\n\tlet x = Pair.Green()\n\treturn 0\n', b'unknown enum label'),
    ('subenum coercion still disallowed', 'enum Color\n\tRed\n\tGreen\n\tBlue\nlet Pair = Color.Red | Color.Blue\ndef take(x: Color) -> i64\n\treturn 0\ndef main() -> i64\n\treturn take(Pair.Red())\n', b'argument type mismatch'),
    ('subenum cannot access excluded parent label', 'enum Color\n\tRed\n\tGreen\n\tBlue\nlet Pair = Color.Red | Color.Blue\nlet Bad = Pair.Green | Pair.Red\ndef main() -> i64\n\treturn 0\n', b'unknown enum set label'),
    ('subenum forward subset reference', 'enum Color\n\tRed\n\tGreen\n\tBlue\nlet Bad = Color - Later\nlet Later = Color.Red | Color.Blue\ndef main() -> i64\n\treturn 0\n', b'enum set operand'),
    ('structurally identical subsets retain distinct parents', 'enum First\n\tA\n\tB\n\tC\nenum Second\n\tA\n\tB\n\tD\nlet FirstPair = First.A | First.B\nlet SecondPair = Second.A | Second.B\nlet Bad = FirstPair | SecondPair\ndef main() -> i64\n\treturn 0\n', b'share a canonical parent'),
]


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver(
        'rewrite-enums', ENTRY, extra_modules=MODULES)
    verifier = cache.rewrite_driver('rewrite-enum-ir',
        DRIVERS / 'enum_ir_test_driver.sirius', extra_modules=MODULES)
    result = run(verifier)
    assert result.returncode == 0 and not result.stdout and not result.stderr, ('enum IR', result)
    print('PASS enum typed IR verification', flush=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        source, c_file, binary = (root / x for x in ('input.sirius', 'program.c', 'program'))
        for name, program, expected in VALID:
            source.write_text(program, encoding='utf-8')
            result = run(compiler, source, c_file)
            assert result.returncode == 0, (name, 'compile', result)
            compile_rewrite_c(cache.cc, c_file, binary, runtime)
            result = run(binary)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, (name, result)
        print(f'PASS enum native + ARC: {len(VALID)} cases', flush=True)
        for name, program, message in INVALID:
            source.write_text(program, encoding='utf-8')
            result = run(compiler, source, c_file)
            assert result.returncode == 1 and (message in result.stderr or message == b'ERROR' and b'ERROR' in result.stderr), (name, result)
        print(f'PASS enum invalid: {len(INVALID)} cases', flush=True)


if __name__ == '__main__':
    main()
