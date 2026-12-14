#!/usr/bin/env python3
"""Specialized whole-set patterns, compile-time set algebra and library narrowing."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES

# Defining modules intentionally cannot see the caller's enum or payload types.
UTILITY = '''import Std.Types alias N
export def forward[S, T](value: S)
	return N.narrow[S, T](value)
export def inferred_narrow[S, T](value: S)
	match value
		T(narrowed)
			return T?(narrowed)
		S-T
			return T?()
export def with_default[S, T](value: S, default: T) -> T
	match value
		T(narrowed)
			return narrowed
		S-T
			return default
export def member[S, T](value: S) -> bool
	match value
		T | T
			return true
		S-T
			return false
export def neither[S, A, B](value: S) -> bool
	match value
		A | B
			return false
		S-A-B
			return true
export def inferred[S](value: S) -> S
	match value
		S(whole)
			return whole
export def overlap[S, T](value: S) -> i64
	match value
		T
			return 1
		S
			return 2
export def missing[S, T](value: S) -> i64
	match value
		T
			return 1
'''
TYPES = '''export enum Royals
	King
	Queen
	Prince
	Princess
export let Children = Royals.Princess | Royals.Prince
export let Adults = Royals - Children
export let One = Children - Children.Prince
export let KingOnly = Adults - Adults.Queen
# The label T intentionally collides with the utility's type parameter.
export enum Letters
	T
	U
	V
export let UV = Letters.U | Letters.V
# Private payload records stay invisible to Std.Types.
rec Payload(text: string, values: Array[string])
rec Number(n: i64)
rec Empty()
export let Result = Empty | Number | Payload
export let Selected = Result.Payload | Result.Number
export let OnePayload = Selected - Selected.Number
export def make_payload(values: Array[string]) -> Result
	return Result.Payload(Payload("message", values))
export def make_number() -> Result
	return Result.Number(Number(42))
export def make_empty() -> Result
	return Result.Empty(Empty())
export def show(value: Selected) -> i64
	match value
		Selected.Payload(text, values)
			print(text)
			var copy = values
			copy[!0] = "changed"
			print(copy[!0])
			print(values[!0])
			return Selected.index(value)
		Selected.Number(n)
			return n
export def show_one(value: OnePayload) -> i64
	match value
		OnePayload.Payload(text, values)
			print(values[!0])
			return OnePayload.index(value)
'''
HEADER = '''import Std.Types alias N
import Utility alias U
import Domain alias D
'''
PROGRAM = '''def main() -> i64
	let child = N.narrow[D.Royals, D.Children](D.Royals.Princess())
	print(D.Children.index(child!))
	let adult = U.forward[D.Royals, D.Children](D.Royals.King())
	print(D.Children.index(adult or D.Children.Prince()))
	print(D.Adults.index(N.narrow[D.Royals, D.Adults](D.Royals.Queen())!))
	print(D.One.index(N.narrow[D.Children, D.One](D.Children.Princess())!))
	print(U.member[D.Royals, D.Children](D.Royals.Princess()))
	print(U.member[D.Royals, D.Children](D.Royals.Queen()))
	print(U.neither[D.Royals, D.Children, D.KingOnly](D.Royals.Queen()))
	print(U.neither[D.Royals, D.Children, D.KingOnly](D.Royals.Prince()))
	print(D.Letters.index(U.inferred(D.Letters.T())))
	print(D.UV.index(N.narrow[D.Letters, D.UV](D.Letters.V())!))
	print(D.Children.index(U.with_default(D.Royals.Princess(), D.Children.Prince())))
	print(D.Children.index(U.with_default(D.Royals.King(), D.Children.Prince())))
	var values = ["original"]
	let result = D.make_payload(values)
	let selected = U.forward[D.Result, D.Selected](result)
	values[!0] = "new"
	print(D.show(selected!))
	print(D.show(N.narrow[D.Result, D.Selected](D.make_number())!))
	let one = N.narrow[D.Selected, D.OnePayload](selected!)
	print(D.show_one(one!))
	let absent = N.narrow[D.Result, D.Selected](D.make_empty())
	print(D.show(absent or N.narrow[D.Result, D.Selected](D.make_number())!))
	print(U.member[D.Result, D.Selected](D.make_payload(values)))
	print(U.member[D.Result, D.Selected](D.make_empty()))
	return 0
'''
EXPECTED = b'1\n0\n1\n0\ntrue\nfalse\ntrue\nfalse\n0\n1\n1\n0\nmessage\nchanged\noriginal\n1\n42\noriginal\n0\n42\ntrue\nfalse\n'
INVALID = [
    ('N.narrow[D.Royals, D.Royals](D.Royals.King())', 'empty enum set'),
    ('N.narrow[D.Royals, D.Letters](D.Royals.King())', 'share an unambiguous canonical parent'),
    ('N.narrow[D.Royals, i64](D.Royals.King())', 'share an unambiguous canonical parent'),
    ('N.narrow[i64, D.Children](1)', 'share an unambiguous canonical parent'),
    ('N.narrow[D.Children, D.Royals](D.Children.Prince())', 'subtraction removes absent label'),
    ('N.narrow[D.Children, D.Adults](D.Children.Prince())', 'no alternatives in subject'),
    ('N.narrow[D.Result, D.Result](D.make_empty())', 'empty union set'),
    ('U.overlap[D.Royals, D.Children](D.Royals.King())', 'duplicate match alternative'),
    ('U.missing[D.Royals, D.Children](D.Royals.King())', 'non-exhaustive match'),
    ('U.neither[D.Royals, D.Children, D.Letters](D.Royals.King())', 'share a canonical parent'),
]


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='generic-match-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copyfile(ROOT/'stdlib/Std/Types.sirius', root/'Std/Types.sirius')
        (root/'Utility.sirius').write_text(UTILITY)
        (root/'Domain.sirius').write_text(TYPES)
        source, generated, binary = root/'Main.sirius', root/'out.c', executable_path(root/'native')
        def emit(*policy):
            generated.unlink(missing_ok=True)
            mode = '--compile-modules' + (policy[0][1:] if policy else '')
            return run_command([compiler, mode, root, 'Main', generated], capture_output=True, timeout=90)
        source.write_text(HEADER + PROGRAM)
        for policy in POLICIES:
            result = emit(*policy)
            assert result.returncode == 0, (policy, result)
            compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), (policy, result)
        assert emit().returncode == 0
        original = generated.read_bytes()
        assert emit().returncode == 0 and generated.read_bytes() == original
        for expression, diagnostic in INVALID:
            source.write_text(HEADER + 'def main() -> i64\n\tlet invalid = ' + expression + '\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and diagnostic.encode() in result.stderr and not generated.exists(), (expression, result)
        # A caller-visible structural collision cannot establish a unique parent.
        source.write_text(HEADER + '''enum Other
	Prince
	Princess
	OtherLabel
let OtherChildren = Other.Prince | Other.Princess
def main() -> i64
	let invalid = N.narrow[D.Royals, D.Children](D.Royals.King())
	return 0
''')
        result = emit()
        assert result.returncode == 1 and b'unambiguous canonical parent' in result.stderr, result
        # A result cached while checking an earlier module cannot bypass a
        # later graph-wide origin conflict during final instance checking.
        (root/'Earlier.sirius').write_text(HEADER + """export def first()
	return U.inferred_narrow[D.Royals, D.Children](D.Royals.Princess())
