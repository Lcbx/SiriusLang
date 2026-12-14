#!/usr/bin/env python3
"""Exhaustive native match over labeled unions and enums, with ARC auditing."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command, build_runtime
from build_support import BuildCache, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES as REWRITE_MODULES, compile_rewrite_c

MODULES = REWRITE_MODULES

VALID = [
    ('same-shaped alternatives, all branches return', '''rec Meters(value: i64)
rec Feet(value: i64)
let Distance = Meters | Feet
def convert(value: Distance) -> i64
    match value
        Meters(n)
            return n
        Feet(n)
            return n * 2
def main() -> i64
    print(convert(Distance.Meters(Meters(3))))
    print(convert(Distance.Feet(Feet(4))))
    return 0
''', b'3\n8\n'),
    ('constructor order maps to canonical field order', '''rec Right(text: string, index: i64)
rec Left(index: i64)
let Either = Right | Left
def display(value: Either) -> i64
    match value
        Right(text, index)
            print(text)
            return index
        Left(index)
            return index

def main() -> i64
    print(display(Either.Right(Right("hello", 15))))
    return 0
''', b'hello\n15\n'),
    ('managed payloads preserve CoW snapshots', '''rec Names(values: Array[string])
rec Note(text: string)
let Update = Names | Note
def main() -> i64
    var names = ["before"]
    let before = Update.Names(Names(names))
    let text = Update.Note(Note("message"))
    names[!0] = "after"
    match before
        Names(values)
            print(values[!0])
        Note(value)
            print(value)
    match text
        Names(values)
            print(values[!0])
        Note(value)
            print(value)
    return 0
''', b'before\nmessage\n'),
    ('enum cases with no binding', '''enum State
    Ready
    Stopped
    Busy
def status(state: State) -> i64
    match state
        Ready
            return 1
        Stopped
            return 2
        Busy
            return 3
def main() -> i64
    print(status(State.Ready()))
    print(status(State.Busy()))
    return 0
''', b'1\n3\n'),
    ('bare tag ignores managed payload and arms can shadow local names', '''rec StringVal(text: string)
rec Number(value: i64)
let Value = StringVal | Number
def main() -> i64
    let text = "outer"
    let value = Value.StringVal(StringVal("inner"))
    match value
        StringVal
            let text = "shadow"
            print(text)
        Number(i)
            print(i)
    print(text)
    return 0
''', b'shadow\nouter\n'),
    ('nested matches on separate subjects', '''rec A(x: i64)
rec B(y: string)
let U = A | B
def main() -> i64
    let outer = U.A(A(4))
    let inner = U.B(B("ok"))
    match outer
        A(x)
            match inner
                A(y)
                    print(y)
                B(y)
                    print(y)
            print(x)
        B(z)
            print(z)
    return 0
''', b'ok\n4\n'),
    ('break and continue inside match arm', '''rec Number(n: i64)
rec Label(s: string)
let Value = Number | Label
def main() -> i64
    var total = 0
    for i in 0..5
        let value = Value.Number(Number(i))
        match value
            Number(n)
                if n == 2
                    continue
                if n == 4
                    break
                total += n
            Label(s)
                print(s)
    print(total)
    return 0
''', b'4\n'),
    ('single evaluation of discriminant', '''rec A(x: i64)
rec B(y: i64)
let U = A | B
def make() -> U
    print(77)
    return U.B(B(19))
def main() -> i64
    match make()
        A(x)
            print(x)
        B(y)
            print(y)
    return 0
''', b'77\n19\n'),
    ('optional field and dictionary snapshot through binder', '''rec Left(a: Optional[string], values: Dict[string, string])
rec Right(n: i64)
let U = Left | Right
def main() -> i64
    let stored = Dict[string, string]().insert("x", "original")
    let variant = U.Left(Left(string?("value"), stored))
    var changed = stored
    changed = changed.insert("x", "new")
    match variant
        Left(a, values)
            print(a!)
            print(values[!"x"])
        Right(n)
            print(n)
    return 0
''', b'value\noriginal\n'),
    ('tag-only alternatives with heterogeneous payloads', '''rec Ok(code: i64)
rec Text(text: string)
rec Data(values: Array[i64])
let Result = Ok | Text | Data
def classify(value: Result) -> i64
    match value
        Ok | Data
            return 10
        Text
            return 20
def main() -> i64
    print(classify(Result.Ok(Ok(3))))
    print(classify(Result.Text(Text("message"))))
    print(classify(Result.Data(Data([1, 2]))))
    return 0
''', b'10\n20\n10\n'),
    ('shared binders follow each constructors declared field order', '''rec First(z: i64, a: string)
rec Second(a: i64, z: string)
let Layout = First | Second
def show(value: Layout) -> i64
    match value
        (First | Second)(code, msg)
            print(msg)
            return code
def main() -> i64
    print(show(Layout.First(First(3, "one"))))
    print(show(Layout.Second(Second(4, "two"))))
    return 0
''', b'one\n3\ntwo\n4\n'),
    ('managed grouped binders preserve snapshots and nested matching', '''rec First(values: Array[string], text: string)
rec Second(text: Array[string], values: string)
rec Other(note: string)
let Value = First | Second | Other
def show(item: Value) -> i64
    match item
        (First | Second)(words, label)
            var copy = words
            copy[!0] = "changed"
            print(words[!0])
            print(copy[!0])
            match item
                First | Second
                    print(label)
                Other
                    print("unexpected")
            return len(words)
        Other(text)
            print(text)
            return 0
def main() -> i64
    print(show(Value.First(First(["before"], "left"))))
    print(show(Value.Second(Second(["right"], "right label"))))
    return 0
''', b'before\nchanged\nleft\n1\nright\nchanged\nright label\n1\n'),
    ('grouped enum patterns and single parenthesized patterns', '''enum Color
    Red
    Green
    Blue
def classify(color: Color) -> i64
    match color
        (Red | Green)()
            return 1
        (Blue)
            return 2
def main() -> i64
    print(classify(Color.Red()))
    print(classify(Color.Green()))
    print(classify(Color.Blue()))
    return 0
''', b'1\n1\n2\n'),
    ('single evaluation with grouped branch and shared field', '''rec A(value: i64)
rec B(value: i64)
rec C(value: i64)
let U = A | B | C
def make() -> U
    print(9)
    return U.B(B(5))
def main() -> i64
    match make()
        (A | B)(value)
            print(value)
        C(value)
            print(value * 2)
    return 0
''', b'9\n5\n'),
    ('grouped arms nested in a loop with break', '''rec One(value: i64)
rec Two(value: i64)
rec Other(value: i64)
let U = One | Two | Other
def main() -> i64
    var total = 0
    for i in 0..5
        let value = U.Two(Two(i))
        match value
            (One | Two)(n)
                if n == 4
                    break
                total += n
            Other(n)
                total += n
    print(total)
    return 0
''', b'6\n'),

    ('qualified enum labels and mixed groups', '''enum Color
    Red
    Blue
    Green
def classify(color: Color) -> i64
    match color
        Color.Red | Blue
            return 1
        Color.Green
            return 2
def main() -> i64
    print(classify(Color.Red()))
    print(classify(Color.Blue()))
    print(classify(Color.Green()))
    return 0
''', b'1\n1\n2\n'),
    ('qualified union labels with shared positional binders', '''rec First(z: i64, a: string)
rec Second(a: i64, z: string)
let Choice = First | Second
def show(item: Choice) -> i64
    match item
        (Choice.First | Choice.Second)(code, text)
            print(text)
            return code
def main() -> i64
    print(show(Choice.First(First(7, "first"))))
    print(show(Choice.Second(Second(8, "second"))))
    return 0
''', b'first\n7\nsecond\n8\n'),
    ('qualified union with managed CoW snapshot', '''rec Strings(words: Array[string])
rec Other(text: string)
let Item = Strings | Other
def main() -> i64
    var names = ["initial"]
    let value = Item.Strings(Strings(names))
    names[!0] = "modified"
    match value
        Item.Strings(words)
            print(words[!0])
        Item.Other(text)
            print(text)
    return 0
''', b'initial\n'),
    ('compatible structural enum qualifiers', '''enum First
    A
    B
enum Second
    A
    B
def main() -> i64
    let x = Second.B()
    match x
        First.A
            print(1)
        First.B
            print(2)
    return 0
''', b'2\n'),
    ('mixed qualified grouped enum and nested union match', '''enum Status
    Ready
    Stopped
rec Number(n: i64)
rec Message(s: string)
let Value = Number | Message
def main() -> i64
    let state = Status.Ready()
    let value = Value.Message(Message("hello"))
    match state
        (Status.Ready | Status.Stopped)()
            match value
                Value.Number(n)
                    print(n)
                Value.Message(s)
                    print(s)
    return 0
''', b'hello\n'),
]

INVALID = [
    ('nonexhaustive union', '''rec A(n: i64)
rec B(n: i64)
let U = A | B
def main() -> i64
    let value = U.A(A(1))
    match value
        A(n)
            print(n)
    return 0
''', b'non-exhaustive match'),
    ('duplicate union label', '''rec A(n: i64)
rec B(n: i64)
let U = A | B
def main() -> i64
    let v = U.A(A(1))
    match v
        A
            print(1)
        B
            print(2)
        A
            print(3)
    return 0
''', b'duplicate match alternative'),
    ('unknown label for union', '''rec A(n: i64)
rec B(n: i64)
let U = A | B
def main() -> i64
    let v = U.A(A(1))
    match v
        A
            print(1)
        Missing
            print(2)
    return 0
''', b'unknown match alternative'),
    ('scalar subject', '''def main() -> i64
    match 3
        A
            return 0
''', b'match requires enum or labeled union'),
    ('wrong union binding arity', '''rec A(n: i64, value: string)
rec B()
let U = A | B
def main() -> i64
    let v = U.A(A(1, "x"))
    match v
        A(n)
            print(n)
        B
            print(0)
    return 0
''', b'match payload binding count mismatch'),
    ('enum field binding', '''enum C
    Red
    Blue
def main() -> i64
    match C.Red()
        Red(x)
            print(x)
        Blue
            print(0)
    return 0
''', b'enum match cannot bind fields'),
    ('duplicate binder', '''rec A(x: i64, y: i64)
rec B()
let U = A | B
def main() -> i64
    match U.A(A(1, 2))
        A(x, x)
            print(x)
        B
            print(0)
    return 0
''', b'duplicate match binding'),
    ('binder cannot escape arm', '''rec A(x: i64)
rec B()
let U = A | B
def main() -> i64
    match U.A(A(1))
        A(x)
            print(x)
        B
            print(0)
    print(x)
    return 0
''', b'unknown name'),
    ('binder is immutable', '''rec A(x: i64)
rec B()
let U = A | B
def main() -> i64
    match U.A(A(1))
        A(x)
            x = 3
        B
            print(0)
    return 0
''', b'cannot assign to immutable binding'),
    ('nonexhaustive enum', '''enum C
    Red
    Blue
def main() -> i64
    match C.Red()
        Red
            print(1)
    return 0
''', b'non-exhaustive match'),
    ('duplicate tags within group', '''enum Color
    Red
    Green
def main() -> i64
    match Color.Red()
        Red | Red
            print(1)
        Green
            print(2)
    return 0
''', b'duplicate match alternative'),
    ('duplicate tags across groups', '''rec A()
rec B()
rec C()
let U = A | B | C
def main() -> i64
    match U.A(A())
        A | B
            print(1)
        B | C
            print(2)
    return 0
''', b'duplicate match alternative'),
    ('nonexhaustive grouped tags', '''enum C
    A
    B
    C
def main() -> i64
    match C.A()
        A | B
            print(0)
    return 0
''', b'non-exhaustive match'),
    ('unknown tag in group', '''enum C
    A
    B
def main() -> i64
    match C.A()
        A | Missing
            print(1)
        B
            print(2)
    return 0
''', b'unknown match alternative'),
    ('incompatible shared binder types', '''rec A(n: i64)
rec B(n: string)
let U = A | B
def main() -> i64
    match U.A(A(1))
        (A | B)(n)
            print(n)
    return 0
''', b'grouped match binding types must agree'),
    ('incompatible shared binder arity', '''rec A(a: i64)
rec B(a: i64, b: i64)
let U = A | B
def main() -> i64
    match U.A(A(1))
        (A | B)(x)
            print(x)
    return 0
''', b'match payload binding count mismatch'),
    ('duplicate grouped binder', '''rec A(a: i64, b: i64)
rec B(a: i64, b: i64)
let U = A | B
def main() -> i64
    match U.A(A(1, 2))
        (A | B)(x, x)
            print(x)
    return 0
''', b'duplicate match binding'),
    ('no grouped binder leaks into outer scope', '''rec A(a: i64)
rec B(a: i64)
let U = A | B
def main() -> i64
    match U.A(A(1))
        (A | B)(x)
            print(x)
    print(x)
    return 0
''', b'unknown name'),
    ('shared binders are immutable', '''rec A(a: i64)
rec B(a: i64)
let U = A | B
def main() -> i64
    match U.A(A(1))
        (A | B)(x)
            x = 2
    return 0
''', b'cannot assign to immutable binding'),
    ('grouped enum cannot bind payload', '''enum E
    A
    B
def main() -> i64
    match E.A()
        (A | B)(n)
            print(n)
    return 0
''', b'enum match cannot bind fields'),
    ('tag-only group cannot follow with unparenthesized binders', '''rec A(n: i64)
rec B(n: i64)
let U = A | B
def main() -> i64
    match U.A(A(1))
        A | B(n)
            print(n)
    return 0
''', b'grouped match bindings require parenthesized alternatives'),

    ('unknown match qualifier', '''enum Color
    Red
    Blue
def main() -> i64
    match Color.Red()
        Missing.Red
            print(1)
        Color.Blue
            print(2)
    return 0
''', b'unknown match qualifier'),
    ('mismatched enum qualifier', '''enum Color
    Red
    Blue
enum Size
    Big
    Small
def main() -> i64
    match Color.Red()
        Size.Big
            print(1)
        Color.Blue
            print(2)
    return 0
''', b'match qualifier type mismatch'),
    ('mismatched union qualifier', '''rec A()
rec B()
rec C()
let One = A | B
let Two = A | C
def main() -> i64
    match One.A(A())
        Two.A
            print(1)
        One.B
            print(2)
    return 0
''', b'match qualifier type mismatch'),
    ('non-union type qualifier', '''rec A()
rec B()
let Value = A | B
def main() -> i64
    match Value.A(A())
        A.A
            print(1)
        Value.B
            print(2)
    return 0
''', b'match qualifier type mismatch'),
    ('unknown qualified label', '''enum Color
    Red
    Blue
def main() -> i64
    match Color.Red()
        Color.Green
            print(1)
        Color.Blue
            print(2)
    return 0
''', b'unknown match alternative'),
    ('qualified and unqualified alternatives duplicate', '''enum Color
    Red
    Blue
def main() -> i64
    match Color.Red()
        Color.Red
            print(1)
        Red | Color.Blue
            print(2)
    return 0
''', b'duplicate match alternative'),
    ('malformed qualified tag', '''enum Color
    Red
    Blue
def main() -> i64
    match Color.Red()
        Color.
            print(1)
        Color.Blue
            print(2)
    return 0
''', b'expected match alternative after qualifier'),
    ('qualified enum with payload binding', '''enum Color
    Red
    Blue
def main() -> i64
    match Color.Red()
        Color.Red(x)
            print(x)
        Color.Blue
            print(2)
    return 0
''', b'enum match cannot bind fields'),
]


# Verify every declared tag, not only members: unsorted intervals, holes,
# boundary shifts (62/63/64), wide dense complements and wide sparse fallback.
# Exercise both the scalar enum and the inline union representation.
def membership_case(name, size, selected, *, union=False):
    labels = [f'T{i}' for i in range(size)]
    if union:
        declarations = ''.join(f'rec {label}(value: i64)\n' for label in labels)
        declarations += 'let Choice = ' + ' | '.join(labels) + '\n'
        constructor = lambda label: f'Choice.{label}({label}(0))'
    else:
        declarations = 'enum Choice\n' + ''.join(f'    {label}\n' for label in labels)
        constructor = lambda label: f'Choice.{label}()'
    other = [i for i in range(size) if i not in selected]
    group = lambda indices: ' | '.join(labels[i] for i in indices)
    program = declarations + ('def classify(value: Choice) -> i64\n'
        '    match value\n'
        f'        {group(selected)}\n'
        '            return 1\n'
        f'        {group(other)}\n'
        '            return 0\n'
        'def main() -> i64\n')
    program += ''.join(f'    print(classify({constructor(label)}))\n' for label in labels)
    program += '    return 0\n'
    expected = ''.join('1\n' if i in selected else '0\n' for i in range(size)).encode()
    return name, program, expected


VALID.extend([
    membership_case('unsorted nonzero contiguous tags', 10, [5, 2, 4, 3]),
    membership_case('bounded mask at bit 62', 68, [64, 2, 17, 63]),
    membership_case('wide sparse fallback at bit 63', 70, [64, 1, 21, 63]),
    membership_case('wide sparse fallback at bit 64', 70, [65, 1, 21, 64]),
    membership_case('wide dense complement', 72, [i for i in reversed(range(2, 70)) if i not in (3, 32, 64)]),
    membership_case('union payload tags with holes', 9, [8, 2, 6, 3], union=True),
])


# Subset patterns expand against the subject's own local tag numbering. A
# named binding explicitly constructs the subset, rather than changing the
# subject's static type or performing an implicit union conversion.
VALID.extend([
    ('subenum arms and narrowed values', """enum Royals
    King
    Queen
    Prince
    Princess
