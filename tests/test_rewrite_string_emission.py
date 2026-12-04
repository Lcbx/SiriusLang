#!/usr/bin/env python3
"""Byte-exact C literal emission and sequential/branch label regressions."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, compile_rewrite_c


def quoted(value):
    escapes = {'\0': r'\0', '\n': r'\n', '\r': r'\r', '\t': r'\t',
               '"': r'\"', '\\': r'\\'}
    return '"' + ''.join(escapes.get(c, c) for c in value) + '"'


def c_literal(value):
    data = value.encode('utf-8')
    return ('s_string_from_bytes("' + ''.join(f'\\{b:03o}' for b in data)
            + f'", {len(data)})')


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    # Cover all ASCII bytes, all UTF-8 continuation bytes and each valid
    # leading byte. Invalid UTF-8 is deliberately not a source requirement.
    text = ''.join(chr(i) for i in range(128))
    text += ''.join(chr(i) for i in range(0x80, 0xc0))
    text += ''.join(chr(i) for i in range(0x80, 0x800, 64))
    text += ''.join(chr(max(0x800, i)) for i in range(0, 0x10000, 0x1000)
                    if not 0xd800 <= i < 0xe000)
    text += ''.join(chr(i) for i in (0x10000, 0x40000, 0x80000, 0xc0000, 0x100000))
    values = ['', 'plain 01234567', '\0' + '123' + '\\"\n\t\r', text]
    source = '''def branch(x: i64) -> i64
\tif x == 0
\t\treturn 11
\tvar total = 0
\tfor i in 0..x
\t\tif i == 1
\t\t\tcontinue
\t\tif i == 4
\t\t\tbreak
\t\ttotal += i
\treturn total

def checksum(text: string) -> i64
\tvar total = 0
\tfor i in 0..len(text)
\t\ttotal += text.byte_at(i) or -1
\treturn total

def main() -> i64
'''
    expected = b''
    for value in values:
        source += '\tprint(checksum(' + quoted(value) + '))\n'
        expected += f'{sum(value.encode("utf-8"))}\n'.encode()
    source += '\tprint(f"plain${7}\\t\\${literal}é")\n\tprint(branch(0))\n\tprint(branch(6))\n\treturn 0\n'
    expected += 'plain7\t${literal}é\n11\n5\n'.encode()
    with tempfile.TemporaryDirectory(prefix='rewrite-string-emission-') as td:
        root = Path(td)
        src, generated, audit = (root / x for x in ('input.sirius', 'generated.c', 'audit.o'))
        binary = executable_path(root / 'program')
        src.write_text(source, encoding='utf-8')
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME),
                 '-c', str(RUNTIME_C), '-o', str(audit)])
        for mode in ([], ['--reuse-slots'], ['--conservative-ownership'], ['--scope-drops']):
            subprocess.run([compiler, *mode, src, generated], check=True, timeout=60)
            code = generated.read_text(encoding='utf-8')
            for value in values:
                assert c_literal(value) in code, (mode, repr(value))
            # Labels must remain consecutive, even after non-fallthrough
            # branches. The C compiler also checks every goto's target.
            bodies = re.split(r'(?m)^static inline [^\n]+ f\d+\([^\n]*\) \{\n', code)[1:]
            assert len(bodies) == 3, (mode, len(bodies))
            for function in bodies:
                labels = re.findall(r'(?m)^L(\d+):;', function)
                assert labels and list(map(int, labels)) == list(range(len(labels))), (mode, labels)
            compile_rewrite_c(cc, generated, binary, audit)
            result = subprocess.run([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (mode, result)
        for literal in (r'"prefix\q"', r'f"prefix${7}\q"'):
            src.write_text('def main() -> i64\n\tprint(' + literal + ')\n\treturn 0\n', encoding='utf-8')
            result = subprocess.run([compiler, src, generated], capture_output=True, timeout=30)
            assert result.returncode == 1 and b'unsupported string escape' in result.stderr, result
    print('PASS byte-exact C literals, escapes, interpolation and labels; four ownership modes and ARC audit')


if __name__ == '__main__':
    main()
