#!/usr/bin/env python3
"""Parser-state threading: stable arena/scopes, diagnostics and a CoW regression budget."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, compile_rewrite_c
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
    compiler = BuildCache(cc).rewrite_driver(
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
        build_runtime(cc, runtime, '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE')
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
            # The unshared parser must no longer clone its arena, including
            # nested qualified constructors immediately before match subjects.
            assert counts['array_new'] <= 2 * n + 32, counts
            assert counts['array_clone'] == 0, counts
            assert counts['array_copied'] == 0, counts
            assert counts['array_retain'] <= 750 * n + 500, counts
            # Token comparisons should not allocate substring objects. The
            # preceding parser allocated 707,709 strings at n=256, versus
            # 530,549 after comparing spans directly (heap literal ABI).
            assert counts['string_new'] <= 2100 * n + 700, counts
        # Receiver visibility across function, nested, loop and match scopes.
        source.write_text(
            'import M alias M\n'
            'def first(M: i64) -> i64\n'
            '\tlet a = M.Type.index(1)\n'
            '\tif true\n'
            '\t\tlet M = 2\n'
            '\t\tlet b = M.Type.index(1)\n'
            '\tlet c = M.Type.index(1)\n'
            '\treturn 0\n'
            'def second() -> i64\n'
            '\tlet a = M.Type.index(1)\n'
            '\tif true\n'
            '\t\tvar M = 2\n'
            '\t\tlet b = M.Type.index(1)\n'
            '\tlet c = M.Type.index(1)\n'
            '\tfor M in 0..3\n'
            '\t\tlet d = M.Type.index(1)\n'
            '\tlet e = M.Type.index(1)\n'
            '\tfor M in [1, 2]\n'
            '\t\tlet f = M.Type.index(1)\n'
            '\tlet g = M.Type.index(1)\n'
            '\tmatch 1\n'
            '\t\tLeft(M)\n'
            '\t\t\tlet h = M.Type.index(1)\n'
            '\tlet i = M.Type.index(1)\n'
            '\treturn 0\n', encoding="utf-8", newline="\n")
        result = run([binary, source])
        assert normalize_newlines(result.stdout) == b"110\n12\n-574405965483801602\n", result
        counts = parse_profile(result.stderr)
        assert counts["array_clone"] == counts["array_copied"] == 0, counts
        # Keyword prefixes and equal-length mismatches are ordinary names;
        # interpolation tokens still refer to original source byte offsets.
        source.write_text('def main() -> i64\n\tlet ifx = 1\n\tlet tru = true\n'
                          '\tlet andx = 2\n\tlet s = f"${ifx + andx}é"\n'
                          '\tif tru and ifx != andx\n\t\treturn 1\n\treturn 0\n',
                          encoding='utf-8', newline='\n')
        result = run([binary, source])
        assert normalize_newlines(result.stdout) == b'27\n3\n5026553618385896495\n', result
        parse_profile(result.stderr)
        # A three-part imported prefix can also start a local field chain.
        # Preserve its original fallback, including its arena fingerprint.
        source.write_text('import M alias M\ndef main() -> i64\n\tlet x = M.Type.value\n\treturn 0\n',
                          encoding='utf-8', newline='\n')
        result = run([binary, source])
        assert normalize_newlines(result.stdout) == b'6\n1\n6469702822804540092\n', result
        parse_profile(result.stderr)
        # Imported type-member calls used to retain the speculative state
        # throughout argument parsing. Match baseline arena fingerprints but
        # require zero copies for committed (non-postfix) members.
        imported_header = 'import M alias M\ndef main() -> i64\n'
        imported_body = ('\tlet a = M.Type.index(M.Red)\n'
                         '\tlet b = M.Type.index(M.make())\n'
                         '\tlet c = M.Type.Red()\n'
                         '\tlet d = M.Value.Left(M.make(1))\n'
                         '\tlet e = M.Type.index(Red)\n')
        for n, expected in ((1, b'17\n1\n-5383461322196640316\n'),
                            (32, b'482\n1\n-4187634314526942919\n'),
                            (128, b'1922\n1\n-6465475270691149927\n')):
            source.write_text(imported_header + imported_body * n + '\treturn 0\n',
                              encoding='utf-8', newline='\n')
            result = run([binary, source])
            assert normalize_newlines(result.stdout) == expected, result
            counts = parse_profile(result.stderr)
            assert counts['array_clone'] == counts['array_copied'] == 0, counts
        # The imported prefix can also be a local value. Preserve the old
        # successful imported-member precedence and built-in method fallback.
        for expression, expected in (
                ('M.Type.slice(0, 1)', b'9\n1\n-1221944259917433659\n'),
                ('M.Type.insert(1, 2)', b'9\n1\n-1674821388271822811\n'),
                ('M.Type.get(1)', b'5\n1\n8284776969691179982\n')):
            source.write_text(imported_header + '\tlet x = ' + expression + '\n\treturn 0\n',
                              encoding='utf-8', newline='\n')
            result = run([binary, source])
            assert normalize_newlines(result.stdout) == expected, result
            parse_profile(result.stderr)
        # Unambiguous malformed calls now retain the member parser's error;
        # ambiguous built-in methods retain their original fallback error.
        for expression, diagnostic in (
                ('M.Type.index(1, 2)', b"3: expected ')'"),
                ('M.Type.Red(1 + )', b'3: expected integer expression'),
                ('M.Type.get(1, 2)', b"3: expected ')'")):
            source.write_text(imported_header + '\tlet x = ' + expression + '\n\treturn 0\n',
                              encoding='utf-8', newline='\n')
            result = run_command([str(binary), str(source)], capture_output=True, timeout=60)
            assert result.returncode == 1 and not result.stdout, result
            lines = normalize_newlines(result.stderr).splitlines()
            assert lines[0] == diagnostic, result
            parse_profile(b'\n'.join(lines[1:]) + b'\n')
        # Once a two-part call is recognized, retain the actual syntax error
        # instead of retrying it as an unsupported postfix method.
        source.write_text('import M alias M\ndef main() -> i64\n\tlet x = M.func(1,)\n\treturn 0\n',
                          encoding='utf-8', newline='\n')
        result = run_command([str(binary), str(source)], capture_output=True, timeout=60)
        assert result.returncode == 1 and not result.stdout, result
        lines = normalize_newlines(result.stderr).splitlines()
        assert lines[0] == b'3: expected argument after comma', result
        parse_profile(b'\n'.join(lines[1:]) + b'\n')
        for body, diagnostic in (
                ('let x = (1 + )\n\treturn 0', b'2: expected integer expression'),
                ('for j in 0..\n\t\treturn 0\n\treturn 0', b'2: expected integer expression'),
                ('var a = [1]\n\tlet x = a[!0\n\treturn 0', b'5: UNCLOSED_BRACKET'),
                ('let s = f"${1 + }"\n\treturn 0', b'2: expected integer expression'),
                ('let x = Choice.Left(1 + )\n\treturn 0', b'2: expected integer expression'),
                ('let x = Choice.Left(Left(1), Left(2))\n\treturn 0', b"2: expected ')'"),
                ('let x = Color.index(1, 2)\n\treturn 0', b"2: expected ')'"),
                ('let x = 1\n\tmatch x\n\t\tLeft | Right(value)\n\t\t\treturn 1\n\treturn 0',
                 b'4: grouped match bindings require parenthesized alternatives')):
            source.write_text('def main() -> i64\n\t' + body + '\n', encoding='utf-8', newline='\n')
            result = run_command([str(binary), str(source)], capture_output=True, timeout=60)
            assert result.returncode == 1 and not result.stdout, result
            lines = normalize_newlines(result.stderr).splitlines()
            assert lines[0] == diagnostic, result
            parse_profile(b'\n'.join(lines[1:]) + b'\n')
    print('PASS parser-state threading: arena and scope fingerprints, diagnostics, token spans, ARC/CoW and string-allocation budgets')


if __name__ == '__main__':
    main()