let Children = Royals.Princess | Royals.Prince
let Adults = Royals - Children
let RoyalPair = Royals.King | Royals.Prince
def classify(value: Royals) -> i64
    match value
        Children(child)
            return 10 + Children.index(child)
        Adults(adult)
            return Adults.index(adult)
def sibling(value: RoyalPair) -> i64
    match value
        Children(child)
            return 10 + Children.index(child)
        Adults(adult)
            return Adults.index(adult)
def main() -> i64
    for value in Royals.values()
        print(classify(value))
    print(sibling(RoyalPair.King()))
    print(sibling(RoyalPair.Prince()))
    match Royals.Princess()
        Children | Adults.King
            print(99)
        Adults.Queen
            print(0)
    return 0
""", b'0\n1\n10\n11\n0\n10\n99\n'),
    ('union subset binding retains exact payloads and snapshots', """rec Empty()
rec Message(text: string, values: Array[i64])
rec Error(code: i64)
let Result = Empty | Message | Error
let Selected = Result.Error | Result.Message
let Remaining = Result - Selected
def classify(value: Result) -> i64
    match value
        Selected(selected)
            print(Selected.index(selected))
            match selected
                Result.Message(text, values)
                    print(text)
                    var copy = values
                    copy[!0] = 77
                    print(copy[!0])
                    return values[!0]
                Selected.Error(code)
                    return code
        Remaining(empty)
            return Remaining.index(empty)