""")
        source.write_text("""import Earlier alias E
enum Other
	Prince
	Princess
	OtherLabel
let OtherChildren = Other.Prince | Other.Princess
def main() -> i64
	let invalid = E.first()
	return 0
""")
        result = emit()
        assert result.returncode == 1 and b'unambiguous canonical parent' in result.stderr, result
        # A similarly named union with a changed payload is not the same root.
        (root/'OtherDomain.sirius').write_text("""rec Empty()
rec Number(n: i64)
rec Payload(text: string, values: Array[i64])
let Result = Empty | Number | Payload
export let Selected = Result.Payload | Result.Number
""")
        source.write_text(HEADER + """import OtherDomain alias O
def main() -> i64
	let invalid = N.narrow[D.Result, O.Selected](D.make_empty())
	return 0
""")
        result = emit()
        assert result.returncode == 1 and b'unambiguous canonical parent' in result.stderr, result
        # No implicit widening, including across generic returns.
        source.write_text(HEADER + '''def widen[S, T](value: S) -> T
	return value
def main() -> i64
	let invalid = widen[D.Children, D.Royals](D.Children.Prince())
	return 0
''')
        result = emit()
        assert result.returncode == 1 and b'return type mismatch' in result.stderr, result
        # Concrete subtraction and qualified labels share the same set resolver.
        source.write_text(HEADER + '''def main() -> i64
	match D.Royals.King()
		D.Royals-D.Children-D.Royals.Queen
			return 0
		D.Children | D.Royals.Queen
			return 1
''')
        result = emit()
        assert result.returncode == 0, result
        compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        assert run_command([binary], capture_output=True).returncode == 0
        # Positive subsets preserve exhaustiveness across parent edits. In
        # contrast a complement is intentionally open to new alternatives.
        domain = """export enum State
	Start
	Waiting
	Done
export let Active = State.Start | State.Waiting
"""
        (root/'Evolution.sirius').write_text(domain)
        explicit = """import Evolution alias E
def classify(state: E.State) -> i64
	match state
		E.Active
			return 1
		E.State.Done
			return 0
def main() -> i64
	return classify(E.State.Done())
"""
        source.write_text(explicit)
        assert emit().returncode == 0
        (root/'Evolution.sirius').write_text(domain.replace('\tDone\n', '\tDone\n\tCancelled\n'))
        result = emit()
        assert result.returncode == 1 and b'non-exhaustive match' in result.stderr and not generated.exists(), result
        # The generic/set-algebra exception is a deliberate semantic choice,
        # not a change to the language's support for complementary patterns.
        source.write_text(explicit.replace('E.State.Done\n', 'E.State-E.Active\n'))
        assert emit().returncode == 0
    print('PASS generic match: library narrowing, inferred and explicit specialization, set algebra, private payloads, native ARC/CoW, diagnostics')


if __name__ == '__main__':
    main()
