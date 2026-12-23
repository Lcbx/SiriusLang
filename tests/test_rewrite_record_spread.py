#!/usr/bin/env python3
"""Record spread, replacement and deletion across native and interpreted MIR."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c
from test_support import build_runtime, module_compile_flags, ownership_policies, run_args as run


PROGRAM = '''rec Box(values: Array[i64], label: string)
rec Alternative(n: i64)
rec Other(s: string)
let Choice = Alternative | Other
rec Wrapped(choice: Choice)
def mark(n: i64) -> i64
\tprint(n)
\treturn n
def make() -> Box
\tprint(10)
\treturn Box([1, 2], "before")
def project(value)
\treturn {value.*, del extra, extra = "new"}
def main() -> i64
\tvar base = make()
\tlet saved = base
\tvar changed = {base.*, label = "after", count = mark(11)}
\tchanged.values[!0] = 9
\tbase.values[!1] = 8
\tprint(saved.values[!0])
\tprint(saved.values[!1])
\tprint(changed.values[!0])
\tprint(changed.label)
\tprint(changed.count)
\tlet ordered = {x = mark(1), make().*, x = mark(2), del label, x = mark(3)}
\tprint(ordered.x)
\tprint(ordered.values[!0])
\tlet first = {a = 1, b = "old"}
\tlet second = {a = "new", c = 4}
\tlet merged = {first.*, second.*, del b, a = "last"}
\tprint(merged.a)
\tprint(merged.c)
\tprint(f"value=${{first.*, del b}.a}")
\tlet empty = {first.*, del a, del b}
\tprint(empty == {})
\tlet generic = project({extra = 4, kept = "yes"})
\tprint(generic.extra)
\tprint(generic.kept)
\tlet contextual: Box = {base.*, values = []}
\tprint(len(contextual.values))
\tlet src = {choice = Alternative(7)}
\tlet wrapped: Wrapped = {src.*}
\tprint(Choice.index(wrapped.choice))
\tlet ignored: Box = {label = 12, base.*}
\tprint(ignored.label)
\tlet discarded = {make().*, del values, del label}
\tprint(discarded == {})
\tfor n in 0..3
\t\tlet row = {base.*, label = str(n)}
\t\tprint(row.label)
\t\tprint(row.values[!1])
\treturn 0
'''
EXPECTED = (b'10\n11\n1\n2\n9\nafter\n11\n1\n10\n2\n3\n3\n1\n'
            b'last\n4\nvalue=1\ntrue\nnew\nyes\n0\n0\nbefore\n10\ntrue\n0\n8\n1\n8\n2\n8\n')

INVALID = [
    ('let x = {1.*}', b'record spread requires a record'),
    ('let x = {del missing}', b'unknown record field to delete'),
    ('let x = {{a = 1}.*, del a, del a}', b'unknown record field to delete'),
    ('let x = {a = 1, del a}\n\tprint(x.a)', b'unknown record field'),
    ('let x = {a = 1, 2.*}', b'record spread requires a record'),
]


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-record-spread', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / 'runtime.o'
        build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT')
        source, c_file, binary = (root / name for name in ('Main.sirius', 'generated.c', 'program'))
        source.write_text(PROGRAM, encoding='utf-8')
        for flags in ownership_policies():
            result = run(compiler, *module_compile_flags(flags), root, 'Main', c_file)
            assert result.returncode == 0, ('compile', flags, result)
            compile_c(cache.cc, c_file, binary, runtime, extra_flags=ARC_FLAGS)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1'}):
                result = run(binary)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), (flags, result)
        result = run(compiler, '--interpret-modules', root, 'Main')
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), result
        source.write_text('def main() -> i64\n\tlet x = {value = 1 / 0, value = 2}\n\treturn x.value\n', encoding='utf-8')
        result = run(compiler, source, c_file)
        assert result.returncode == 0, result
        compile_rewrite_c(cache.cc, c_file, binary, runtime)
        for command in ((binary,), (compiler, '--interpret', source)):
            result = run(*command)
            assert result.returncode != 0 and b'division by zero' in result.stderr, result
        for statement, diagnostic in INVALID:
            source.write_text('def main() -> i64\n\t' + statement + '\n\treturn 0\n', encoding='utf-8')
            result = run(compiler, source, c_file)
            assert result.returncode == 1 and diagnostic in result.stderr, (statement, result)
    print('PASS record spread: native ARC, ownership modes, interpreter and invalid programs')


if __name__ == '__main__':
    main()
