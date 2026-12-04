#!/usr/bin/env python3
"""Parser-state threading: stable arena/scopes, diagnostics and a CoW regression budget."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c
from test_rewrite_early_drops import run

HEADER = '''rec Box(items: Array[i64], label: string)
rec Left(value: i64)
rec Right(value: i64)
let Choice = Left | Right

def main() -> i64
\tvar box = Box([1, 2, 3], "abc")
\tvar total = 0
\tvar d = Dict[i64, i64]()
'''
BODY = '''\tfor j in 0..3
\t\tj != 1 else continue
\t\tfor item in box.items
\t\t\tif item == 2 or (j > 0 and item == 3)
\t\t\t\tbreak
\t\t\telif item == 1
\t\t\t\ttotal += item + (j + 2) * 3
\t\t\telse
\t\t\t\ttotal += box.items[!0]
\t\tlet choice = Choice.Left(Left(total))
\t\tmatch choice
\t\t\t(Left | Right)(value)
\t\t\t\td = d.insert(j, value)
\t\tbox.items[!0] += 1
\t\tbox.label = f"${box.label.slice(0, 1)}:${total}"
'''


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).native_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-parser-state-') as td:
        root = Path(td)
        for path in MODULES:
            if path.stem in ('lexer', 'parser'):
                shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'parser_state_threading.sirius', root / 'Main.sirius')
        c, runtime, source = (root / n for n in ('driver.c', 'runtime.o', 'input.sirius'))
        binary = executable_path(root / 'driver')
        run([compiler, '--compile-modules', root, 'Main', c])
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE',
                 '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(runtime)])
        compile_rewrite_c(cc, c, binary, runtime)
        # Fingerprints of all arena nodes and scopes from the preceding parser.
        for n, expected in ((1, b'132\n12\n-6646257014736466275\n'),
                            (32, b'3666\n353\n3738845254981388283\n'),
                            (64, b'7314\n705\n-5879171752179171925\n'),
                            (128, b'14610\n1409\n-5266538866040744693\n'),
                            (256, b'29202\n2817\n-1061197234271177781\n')):
            source.write_text(HEADER + BODY * n + '\treturn 0\n', encoding='utf-8', newline='\n')
            result = run([binary, source])
            assert normalize_newlines(result.stdout) == expected, result
            counts = parse_profile(result.stderr)
            # Direct FieldReplace eliminates the empty-array detachment
            # workaround. Short source loans in interpolation avoid two
            # clones per block. One remaining node clone per match subject
            # still gives quadratic copying; enforce the measured budget
            # at larger sizes without requiring a future optimization to
            # preserve the current number of clones.
            assert counts['array_new'] <= 4 * n + 32, counts
            assert counts['array_clone'] <= n + 5, counts
            assert counts['array_copied'] <= 60 * n * n + 500, counts
            assert counts['array_retain'] <= 750 * n + 500, counts
        for body, diagnostic in (
                ('let x = (1 + )\n\treturn 0', b'2: expected integer expression'),
                ('for j in 0..\n\t\treturn 0\n\treturn 0', b'2: expected integer expression'),
                ('var a = [1]\n\tlet x = a[!0\n\treturn 0', b'5: UNCLOSED_BRACKET'),
                ('let s = f"${1 + }"\n\treturn 0', b'2: expected integer expression'),
                ('let x = 1\n\tmatch x\n\t\tLeft | Right(value)\n\t\t\treturn 1\n\treturn 0',
                 b'4: grouped match bindings require parenthesized alternatives')):
            source.write_text('def main() -> i64\n\t' + body + '\n', encoding='utf-8', newline='\n')
            result = subprocess.run([str(binary), str(source)], capture_output=True, timeout=60)
            assert result.returncode == 1 and not result.stdout, result
            lines = normalize_newlines(result.stderr).splitlines()
            assert lines[0] == diagnostic, result
            parse_profile(b'\n'.join(lines[1:]) + b'\n')
    print('PASS parser-state threading: arena and scope fingerprints, diagnostics, ARC and CoW budget')


if __name__ == '__main__':
    main()
