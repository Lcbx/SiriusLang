#!/usr/bin/env python3
"""Source-module generic specializations: identity, caching, privacy and ARC."""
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
    # Mixed calls in one body: preserve ordinary targets and instruction order,
    # cache repeated concrete calls, and discover a further template from relay.
    ({'Main': '''def ordinary(x: i64) -> i64
    return x + 1
def leaf(value) -> i64
    print(value)
    return 7
def relay(value) -> i64
    return leaf(value) + ordinary(2)
def main() -> i64
    print(ordinary(3))
    print(relay("text"))
    print(ordinary(4))
    print(relay(8))
    print(relay("again"))
    print(ordinary(5))
    return 0
'''}, b'4\ntext\n10\n5\n8\n10\nagain\n10\n6\n', 6),
    # Semantic requests use post-conversion argument types, not raw AST
    # types. Two distinct payloads share the same fixed union parameter.
    # The second nested call also has a contextual result conversion.
    ({'Main': '''rec N(value: i64)
rec S(text: string)
let U = N | S
def tag(ignored, value: U) -> i64
    return U.index(value)
def build(value) -> N
    return N(value)
def take(value: U) -> i64
    return U.index(value)
def main() -> i64
    print(tag(4, N(1)))
    print(tag(5, S("hello")))
    print(take(build(7)))
    return 0
'''}, b'0\n1\n0\n', 4),
    # Recursive requests refer to template declarations even when the
    # concrete selected signature is published to the lowerer.
    ({'Main': '''def even(value, n: i64) -> bool
    if n == 0
        return true
    return odd(value, n - 1)
def odd(value, n: i64) -> bool
    if n == 0
        return false
    return even(value, n - 1)
def main() -> i64
    print(even("managed", 4))
    print(odd("again", 5))
    return 0
'''}, b'true\ntrue\n', 3),
    # A template between ordinary definitions shifts some call IDs, but not
    # others. The recursive specialization also needs its own remapped ID.
    ({'Main': '''def before(x: i64) -> i64
    return x + 1
def repeat(value, n: i64) -> i64
    if n > 0
        return repeat(value, n - 1)
    return after(3)
def after(x: i64) -> i64
    return before(x) * 2
def main() -> i64
    print(before(4))
    print(after(5))
    print(repeat("text", 3))
    return 0
'''}, b'5\n12\n8\n', 4),
    ({'Main': '''def add_empty(rows) -> i64
    return len(rows.append([]))
def insert_empty(data) -> i64
    return len(data.insert(2, []))
def main() -> i64
    print(add_empty(Array[Array[i64]]()))
    print(add_empty(Array[Array[string]]()))
    print(insert_empty(Dict[i64, Array[bool]]()))
    print(insert_empty(Dict[i64, Array[string]]()))
    return 0
'''}, b'1\n1\n1\n1\n', 5),
    ({'Utility': '''export def echo(x) -> i64
    print(x)
    return 7
''', 'Main': '''import Utility alias U
def main() -> i64
    print(U.echo(42))
    print(U.echo("ok"))
    print(U.echo(true))
    print(U.echo(9))
    return 0
'''}, b'42\n7\nok\n7\ntrue\n7\n9\n7\n', 4),
    ({'Utility': '''export def size(values) -> i64
    return len(values)
''', 'Middle': '''import Utility alias U
export def relay(x) -> i64
    return U.size(x)
''', 'Main': '''import Middle alias M
def main() -> i64
    print(M.relay([3, 8, 13]))
    print(M.relay(["hi", "there"]))
    print(M.relay([9]))
    return 0
'''}, b'3\n2\n1\n', 5),
    ({'Utility': '''export def countdown(x, n: i64) -> i64
    if n > 0
        return countdown(x, n - 1)
    print(x)
    return 0
''', 'Main': '''import Utility alias U
def main() -> i64
    print(U.countdown("word", 5))
    print(U.countdown(10, 3))
    return 0
'''}, b'word\n0\n10\n0\n', 3),
    ({'Types': '''export rec Box(items: Array[string])
''', 'Utility': '''import Types alias T
export def read(value) -> i64
    print(value.items[!0])
    return len(value.items)
''', 'Main': '''import Types alias T
import Utility alias U
def main() -> i64
    var items = ["original"]
    let box = T.Box(items)
    items[!0] = "changed"
    print(U.read(box))
    print(U.read(box))
    return 0
'''}, b'original\n1\noriginal\n1\n', 2),
    ({'One': '''def secret(x: i64) -> i64
    return x + 100
export def do(x) -> i64
    return secret(2) + x
''', 'Two': '''def secret(x: i64) -> i64
    return x * 3
export def do(x) -> i64
    return secret(3) + x
''', 'Main': '''import One alias A
import Two alias B
def main() -> i64
    print(A.do(4))
    print(B.do(4))
    return 0
'''}, b'106\n13\n', 5),
    ({'Utility': '''export def unused(x) -> i64
    return x + 1
''', 'Main': '''import Utility alias U
def main() -> i64
    print(8)
    return 0
'''}, b'8\n', 1),
    ({'Utility': '''export def display(x, suffix: string) -> i64
    print(x)
    print(suffix)
    return 0
''', 'Main': '''import Utility alias U
def main() -> i64
    print(U.display("hello", "end"))
    print(U.display(true, "done"))
    return 0
'''}, b'hello\nend\n0\ntrue\ndone\n0\n', 3),
    # The selected body starts after another definition. All syntax links,
    # conversions and lifetime points retain their defining-module coordinates.
    ({'Main': '''rec Box(items: Array[string])
rec N(value: i64)
rec S(text: string)
let U = N | S
def prefix() -> i64
    return 2
def update(value, suffix: string) -> i64
    var box = value
    box.items = box.items.append("extra")
    box.items[!0] = box.items[!0] + ":" + suffix
    var total = 0
    for item in box.items
        print(item)
        total += len(item)
    let tag: U = N(total)
    return total + U.index(tag) + prefix()
def main() -> i64
    let original = Box(["old"])
    print(update(original, "new"))
    print(original.items[!0])
    return 0
'''}, b'old:new\nextra\n14\nold\n', 3),
]

