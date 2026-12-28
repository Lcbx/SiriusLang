#!/usr/bin/env python3
"""Check compiler source encoding and byte-column diagnostics."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import run_list as run


def check_invalid(result, location, column):
    expected = f'ERROR {location}: invalid UTF-8 source at byte column {column}\n'.encode()
    assert result.returncode == 1, result
    assert normalize_newlines(result.stderr) == expected, result


def main():
    compiler = BuildCache(require_cc()).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-source-utf8-') as td:
        root = Path(td)
        source, generated = root / 'Main.sirius', root / 'generated.c'
        header = b'def main() -> i64\r\n\t# comment\r\tprint('
        for malformed in (b'\x80', b'\xbf', b'\xc0\xaf', b'\xc1\xbf', b'\xc2A',
                          b'\xe0\x9f\xbf', b'\xed\xa0\x80', b'\xe1\x80A',
                          b'\xf0\x8f\xbf\xbf', b'\xf4\x90\x80\x80',
                          b'\xf1\x80\x80A', b'\xf5\x80\x80\x80', b'\xff'):
            source.write_bytes(header + b'"' + malformed + b'")\n\treturn 0\n')
            check_invalid(run([compiler, source, generated]), 3, 9)
        for truncated in (b'\xc2', b'\xe0\xa0', b'\xf0\x90\x80'):
            # A comment can end at EOF without a newline or another byte.
            source.write_bytes(b'# ' + truncated)
            check_invalid(run([compiler, source, generated]), 1, 3)
        for literal, column in ((b'f"${\x80}"', 12), (b'f"${1 + \xbf}"', 16),
                                (b'f"${f"${\x80}"}"', 16)):
            source.write_bytes(header + literal + b')\n\treturn 0\n')
            check_invalid(run([compiler, source, generated]), 3, column)
        source.write_bytes(b'inline C """\n/* \xc2\xa2\x80 */\n"""\n')
        check_invalid(run([compiler, source, generated]), 2, 6)
        check_invalid(run([compiler, '--interpret', source]), 2, 6)

        source.write_bytes(b'import Lib alias L\ndef main() -> i64\n\treturn L.value()\n')
        (root / 'Lib.sirius').write_bytes(b'# \xc2\xa2\x80\nexport def value() -> i64\n\treturn 0\n')
        for mode, tail in (('--check-modules', []), ('--compile-modules', [generated]),
                           ('--interpret-modules', [])):
            check_invalid(run([compiler, mode, root, 'Main', *tail]), 'Lib:1', 5)
        assert not generated.exists()

        # Valid boundary scalars on both sides of each restricted UTF-8 range.
        scalars = '\u0080\u07ff\u0800\ud7ff\ue000\uffff\U00010000\U0010ffff'
        source.write_bytes(f'def main() -> i64\n\tprint("{scalars}")\n\treturn 0\n'.encode())
        result = run([compiler, source, generated])
        assert result.returncode == 0 and generated.exists(), result
        result = run([compiler, '--interpret', source])
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, (scalars + '\n').encode(), b''), result
    print('PASS source UTF-8 validation, byte columns, interpolation and imports')


if __name__ == '__main__':
    main()
