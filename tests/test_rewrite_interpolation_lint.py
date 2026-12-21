#!/usr/bin/env python3
"""Literal marker diagnostics and shared escape semantics, including nested tokens."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import build_runtime, run_list as run, run_command
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c

PROGRAM = r'''inline C """
/* ${native} */
"""
def main() -> i64
	# ${comment}
	print("${plain} ${second}")
	print('\${single}')
	print("\${escaped}")
	print("\\${even}")
	print("\\\${odd}")
	print(f"${7}\${formatted}")
	print(f"${'${nested}'}")
	print(f"${f"${'${deep}'}"}")
	print("é${utf8}")
	print("$ {not-a-marker}")
	return 0
'''
EXPECTED = b'${plain} ${second}\n${single}\n${escaped}\n\\${even}\n\\${odd}\n7${formatted}\n${nested}\n${deep}\n' + 'é${utf8}\n$ {not-a-marker}\n'.encode()
WARNINGS = ('plain', 'second', 'even', 'nested', 'deep', 'utf8')
MESSAGE = b'unescaped interpolation marker in plain string'


def expected_positions(source):
    positions = []
    for name in WARNINGS:
        marker = ('${' + name + '}').encode()
        for number, line in enumerate(source.encode().splitlines(), 1):
            if marker in line:
                positions.append((number, line.index(marker) + 1))
                break
    return positions


def check_diagnostics(result, name, positions, strict=False):
    prefix = b'ERROR ' if strict else b'WARNING '
    lines = [line for line in normalize_newlines(result.stderr).splitlines() if MESSAGE in line]
    actual = sorted(line.split(b': '+MESSAGE)[0] for line in lines)
    expected = sorted(prefix + str(name).encode() + f':{line}:{column}'.encode()
                      for line, column in positions)
    assert actual == expected, (actual, expected, result)
    assert result.returncode == int(strict and bool(positions)), result


def main():
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-marker-lint-') as td:
        root = Path(td)
        source, generated, audit = (root / name for name in ('input.sirius', 'generated.c', 'audit.o'))
        binary = executable_path(root / 'program')
        build_runtime(cc, audit, '-DSIRIUS_ARC_AUDIT')
        source.write_bytes(PROGRAM.encode())
        positions = expected_positions(PROGRAM)
        result = run([compiler, source, generated])
        check_diagnostics(result, source, positions)
        compile_rewrite_c(cc, generated, binary, audit)
        result = run_command([binary], capture_output=True, timeout=30, env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT="1"))
        assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, EXPECTED, b'Sirius ARC audit: clean exit\n'), result
        generated.unlink()
        check_diagnostics(run([compiler, '--warnings-as-errors', '--reuse-slots', source, generated]), source, positions, True)
        assert not generated.exists()
        # Escape all six marker occurrences, preserving the decoded value.
        escaped = PROGRAM
        for name in WARNINGS:
            escaped = escaped.replace('${' + name + '}', '\\${' + name + '}')
        source.write_bytes(escaped.encode())
        check_diagnostics(run([compiler, '--warnings-as-errors', source, generated]), source, [])
        # Strict accepted, byte-identical value semantics (including even slash case).
        compile_rewrite_c(cc, generated, binary, audit)
        result = run_command([binary], capture_output=True, timeout=30, env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT="1"))
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, EXPECTED), result
        # Preserve unrelated escape errors; only a dollar followed by '{' is allowed.
        for literal in (r'"\$x"', r'"\q"', r'f"\$x"'):
            source.write_text('def main() -> i64\n\tprint(' + literal + ')\n\treturn 0\n', encoding='utf-8')
            result = run([compiler, source, generated])
            assert result.returncode == 1 and b'unsupported string escape' in result.stderr, result
        malformed_output = root / 'malformed.c'
        for literal in (b'f"${\x80}"', b'f"${1 + \xbf}"', b'f"${f"${\x80}"}"'):
            source.write_bytes(b'def main() -> i64\n\tprint(' + literal + b')\n\treturn 0\n')
            result = run([compiler, source, malformed_output])
            assert result.returncode == 1, result
            assert normalize_newlines(result.stderr) == b'ERROR 2: invalid interpolation expression: INVALID_CHAR\n', result
            assert not malformed_output.exists()
        # A dependency loaded once through multiple import paths emits one warning.
        (root/'Lib.sirius').write_text('export def value() -> string\n\treturn "${lib}"\n', encoding='utf-8')
        (root/'Other.sirius').write_text('import Lib alias L\nexport def value() -> string\n\treturn L.value()\n', encoding='utf-8')
        (root/'Main.sirius').write_text('import Lib alias L\nimport Other alias O\ndef main() -> i64\n\tprint(L.value())\n\tprint(O.value())\n\treturn 0\n', encoding='utf-8')
        for mode, tail in (('--compile-modules', [generated]), ('--check-modules', [])):
            for strict in (False, True):
                flags = ['--warnings-as-errors'] if strict else []
                result = run([compiler, *flags, mode, root, 'Main', *tail])
                check_diagnostics(result, 'Lib', [(2, 10)], strict)
    print('PASS interpolation diagnostics, lint, nested coordinates, escapes, native ARC and module graph')


if __name__ == '__main__':
    main()