def main() -> i64
    let message = Result.Message(Message("payload", [5, 6]))
    print(classify(message))
    print(classify(Result.Error(Error(42))))
    print(classify(Result.Empty(Empty())))
    match message
        Selected
            print(99)
        Remaining
            print(0)
    return 0
""", b'0\npayload\n77\n5\n1\n42\n0\n99\n'),
    ('singleton managed union subset, alias recombination', """rec A(text: string)
rec B(text: string)
let Both = A | B
let Left = Both - Both.B
let Right = Both - Left
let Again = Right | Left
def classify(value: Again) -> i64
    match value
        Left(item)
            match item
                A(text)
                    print(text)
                    return len(Left)
        Right(item)
            match item
                B(text)
                    print(text)
                    return Right.index(item)
def main() -> i64
    print(classify(Again.A(A("left"))))
    print(classify(Again.B(B("right"))))
    return 0
""", b'left\n1\nright\n0\n'),
])

SUBSET_ENUM = """enum Parent
    A
    B
    C
let Pair = Parent.A | Parent.C
let Single = Parent - Pair
"""
INVALID.extend([
    ('subset overlap with individual tag', SUBSET_ENUM + """def main() -> i64
    match Parent.A()
        Pair
            return 1
        A | Single
            return 2
""", b'duplicate match alternative'),
    ('subset missing coverage', SUBSET_ENUM + """def main() -> i64
    match Parent.A()
        Pair
            return 1