INVALID = [
    ({'Utility': 'export def echo(x) -> i64\n    return 1\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.echo(1, 2)\n'}, 'argument count mismatch'),
    ({'Utility': 'export def echo(x, n: i64) -> i64\n    return n\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.echo("x", "wrong")\n'}, 'argument type mismatch'),
    ({'Utility': 'def hidden(x) -> i64\n    return 1\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.hidden(3)\n'}, 'unknown or ambiguous'),
    ({'Utility': 'export def add(x) -> i64\n    return x + 1\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.add("not an integer")\n'}, 'invalid addition operands'),
    ({'Utility': 'export def as_integer(x) -> i64\n    return x\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.as_integer("not an integer")\n'}, 'return type mismatch'),
    ({'Utility': 'export def broken(x) -> i64\n    return unknown_variable\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.broken(1)\n'}, 'unknown'),
    ({'Utility': 'export def broken(x) -> i64\n    return x\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.broken(true)\n'}, 'return type mismatch'),
    ({'Utility': 'export def add(x, offset: i64) -> i64\n    return x + offset\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.add("text", 3)\n'}, 'invalid addition operands'),
    ({'Utility': 'export def show(x) -> i64\n    return 4\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.other(10)\n'}, 'unknown or ambiguous'),
    ({'Utility': 'export def recurse(x) -> i64\n    return recurse([x])\n', 'Main': 'import Utility alias U\ndef main() -> i64\n    return U.recurse(1)\n'}, 'generic specialization limit'),
]


def run(*args):
    return run_command([str(item) for item in args], capture_output=True, timeout=100)


def main() -> None:
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-generics-v1', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-generic-') as temporary:
        directory = Path(temporary)
        generated = directory / 'program.c'
        runtime = directory / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        for number, (files, expected, count) in enumerate(VALID):
            for name, content in files.items():
                (directory / f'{name}.sirius').write_text(source(content))
            result = run(compiler, '--compile-modules', directory, 'Main', generated)
            assert result.returncode == 0, (number, result.stderr)
            contents = generated.read_bytes()
            result = run(compiler, '--compile-modules', directory, 'Main', generated)
            assert result.returncode == 0 and generated.read_bytes() == contents, (number, result.stderr)
            definitions = len(re.findall(rb'^static inline [^\n]* sf1_\d+_\d+_\d+_\d+\([^\n]*\) \{', contents, re.MULTILINE))
            assert definitions == count, (number, definitions, count)
            binary = executable_path(directory / f'valid_{number}')
            execute([cache.cc, *C_FLAGS, '-Wno-unused-function', '-DSIRIUS_ARC_AUDIT',
                     '-I', str(RUNTIME), str(generated), str(runtime),
                     *link_flags(cache.cc), '-o', str(binary)])
            executed = run(binary)
            assert executed.returncode == 0 and normalize_newlines(executed.stdout) == expected, (number, executed)
        for number, (files, fragment) in enumerate(INVALID):
            for name, content in files.items():
                (directory / f'{name}.sirius').write_text(source(content))
            result = run(compiler, '--compile-modules', directory, 'Main', generated)
            assert result.returncode == 1 and fragment.encode() in result.stderr, (number, result)
        standalone = directory / 'standalone.sirius'
        standalone.write_text(source('''def reuse(x) -> i64
    return 2
def main() -> i64
    return reuse(1)
'''))
        result = run(compiler, standalone, generated)
        assert result.returncode == 1 and b'generic functions require --compile-modules' in result.stderr, result
    print(f'PASS generic modules: {len(VALID)} ARC-audited native, {len(INVALID)} rejected, stable C and specialization counts')


if __name__ == '__main__':
    main()
