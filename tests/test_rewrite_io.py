#!/usr/bin/env python3
"""Rewrite-native CLI and file primitives, including ownership and ABI isolation."""
from shutil import copyfile
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command, build_runtime
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, DRIVERS, SOURCE, compile_rewrite_c


def run(command):
    return run_command(command, capture_output=True, timeout=90)


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-io-') as tmp:
        root = Path(tmp)
        source, generated = root / 'Main.sirius', root / 'generated.c'
        binary = executable_path(root / 'program')
        audited = root / 'runtime.o'
        build_runtime(cache.cc, audited, '-DSIRIUS_ARC_AUDIT')
        source.write_text('''def read(path)
	return read_text(path)
def args(value: Array[string]) -> Array[string]
	return value
def main(cli_args) -> i64
	let a = args(cli_args)
	var b = cli_args
	b[!1] = "changed"
	print(len(a))
	print(a[!2])
	print(b[!1])
	let data = read(a[!1] + "/entrée.txt") else return 7
	let saved = data
	print(len(data))
	print(write_text(a[!3] + "/sortie.txt", data))
	print(write_text(a[!4], data))
	print(write_text(a[!3] + "/sortie.txt\\0bad", data))
	print(read(a[!4]) or "missing")
	print(read(a[!3] + "/sortie.txt\\0bad") or "invalid")
	print(len(saved))
	return 0
''', encoding='utf-8')
        result = run([str(compiler), '--compile-modules', str(root), 'Main', str(generated)])
        assert result.returncode == 0, result
        assert b'#include "sirius_rewrite_runtime.h"' in generated.read_bytes()
        compile_rewrite_c(cache.cc, generated, binary, audited)
        original = root / 'entrée.txt'
        output = root / 'sortie.txt'
        missing = root / 'missing' / 'file.txt'
        original.write_bytes('é\x00\r\n'.encode())
        cmd = [str(binary), str(root), '', str(root), str(missing)]
        result = run(cmd)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'5\n\nchanged\n5\ntrue\nfalse\nfalse\nmissing\ninvalid\n5\n', b''), result
        assert output.read_bytes() == original.read_bytes()
        original.write_bytes(b'')
        result = run(cmd)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'5\n\nchanged\n0\ntrue\nfalse\nfalse\nmissing\ninvalid\n0\n', b''), result
        assert output.read_bytes() == b''
        original.unlink()
        result = run(cmd)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (7, b'5\n\nchanged\n', b''), result
        # Both inferred and annotated entry parameters are ordinary immutable
        # array values. Exercise an unused parameter and a retained snapshot as
        # well as the no-parameter entry under the exact ARC root audit.
        for signature, body in [
            ('main()', 'return 0'),
            ('main(argv)', 'return 0'),
            ('main(argv)', 'print(argv[!1])\n\treturn 0'),
            ('main(argv: Array[string])', 'var copy = argv\n\tcopy[!1] = "changed"\n\tprint(argv[!1])\n\tprint(copy[!1])\n\treturn 0'),
        ]:
            source.write_text(f'def {signature} -> i64\n\t{body}\n', encoding='utf-8')
            compiled = run([str(compiler), str(source), str(generated)])
            assert compiled.returncode == 0, (signature, compiled.stderr)
            compile_rewrite_c(cache.cc, generated, binary, audited)
            checked = run([str(binary), 'original'])
            expected = (b'original\nchanged\n' if 'var copy' in body else
                        b'original\n' if 'print' in body else b'')
            assert (checked.returncode, normalize_newlines(checked.stdout), checked.stderr) == (0, expected, b''), (signature, checked)
        # Linking without the runtime must fail.
        wrong = run([cache.cc, *C_FLAGS, '-Wno-unused-function', '-I', str(RUNTIME), str(generated), *link_flags(cache.cc), '-o', str(binary)])
        assert wrong.returncode != 0 and b's_rewrite_init' in wrong.stderr, wrong
        for signature, body in [
            ('main(a: i64)', 'return 0'),
            ('main(a: Array[i64])', 'return 0'),
            ('main(a, b)', 'return 0'),
            ('main(a)', 'a = []\n\treturn 0'),
        ]:
            source.write_text(f'def {signature} -> i64\n\t{body}\n', encoding='utf-8')
            generated.unlink(missing_ok=True)
            rejected = run([str(compiler), str(source), str(generated)])
            assert rejected.returncode == 1 and not generated.exists(), (signature, rejected)
        source.write_text('def arguments() -> i64\n\treturn 17\ndef main() -> i64\n\tprint(arguments())\n\treturn 0\n', encoding='utf-8')
        compiled = run([str(compiler), str(source), str(generated)])
        assert compiled.returncode == 0, compiled.stderr
        compile_rewrite_c(cache.cc, generated, binary, audited)
        result = run([str(binary)])
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'17\n', b''), result
        for expression in ['arguments()', 'arguments(1)', 'read_text()', 'read_text(1)', 'read_text("a", "b")',
                           'write_text("a")', 'write_text("a", 1)', 'write_text(1, "a")', 'write_text("a", "b", "c")']:
            source.write_text(f'def main() -> i64\n\tlet result = {expression}\n\treturn 0\n')
            generated.unlink(missing_ok=True)
            result = run([str(compiler), str(source), str(generated)])
            assert result.returncode == 1 and b'ERROR' in result.stderr and not generated.exists(), (expression, result)
        # Compile and execute the original lexer driver using the rewrite, not the seed.
        # lexer itself is a library; actual driver is staged with its dependency.
        copyfile(SOURCE / 'lexer.sirius', root / 'lexer.sirius')
        copyfile(DRIVERS / 'lexer_test_driver.sirius', root / 'Main.sirius')
        result = run([str(compiler), '--compile-modules', str(root), 'Main', str(generated)])
        assert result.returncode == 0, result
        compile_rewrite_c(cache.cc, generated, binary, audited)
        source.write_text('let x = 1\n')
        result = run([str(binary), str(source)])
        assert result.returncode == 0 and b'NAME 0:3 1:1 let' in result.stdout and not result.stderr, result
        # Verify malformed I/O instructions through a rewrite-compiled Sirius driver.
        for module in MODULES:
            copyfile(module, root / module.name)
        copyfile(DRIVERS / 'io_ir_test_driver.sirius', root / 'Main.sirius')
        result = run([str(compiler), '--compile-modules', str(root), 'Main', str(generated)])
        assert result.returncode == 0, result
        compile_rewrite_c(cache.cc, generated, binary, audited)
        result = run([str(binary)])
        assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
        # A Windows CRT narrow argv is code-page-dependent. The runtime must
        # instead preserve UTF-8 argument bytes, including spaces, quotes,
        # trailing backslashes, empty arguments and non-BMP characters. The
        # compiler itself must accept UTF-8 source roots and output paths.
        unicode_root = root / 'é_日本_🦊 sources'
        unicode_root.mkdir()
        unicode_source = unicode_root / 'Main.sirius'
        unicode_c = unicode_root / 'generated-é.c'
        unicode_source.write_text('''def main(a: Array[string]) -> i64
	print(len(a))
	print(a[!1])
	print(a[!2])
	print(a[!3])
	print(a[!4])
	let data = read_text(a[!5]) else return 7
	print(data)
	print(write_text(a[!6], data))
	return 0
''', encoding='utf-8')
        compiled = run([str(compiler), '--compile-modules', str(unicode_root), 'Main', str(unicode_c)])
        assert compiled.returncode == 0 and unicode_c.is_file(), compiled
        # Keep the host C toolchain's own command-line Unicode support out of
        # scope: only the Sirius compiler receives the non-ASCII C path.
        ascii_c = root / 'unicode-generated.c'
        copyfile(unicode_c, ascii_c)
        compile_rewrite_c(cache.cc, ascii_c, binary, audited)
        special = 'é 🌍  quoted "text"'
        quoted = 'path\\with "quotes" and spaces'
        trailing = 'trailing\\'
        input_path = unicode_root / 'entrée-🐈.txt'
        output_path = unicode_root / 'sortie-🐈.txt'
        input_path.write_bytes(b'UTF-8 argv test')
        args = ['', special, quoted, trailing, str(input_path), str(output_path)]
        result = run([str(binary), *args])
        expected = ('7\n\n' + special + '\n' + quoted + '\n' + trailing +
                    '\nUTF-8 argv test\ntrue\n').encode('utf-8')
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, expected, b''), result
        assert output_path.read_bytes() == input_path.read_bytes()
    print('PASS rewrite I/O: entry signatures, argv snapshots, Unicode Windows arguments/paths, binary text and empty files, failures, invalid calls, ABI isolation, native lexer and typed IR drivers; ARC audited', flush=True)


if __name__ == '__main__':
    main()