""", b'non-exhaustive match'),
    ('disjoint sibling subsets', SUBSET_ENUM + """def main() -> i64
    match Pair.A()
        Single
            return 1
        Pair
            return 2
""", b'no alternatives in subject'),
    ('unrelated parents even with common labels', SUBSET_ENUM + """enum Other
    A
    C
    D
let OtherPair = Other.A | Other.C
def main() -> i64
    match Parent.A()
        OtherPair
            return 1
        B
            return 2
""", b'share an unambiguous canonical parent'),
    ('ambiguous structural subject parent', SUBSET_ENUM + """enum Other
    A
    C
    D
let OtherPair = Other.A | Other.C
def main() -> i64
    match Pair.A()
        Pair
            return 1
""", b'share an unambiguous canonical parent'),
    ('subset does not implicitly widen', SUBSET_ENUM + """def main() -> i64
    let value: Parent = Pair.A()
    return 0
""", b'type mismatch'),
    ('narrowing binder has one value, not payload fields', SUBSET_ENUM + """def main() -> i64
    match Parent.A()
        Pair(a, b)
            return 1
        Single
            return 2
""", b'one narrowed value binding'),
    ('qualifier excludes subject label', SUBSET_ENUM + """def main() -> i64
    match Parent.A()
        Pair.B
            return 1
        Pair
            return 2
