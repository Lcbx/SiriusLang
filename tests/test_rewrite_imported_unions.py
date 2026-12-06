#!/usr/bin/env python3
"""Qualified imported enum/union constructors and matches, native ARC/visibility."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command
from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C


def run(*args):
    return run_command([str(arg) for arg in args], capture_output=True, timeout=90)


def indent_source(source):
    lines = []
    for line in source.splitlines():
        spaces = len(line) - len(line.lstrip(' '))
        assert spaces % 4 == 0
        lines.append('\t' * (spaces // 4) + line[spaces:])
    return '\n'.join(lines) + '\n'


VALID = [
    ({'Lib': '''export enum State
    Start
    Wait
    Done
export rec A(z: i64, a: string)
export rec B(n: i64, words: string)
export let Value = A | B
export def make(flag: bool) -> Value
    if flag
        return A(7, "first")
    return B(8, "second")
''', 'Bridge': '''import Lib alias L
export def display(value) -> i64
    match value
        (L.A | L.Value.B)(n, text)
            print(text)
            return n
''', 'Main': '''import Lib alias L
import Lib alias M
import Bridge alias B
def main() -> i64
    match L.Start()
        L.Start | M.Wait
            print(1)
        L.State.Done
            print(2)
    match M.Done()
        L.Start
            print(3)
        L.Wait | M.Done
            print(4)
    print(B.display(L.make(true)))
    print(B.display(L.make(false)))
    match L.make(false)
        L.A
            print(5)
        M.B(n, text)
            print(n)
            print(text)
    return 0
'''}, b'1\n4\nfirst\n7\nsecond\n8\n8\nsecond\n'),
    ({'Lib': '''export rec A(z: Array[string], a: i64)
export rec B(words: Array[string], n: i64)
export let Value = A | B
export def make(words: Array[string]) -> Value
    return B(words, 9)
''', 'Main': '''import Lib alias L
rec A(a: i64, z: Array[string])
def main() -> i64
    var words = ["original"]
    let value = L.make(words)
    words[!0] = "changed"
    match value
        (L.A | L.B)(snapshot, number)
            print(snapshot[!0])
            print(number)
    print(words[!0])
    return 0
'''}, b'original\n9\nchanged\n'),
    ({'Colors': '''export enum Color
    Red
    Blue
export def make() -> Color
    return Blue()
''', 'Other': '''export enum OtherColor
    Blue
    Red
''', 'Bridge': '''import Colors alias C
export def choose(unused) -> C.Color
    return C.Blue()
''', 'Main': '''import Colors alias C
import Colors alias D
import Other alias O
import Bridge alias B
enum Local
    Red
    Blue
def main() -> i64
    let blue: Local = C.Blue()
    print(Local.index(blue))
    print(C.Color.index(D.Red()))
    print(O.OtherColor.index(O.Blue()))
    print(C.Color.index(C.make()))
    print(C.Color.index(B.choose(5)))
    print(Local.index(Red()))
    return 0
'''}, b'1\n0\n0\n1\n1\n0\n'),
    ({'Lib': '''enum Hidden
    A
    Secret
export enum Visible
    A
    B
export enum Other
    B
    C
''', 'Main': '''import Lib alias L
def main() -> i64
    print(L.Visible.index(L.A()))
    print(L.Visible.index(L.Visible.B()))
    print(L.Other.index(L.Other.B()))
    return 0
'''}, b'0\n1\n0\n'),
    ({'Colors': '''export enum Color
    Red
    Blue
export let LIMIT = 7
''',
      'Main': '''import Colors alias C
import Colors alias D
rec Box(Red: C.Color)
def main() -> i64
    print(C.Color.index(D.Blue))
    print(C.LIMIT)
    let C = Box(D.Color.Blue())
    print(D.Color.index(C.Red))
    return 0
'''}, b'1\n7\n1\n'),
    ({'Colors': '''export enum Color
    Red
    Blue
export def blue() -> Color
    return Color.Blue()
''',
      'Main': '''import Colors alias C
def main() -> i64
    let red: C.Color = C.Color.Red()
    print(C.Color.index(red))
    print(C.Color.index(C.Color.Blue()))
    print(C.Color.index(Red))
    print(C.Color.index(C.Blue))
    print(C.Color.index(C.Red))
    match C.blue()
        C.Color.Red
            print(90)
        C.Color.Blue
            print(91)
    return 0
'''}, b'0\n1\n0\n1\n0\n91\n'),
    ({'Values': '''export rec A(code: i64, message: string)
export rec B(number: i64, text: string)
export let Value = A | B
export def make() -> Value
    return Value.B(B(4, "from library"))
''',
      'Main': '''import Values alias V
def main() -> i64
    let a: V.Value = V.Value.A(V.A(3, "from main"))
    let b = V.make()
    print(V.Value.index(a))
    print(V.Value.index(b))
    print(V.Value.index(V.B(8, "direct")))
    print(V.Value.index(V.B))
    print(V.Value.index(V.A))
    match a
        (V.Value.A | V.Value.B)(count, message)
            print(count)
            print(message)
    match b
        V.Value.A(count, message)
            print(count)
        V.Value.B(count, message)
            print(count)
            print(message)
    return 0
'''}, b'0\n1\n1\n1\n0\n3\nfrom main\n4\nfrom library\n'),
    ({'Hidden': '''rec PrivateA(count: i64, words: Array[string])
rec PrivateB(index: i64, names: Array[string])
export let Payload = PrivateA | PrivateB
export def make(values: Array[string]) -> Payload
    return Payload.PrivateB(PrivateB(7, values))
''',
      'Main': '''import Hidden alias H
def main() -> i64
    var words = ["old"]
    let value = H.make(words)
    words[!0] = "new"
    match value
        (H.Payload.PrivateA | H.Payload.PrivateB)(n, snapshot)
            print(n)
            print(snapshot[!0])
    return 0
'''}, b'7\nold\n'),
    ({'Base': '''export enum Status
    Ready
    Busy
export rec Ok(value: i64)
export rec Error(text: string)
export let Result = Ok | Error
export def status() -> Status
    return Busy()
export def result() -> Result
    return Error("bad")
''',
      'Mid': '''import Base alias B
export def fetch() -> B.Result
    return B.result()
export def state() -> B.Status
    return B.Status.Ready()
''',
      'Main': '''import Mid alias M
import Base alias B
def main() -> i64
    print(B.Status.index(M.state()))
    match M.fetch()
        B.Result.Ok(value)
            print(value)
        B.Result.Error(text)
            print(text)
    return 0
'''}, b'0\nbad\n'),
    ({'Colors': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Colors alias C
enum Copy
    Red
    Blue
def main() -> i64
    let x: Copy = C.Color.Red()
    match x
        C.Color.Red
            print(1)
        C.Color.Blue
            print(2)
    return 0
'''}, b'1\n'),
    ({'Lib': '''export enum Status
    get
    Other
''', 'Main': '''import Lib alias M
rec Box(Type: string)
def main() -> i64
    let tag = M.Status.get()
    print(M.Status.index(tag))
    let M = Box("abc")
    print(M.Type.slice(0, 2))
    return 0
'''}, b'0\nab\n'),
]

INVALID = [
    ({'Lib': 'enum Hidden\n    A\n    B\nexport def make() -> Hidden\n    return A()\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.make()\n        L.A | L.B\n            print(1)\n    return 0\n'}, b'unknown or ambiguous match enum label: L.A'),
    ({'Lib': 'export enum First\n    A\n    B\nexport enum Second\n    A\n    C\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.First.A()\n        L.A | L.B\n            print(1)\n    return 0\n'}, b'unknown or ambiguous match enum label: L.A'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Other': 'export enum First\n    B\n    A\n',
      'Main': 'import Lib alias L\nimport Other alias O\ndef main() -> i64\n    match L.A()\n        O.A | L.B\n            print(1)\n    return 0\n'}, b'match qualifier type mismatch: O.A'),
    ({'Lib': 'export enum First\n    A\n    B\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.A()\n        L.A(x)\n            print(x)\n        L.B\n            print(2)\n    return 0\n'}, b'enum match cannot bind fields'),
    ({'Lib': 'export enum First\n    A\n    B\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.A()\n        L.A | L.First.A\n            print(1)\n        L.B\n            print(2)\n    return 0\n'}, b'duplicate match alternative'),
    ({'Lib': 'export enum First\n    A\n    B\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.A()\n        L.A\n            print(1)\n    return 0\n'}, b'non-exhaustive match'),
    ({'Lib': 'rec A(n: i64)\nexport rec B(n: i64)\nexport let Value = A | B\nexport def make() -> Value\n    return A(1)\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.make()\n        L.A | L.B\n            print(1)\n    return 0\n'}, b'unknown or private match constructor: L.A'),
    ({'Lib': 'export rec A(n: i64)\nexport rec B(n: i64)\nexport let Value = A | B\nexport def make() -> Value\n    return A(1)\n', 'Other': 'export rec A(s: string)\n',
      'Main': 'import Lib alias L\nimport Other alias O\ndef main() -> i64\n    match L.make()\n        O.A | L.B\n            print(1)\n    return 0\n'}, b'match constructor payload type mismatch: O.A'),
    ({'Lib': 'export rec A(n: i64)\nexport rec B(s: string)\nexport let Value = A | B\nexport def make() -> Value\n    return A(1)\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.make()\n        (L.A | L.B)(x)\n            print(x)\n    return 0\n'}, b'grouped match binding types must agree'),
    ({'Lib': 'export rec A(n: i64)\nexport rec B(s: string)\nexport let Value = A | B\nexport def make() -> Value\n    return A(1)\n',
      'Main': 'import Lib alias L\ndef main() -> i64\n    match L.make()\n        L.A(x, y)\n            print(x)\n        L.B(s)\n            print(s)\n    return 0\n'}, b'match payload binding count mismatch'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Other': 'export enum First\n    B\n    A\n',
      'Main': 'import Lib alias L\nimport Other alias O\ndef main() -> i64\n    let x: L.First = O.A()\n    return 0\n'}, b'binding type mismatch'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Bridge': 'import Lib alias L\nexport def make() -> L.First\n    return L.A()\n',
      'Main': 'import Bridge alias B\ndef main() -> i64\n    let x = B.A()\n    return 0\n'}, b'unknown or ambiguous function/enum label: B.A'),
    ({'Lib': 'enum Hidden\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = L.A()\n    return 0\n'}, b'unknown or ambiguous function/enum label: L.A'),
    ({'Lib': 'export enum First\n    A\n    B\nexport enum Second\n    B\n    C\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = L.B()\n    return 0\n'}, b'unknown or ambiguous function/enum label: L.B'),
    ({'Lib': 'export enum First\n    A\n    B\nexport enum Second\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = L.A()\n    return 0\n'}, b'unknown or ambiguous function/enum label: L.A'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = L.A(5)\n    return 0\n'}, b'argument count mismatch: L.A'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = A()\n    return 0\n'}, b'unknown or ambiguous function/enum label: A'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x = L.Missing()\n    return 0\n'}, b'unknown or ambiguous function/enum label: L.Missing'),
    ({'Lib': 'export enum First\n    A\n    B\n', 'Main': 'import Lib alias L\ndef main() -> i64\n    let x: i64 = L.A()\n    return 0\n'}, b'binding type mismatch'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    return L.Color.index(L.Green)
'''}, b'unknown or private index label'),
    ({'Lib': '''enum Secret
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    return L.Secret.index(L.Red)
'''}, b'unknown or private index label'),
    ({'Lib': '''rec Hidden(x: i64)
export rec Other(x: i64)
export let Value = Hidden | Other
''',
      'Main': '''import Lib alias L
def main() -> i64
    return L.Value.index(L.Hidden)
'''}, b'unknown or private index label'),
    ({'Lib': '''export enum Color
    Red
    Blue
''', 'Other': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
import Other alias O
def main() -> i64
    return L.Color.index(O.Red)
'''}, b'unknown or private constant'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    return L.Red
'''}, b'unknown or private constant'),
    ({'Lib': '''export enum Color
    Red
    Blue
export let LIMIT = 7
''',
      'Main': '''import Lib alias L
def main() -> i64
    return L.Color.index(L.LIMIT + 1)
'''}, b'enum index requires matching'),
    ({'Lib': '''enum Secret
    Yes
    No
export enum Public
    Good
    Bad
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Secret.Yes()
    return 0
'''}, b'unknown enum: L.Secret'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Color.Green()
    return 0
'''}, b'unknown enum label'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    match L.Color.Red()
        L.Color.Red
            print(1)
        L.Color.Green
            print(2)
    return 0
'''}, b'unknown match alternative'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
enum Other
    Yes
    No
def main() -> i64
    match Other.Yes()
        L.Color.Red
            print(1)
        L.Color.Blue
            print(2)
    return 0
'''}, b'match qualifier type mismatch'),
    ({'Lib': '''export rec A(i: i64)
export rec B(s: string)
export let Value = A | B
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Value.A(L.A(7))
    match x
        L.Value.A(first, second)
            print(first)
        L.Value.B(s)
            print(s)
    return 0
'''}, b'match payload binding count mismatch'),
    ({'Lib': '''export rec A(i: i64)
export rec B(s: string)
export let Value = A | B
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Value.A(L.A(7))
    match x
        (L.Value.A | L.Value.B)(x)
            print(x)
    return 0
'''}, b'grouped match binding types must agree'),
    ({'Lib': '''export rec A(i: i64)
export rec B(s: string)
export let Value = A | B
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Value.A(L.A(7))
    match x
        L.Value.A
            print(1)
        A
            print(2)
        L.Value.B
            print(3)
    return 0
'''}, b'duplicate match alternative'),
    ({'Lib': '''export rec A(i: i64)
export rec B(s: string)
export let Value = A | B
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Value.B(L.A(7))
    return 0
'''}, b'union payload type mismatch'),
    ({'Lib': '''rec Private(i: i64)
export rec Other(s: string)
export let Value = Private | Other
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Private(7)
    return 0
'''}, b'unknown or ambiguous function'),
    ({'Lib': '''export enum Color
    Red
    Blue
''',
      'Main': '''import Lib alias L
def main() -> i64
    let x = L.Color.Nope(1)
    return 0
'''}, b'unknown union'),    ({'Lib': '''rec A(i: i64)
rec B(s: string)
let Hidden = A | B
export def choose() -> Hidden
    return A(1)
''',
      'Main': '''import Lib alias L
def main() -> i64
    match L.choose()
        L.Hidden.A(n)
            print(n)
        L.Hidden.B(s)
            print(s)
    return 0
'''}, b'unknown match qualifier: L.Hidden'),
    ({'Lib': '''export rec A(i: i64)
export rec B(s: string)
export let U = A | B
''',
      'Main': '''import Lib alias L
def main() -> i64
    match L.U.A(L.A(1))
        L.U.A(n)
            print(n)
    return 0
'''}, b'non-exhaustive match'),
]


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-imported-unions-v2', ENTRY, extra_modules=MODULES)
    runtime = RUNTIME_C
    with tempfile.TemporaryDirectory(prefix='rewrite-imported-unions-') as tmp:
        root = Path(tmp)
        generated = root / 'generated.c'
        for n, (sources, expected) in enumerate(VALID):
            for module_name, source in sources.items():
                (root / (module_name + '.sirius')).write_text(indent_source(source))
            output = run(compiler, '--compile-modules', root, 'Main', generated)
            assert output.returncode == 0, (n, output)
            original = generated.read_bytes()
            repeat = run(compiler, '--compile-modules', root, 'Main', generated)
            assert repeat.returncode == 0 and generated.read_bytes() == original, (n, repeat)
            binary = executable_path(root / f'valid-{n}')
            execute([cache.cc, *C_FLAGS, '-Wno-unused-function', '-DSIRIUS_ARC_AUDIT',
                '-I', str(RUNTIME), str(generated), str(runtime),
                *link_flags(cache.cc), '-o', str(binary)])
            result = run(binary)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, (n, result)
            generated.unlink()
        for n, (sources, expected) in enumerate(INVALID):
            for module_name, source in sources.items():
                (root / (module_name + '.sirius')).write_text(indent_source(source))
            if generated.exists():
                generated.unlink()
            result = run(compiler, '--compile-modules', root, 'Main', generated)
            assert result.returncode == 1 and expected in result.stderr and not generated.exists(), (n, result)
    print(f'PASS imported unions/enums: {len(VALID)} native ARC-audited, {len(INVALID)} invalid, deterministic C')


if __name__ == '__main__':
    main()
