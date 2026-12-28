#!/usr/bin/env python3
"""Named record patterns across native, audited ownership and MIR execution."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c
from test_support import build_runtime, run_args as run


VALID = [
    ('evaluate once and rename', '''
rec R(a: i64, b: string)
def make() -> R
    print(42)
    return R(7, "ok")
def main() -> i64
    let {first = .a, b,} = make()
    print(first)
    print(b)
    let {} = make()
    return 0
''', b'42\n7\nok\n42\n'),
    ('snapshots and shadowing', '''
rec R(values: Array[i64], label: string)
def main() -> i64
    var source = R([1, 2], "old")
    let {values, label} = source
    source.values[!0] = 9
    source.label = "new"
    print(values[!0])
    print(label)
    print(source.values[!0])
    if true
        let {label = .label} = source
        print(label)
    print(label)
    return 0
''', b'1\nold\n9\nnew\nold\n'),
    ('loops, soa and shadowing', '''
rec R(a: i64, b: string)
def main() -> i64
    let a = 100
    let rows = [R(1, "x"), R(2, "y")]
    for {a, text = .b} in rows
        print(a)
        print(text)
        if a == 1
            continue
        let a = 3
        print(a)
    print(a)
    var columns = SoA[R]()
    columns = columns.append(R(4, "z"))
    for {a, b} in columns
        print(a)
        print(b)
    for {} in rows
        print(8)
    return 0
''', b'1\nx\n2\ny\n3\n100\n4\nz\n8\n8\n'),
    ('source evaluation before binding', '''
rec R(x: i64, y: string)
def first(value: R) -> i64
    let {x} = value
    return x
def main() -> i64
    print(first(R(5, "unused")))
    return 0
''', b'5\n'),
    ('repeated selection and loop source', '''
rec R(x: string)
def rows() -> Array[R]
    print(7)
    return [R("a"), R("b")]
def main() -> i64
    let source = R("original")
    if true
        let {source = .x, other = .x} = source
        print(source)
        print(other)
    for {x} in rows()
        print(x)
        break
    return 0
''', b'original\noriginal\n7\na\n'),
]

INVALID = [
    ('nonrecord', 'def main() -> i64\n    let {} = 1\n    return 0\n', b'record destructuring requires a record'),
    ('missing field', 'def main() -> i64\n    let {x} = {y = 1}\n    return 0\n', b'unknown record field'),
    ('duplicate binding', 'def main() -> i64\n    let {x, x = .y} = {x = 1, y = 2}\n    return 0\n', b'duplicate binding'),
    ('duplicate loop binding', 'def main() -> i64\n    for {x, x = .y} in [{x = 1, y = 2}]\n        print(x)\n    return 0\n', b'duplicate binding'),
    ('immutable', 'def main() -> i64\n    let {x} = {x = 1}\n    x = 2\n    return 0\n', b'immutable binding'),
    ('loop immutable', 'def main() -> i64\n    for {x} in [{x = 1}]\n        x = 2\n    return 0\n', b'immutable binding'),
    ('empty nonrecord loop', 'def main() -> i64\n    for {} in [1]\n        print(1)\n    return 0\n', b'record destructuring requires a record'),
    ('range pattern', 'def main() -> i64\n    for {x} in 0..3\n        print(x)\n    return 0\n', b'record pattern requires a collection'),
    ('nested pattern', 'def main() -> i64\n    let {{x}} = {x = 1}\n    return 0\n', b'pattern binding'),
    ('var pattern', 'def main() -> i64\n    var {x} = {x = 1}\n    return 0\n', b'requires let'),
]


def sirius(source):
    return '\n'.join(line.replace('    ', '\t') if line.startswith('    ') else line
                     for line in source.lstrip('\n').splitlines()) + '\n'


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-destructuring', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        source, c_file, binary = (root / name for name in ('input.sirius', 'generated.c', 'program'))
        for name, program, expected in VALID:
            source.write_text(sirius(program), encoding='utf-8')
            result = run(compiler, source, c_file)
            assert result.returncode == 0, (name, 'compile', result)
            compile_rewrite_c(cache.cc, c_file, binary, runtime)
            result = run(binary)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, (name, 'native', result)
            result = run(compiler, '--interpret', source)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, (name, 'interpreter', result)
        for name, program, message in INVALID:
            source.write_text(sirius(program), encoding='utf-8')
            result = run(compiler, source, c_file)
            assert result.returncode == 1 and message in result.stderr, (name, result)
        (root / 'Main.sirius').write_text(sirius('''
def get_x(value) -> i64
    let {x} = value
    return x
def sum_x(values) -> i64
    var total = 0
    for {x} in values
        total += x
    return total
def main() -> i64
    print(get_x({x = 3, text = "v"}))
    print(sum_x([{x = 4}, {x = 5}]))
    return 0
'''), encoding='utf-8')
        result = run(compiler, '--compile-modules', root, 'Main', c_file)
        assert result.returncode == 0, ('generic compile', result)
        compile_rewrite_c(cache.cc, c_file, binary, runtime)
        result = run(binary)
        assert result.returncode == 0 and normalize_newlines(result.stdout) == b'3\n9\n' and not result.stderr, ('generic native', result)
        result = run(compiler, '--interpret-modules', root, 'Main')
        assert result.returncode == 0 and normalize_newlines(result.stdout) == b'3\n9\n' and not result.stderr, ('generic interpreter', result)
    print(f'PASS record destructuring: {len(VALID)} native + ARC and interpreter, generic modules, {len(INVALID)} invalid', flush=True)


if __name__ == '__main__':
    main()
