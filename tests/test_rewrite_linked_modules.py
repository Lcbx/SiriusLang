#!/usr/bin/env python3
"""Cross-module exported calls/types, ownership, visibility and source diagnostics."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command
from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, SOURCE, RUNTIME, RUNTIME_C


def run(args):
    return run_command(args, capture_output=True, timeout=75)


def main() -> None:
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-linked-modules-v3', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-linked-') as tmp:
        root = Path(tmp)
        out = root / 'generated.c'
        runtime = RUNTIME_C
        cases = [
            ({
                'First': 'export def score(x: i64) -> i64\n\treturn x + 1\n',
                'Second': 'export def score(x: i64) -> i64\n\treturn x * 3\n',
                'Main': 'import First alias A\nimport Second alias B\ndef main() -> i64\n\tprint(A.score(8))\n\tprint(B.score(8))\n\treturn 0\n',
            }, b'9\n24\n'),
            ({
                'Leaf': 'export def decorate(x: string) -> string\n\treturn "<" + x + ">"\n',
                'Middle': 'import Leaf alias L\nexport def forward(x: string) -> string\n\treturn L.decorate(x)\n',
                'Main': 'import Middle alias M\nimport Leaf alias Z\ndef main() -> i64\n\tprint(M.forward("ok"))\n\tprint(Z.decorate("bye"))\n\treturn 0\n',
            }, b'<ok>\n<bye>\n'),
            ({
                'Types': 'export rec Label(text: string, id: i64)\nrec Private(value: i64)\nexport def make(s: string) -> Label\n\treturn Label(s, 9)\n',
                'Main': 'import Types alias T\ndef main() -> i64\n\tlet label: T.Label = T.make("hello")\n\tlet copy = T.Label(label.text, label.id + 1)\n\tprint(label.text)\n\tprint(copy.id)\n\tlet copies: Array[T.Label] = [copy, label]\n\tprint(len(copies))\n\treturn 0\n',
            }, b'hello\n10\n2\n'),
            ({
                'Empty': 'export rec Box(values: Array[string])\n',
                'Lib': 'import Empty alias E\nexport def make() -> E.Box\n\treturn E.Box(["a", "b"])\n',
                'Main': 'import Lib alias L\ndef main() -> i64\n\tlet b = L.make()\n\tvar values = b.values\n\tvalues = values.append("c")\n\tprint(len(b.values))\n\tprint(len(values))\n\treturn 0\n',
            }, b'2\n3\n'),
            ({
                'A': 'export rec Value(n: i64)\nexport def make() -> Value\n\treturn Value(9)\n',
                'B': 'export rec Value(n: i64)\nexport def read(v: Value) -> i64\n\treturn v.n + 1\n',
                'Main': 'import A alias Left\nimport B alias Right\ndef main() -> i64\n\tlet v: Left.Value = Left.Value(9)\n\tprint(Right.read(v))\n\tprint(Right.read(Left.make()))\n\treturn 0\n',
            }, b'10\n10\n'),
            ({
                'Types': 'rec A(value: i64)\nrec B(value: string)\nexport let U = A | B\nexport enum Color\n\tRed\n\tBlue\nexport def union() -> U\n\treturn B("word")\nexport def color() -> Color\n\treturn Blue()\n',
                'Main': 'import Types alias T\ndef main() -> i64\n\tlet x: T.U = T.union()\n\tlet y: T.Color = T.color()\n\tprint(x == T.union())\n\tprint(y == T.color())\n\treturn 0\n',
            }, b'true\ntrue\n'),
        ]
        cases += [
            ({
                'Numbers': 'let private = -5\nexport let ZERO = 0\nexport let VALUE = private\nexport let MIN = -9223372036854775808\nexport let MAX = 9223372036854775807\nexport def combine(x) -> i64\n\treturn x + private\n',
                'Middle': 'import Numbers alias N\nexport let COPY = N.VALUE\nexport def inferred()\n\treturn N.ZERO\n',
                'Main': 'import Numbers alias N\nimport Middle alias M\nlet VALUE = 100\nrec Box(VALUE: i64)\ndef main() -> i64\n\tprint(N.ZERO)\n\tprint(M.COPY)\n\tprint(N.MIN)\n\tprint(N.MAX)\n\tprint(M.inferred())\n\tprint(N.combine(9))\n\tprint(VALUE)\n\tif true\n\t\tlet VALUE = 13\n\t\tlet N = Box(27)\n\t\tprint(VALUE)\n\t\tprint(N.VALUE)\n\tprint(N.VALUE)\n\tprint(VALUE)\n\treturn 0\n',
            }, b'0\n-5\n-9223372036854775808\n9223372036854775807\n0\n4\n100\n13\n27\n-5\n100\n'),
        ]
        cases.append(({
            'Types': 'export rec Box(items: Array[string])\nexport def empty() -> Array[Box]\n\treturn []\nexport def count(items: Array[Box]) -> i64\n\treturn len(items)\nexport def generic(items: Array[string], other) -> i64\n\treturn len(items) + other\n',
            'Main': 'import Types alias T\ndef main() -> i64\n\tlet box = T.Box([])\n\tlet boxes: Array[T.Box] = []\n\tprint(len(box.items))\n\tprint(len(boxes))\n\tprint(len(T.empty()))\n\tprint(T.count([]))\n\tprint(T.generic([], 5))\n\treturn 0\n',
        }, b'0\n0\n0\n0\n5\n'))
        cases.append(({
            'Lib': 'export def clear(items) -> i64\n\tvar copy = items\n\tcopy = []\n\tprint(len(items))\n\treturn len(copy)\n',
            'Main': 'import Lib alias L\ndef main() -> i64\n\tprint(L.clear([1, 2]))\n\tprint(L.clear(["a"]))\n\treturn 0\n',
        }, b'2\n0\n1\n0\n'))
        # Ordinary-only environments are retired between generic modules.
        # Late specialization still sees private helpers and exported concrete
        # signatures from a retired module, including inferred function values.
        cases.append(({
            'First': 'export def wrap(x)\n\treturn [x]\n',
            'Plain': 'import First alias F\ndef decorate(x: i64)\n\treturn x + 3\nexport def operation()\n\treturn decorate\nexport def value(x: i64)\n\treturn F.wrap(decorate(x))[!0]\n',
            'Last': 'import Plain alias P\ndef helper(x: i64)\n\treturn P.value(x)\nexport def late(x)\n\tlet f = P.operation()\n\treturn helper(f(x))\n',
            'Main': 'import First alias F\nimport Plain alias P\nimport Last alias L\ndef main() -> i64\n\tprint(F.wrap("ok")[!0])\n\tprint(F.wrap(9)[!0])\n\tprint(P.value(4))\n\tprint(L.late(5))\n\treturn 0\n',
        }, b'ok\n9\n7\n11\n'))
        # Bootstrap smoke: compile the real lexer with R1, using no CLI I/O.
        cases.append(({
            'lexer': (SOURCE / 'lexer.sirius').read_text(encoding='utf-8'),
            'Main': 'import lexer alias Lex\ndef main() -> i64\n\tfor token in Lex.tokenize("let x = 1\\n")\n\t\tprint(Lex.label(token.kind))\n\treturn 0\n',
        }, b'NAME\nNAME\nOP\nINT\nNEWLINE\nEOF\n'))
        for n, (sources, expected) in enumerate(cases):
            for name, source in sources.items():
                (root / f'{name}.sirius').write_text(source)
            result = run([str(compiler), '--compile-modules', str(root), 'Main', str(out)])
            assert result.returncode == 0, (n, result)
            original = out.read_bytes()
            second = run([str(compiler), '--compile-modules', str(root), 'Main', str(out)])
            assert second.returncode == 0 and original == out.read_bytes(), (n, second)
            binary = executable_path(root / f'case{n}')
            execute([cache.cc, *C_FLAGS, '-Wno-unused-function', '-DSIRIUS_ARC_AUDIT',
                '-I', str(RUNTIME), str(out), str(runtime),
                *link_flags(cache.cc), '-o', str(binary)])
            native = run([str(binary)])
            assert native.returncode == 0 and normalize_newlines(native.stdout) == expected and not native.stderr, (n, native)
            out.unlink()
        invalid = [
            ({'Lib': 'def hidden() -> i64\n\treturn 3\n',
              'Main': 'import Lib alias L\ndef main() -> i64\n\treturn L.hidden()\n'}, 'unknown or ambiguous function'),
            ({'Lib': 'export def show(x: string) -> i64\n\treturn len(x)\n',
              'Main': 'import Lib alias L\ndef main() -> i64\n\treturn L.show(1)\n'}, 'argument type mismatch'),
            ({'Lib': 'export def show(x: i64) -> i64\n\treturn x\n',
              'Main': 'import Lib alias L\ndef main() -> i64\n\treturn show(1)\n'}, 'unknown or ambiguous function'),
            ({'Lib': 'export rec Public(value: i64)\nrec Private(value: i64)\nexport def make() -> Private\n\treturn Private(1)\n',
              'Main': 'import Lib alias L\ndef main() -> i64\n\tlet x: L.Private = L.make()\n\treturn 0\n'}, 'unknown type'),
            ({'Lib': 'export def show() -> i64\n\treturn 1\n',
              'Main': 'import Lib alias L\ndef main() -> i64\n\treturn L.missing()\n'}, 'unknown or ambiguous function'),
            ({'Lib': 'export def show() -> i64\n\treturn 1\n',
              'Main': 'import Lib alias L\ndef worker() -> i64\n\treturn L.show()\n'}, 'missing main'),
            ({'Main': 'import Missing alias L\ndef main() -> i64\n\treturn 0\n'}, 'cannot read module'),
            ({'Other': 'import Main alias Main\n',
              'Main': 'import Other alias O\ndef main() -> i64\n\treturn 0\n'}, 'cyclic source import'),
        ]
        invalid += [
            ({'Main': 'def count(xs) -> i64\n\treturn len(xs)\ndef main() -> i64\n\treturn count([])\n'}, 'empty array literal requires an array context'),
            ({'Lib': 'let hidden = 3\n', 'Main': 'import Lib alias L\ndef main() -> i64\n\treturn L.hidden\n'}, 'unknown or private constant'),
            ({'Lib': 'export let VALUE = 3\n', 'Main': 'import Lib alias L\ndef main() -> i64\n\treturn VALUE\n'}, 'unknown name'),
            ({'Lib': 'let hidden = 3\n', 'Main': 'import Lib alias L\nlet X = L.hidden\ndef main() -> i64\n\treturn 0\n'}, 'unknown or nonconstant name'),
            ({'Main': 'let X = 1\nlet X = 2\ndef main() -> i64\n\treturn 0\n'}, 'duplicate declaration'),
            ({'Main': 'let X = 1\ndef main() -> i64\n\tX = 2\n\treturn 0\n'}, 'immutable binding'),
            ({'Main': 'let X = 9223372036854775808\ndef main() -> i64\n\treturn 0\n'}, 'integer constant out of range'),
            ({'Main': 'let X = -9223372036854775809\ndef main() -> i64\n\treturn 0\n'}, 'integer constant out of range'),
            ({'Main': 'let X = 1 + 2\ndef main() -> i64\n\treturn 0\n'}, 'unsupported module constant initializer'),
            ({'Main': 'let X = X\ndef main() -> i64\n\treturn 0\n'}, 'unknown or nonconstant name'),
            ({'Main': 'let X =\ndef main() -> i64\n\treturn 0\n'}, 'unsupported module constant initializer'),
            ({'Main': 'let X = -\ndef main() -> i64\n\treturn 0\n'}, 'unsupported module constant initializer'),
            ({'Main': 'let X = Lib.\ndef main() -> i64\n\treturn 0\n'}, 'constant name'),
            ({'Main': 'let X = 1\ndef main() -> i64\n\tlet b: bool = X\n\treturn 0\n'}, 'binding type mismatch'),
        ]
        for n, (sources, expected) in enumerate(invalid):
            for name, source in sources.items():
                (root / f'{name}.sirius').write_text(source)
            if out.exists():
                out.unlink()
            failure = run([str(compiler), '--compile-modules', str(root), 'Main', str(out)])
            assert failure.returncode == 1 and expected.encode() in failure.stderr and not out.exists(), (n, failure)
        # Single-file compilation evaluates the same subset.
        source = root / 'Single.sirius'
        source.write_text('let ZERO = 0\nlet COPY = ZERO\nlet LIMIT = 3\ndef main() -> i64\n\tvar sum = COPY\n\tfor i in 0..LIMIT\n\t\tsum += i\n\tprint(sum)\n\treturn 0\n')
        single = run([str(compiler), str(source), str(out)])
        assert single.returncode == 0, single
        binary = executable_path(root / 'single')
        execute([cache.cc, *C_FLAGS, '-Wno-unused-function', '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), str(out), str(runtime), *link_flags(cache.cc), '-o', str(binary)])
        native = run([str(binary)])
        assert native.returncode == 0 and normalize_newlines(native.stdout) == b'3\n' and not native.stderr, native
        out.unlink()
        # Legacy single-file compiler rejects imports; its contract is unchanged.
        (root / 'Main.sirius').write_text('import Lib alias L\ndef main() -> i64\n\treturn 0\n')
        single = run([str(compiler), str(root / 'Main.sirius'), str(out)])
        assert single.returncode == 1 and b'source imports require module linking' in single.stderr and not out.exists(), single
    print(f'PASS linked rewrite modules: {len(cases)} native ARC-audited cases; {len(invalid)} invalid; deterministic C')


if __name__ == '__main__':
    main()