""", b'unknown match alternative in qualifier'),
    ('union subset does not implicitly widen', """rec A(n: i64)
rec B(n: i64)
let Both = A | B
let Left = Both - Both.B
def main() -> i64
    let value: Both = Left.A(A(1))
    return 0
""", b'type mismatch'),
    ('unrelated union with shared payload type and labels', """rec A(n: i64)
rec B(n: i64)
rec C(n: i64)
let One = A | B
let Two = A | C
let Left = Two - Two.C
def main() -> i64
    match One.A(A(1))
        Left
            return 1
        B
            return 2
""", b'share an unambiguous canonical parent'),
])


def sirius(program):
    return '\n'.join('\t' * ((len(line) - len(line.lstrip(' '))) // 4) + line.lstrip(' ')
                     for line in program.splitlines()) + '\n'


def run(*items):
    return run_command([str(item) for item in items], capture_output=True, timeout=90)


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-match', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        source, c_file, binary = (root / name for name in ('test.sirius', 'generated.c', 'program'))
        for case, program, expected in VALID:
            source.write_text(sirius(program), encoding='utf-8')
            output = run(compiler, source, c_file)
            assert output.returncode == 0, (case, 'compile', output)
            compile_rewrite_c(cache.cc, c_file, binary, runtime)
            output = run(binary)
            assert output.returncode == 0 and normalize_newlines(output.stdout) == expected and not output.stderr, (case, output)
        print(f'PASS match native + ARC: {len(VALID)} cases', flush=True)
        for case, program, expected in INVALID:
            source.write_text(sirius(program), encoding='utf-8')
            output = run(compiler, source, c_file)
            assert output.returncode == 1 and expected in output.stderr, (case, output)
        print(f'PASS match invalid: {len(INVALID)} cases', flush=True)


if __name__ == '__main__':
    main()
