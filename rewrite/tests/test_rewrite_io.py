#!/usr/bin/env python3
"""Rewrite-native CLI and file primitives, including ownership and ABI isolation."""
import os
from shutil import copyfile
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, DRIVERS, SOURCE, compile_rewrite_c


def run(command):
    return subprocess.run(command, capture_output=True, timeout=90)


def main():
    cache = BuildCache(require_cc())
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else cache.native_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-io-') as tmp:
        root = Path(tmp)
        source, generated = root / 'Main.sirius', root / 'generated.c'
        binary = executable_path(root / 'program')
        audited = root / 'runtime.o'
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        source.write_text('''def read(path)
	return read_text(path)
def args()
	return arguments()
def main() -> i64
	let a = args()
	var b = arguments()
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
        # The new entrypoint symbol prevents accidental linking to a legacy runtime.
        wrong = run([cache.cc, *C_FLAGS, '-Wno-unused-function', '-I', str(RUNTIME), str(generated), str(cache.runtime()), *link_flags(cache.cc), '-o', str(binary)])
        assert wrong.returncode != 0 and b's_rewrite_init' in wrong.stderr, wrong
        for expression in ['arguments(1)', 'read_text()', 'read_text(1)', 'read_text("a", "b")',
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
        copyfile(SOURCE / 'ir.sirius', root / 'ir.sirius')
        copyfile(DRIVERS / 'io_ir_test_driver.sirius', root / 'Main.sirius')
        result = run([str(compiler), '--compile-modules', str(root), 'Main', str(generated)])
        assert result.returncode == 0, result
        compile_rewrite_c(cache.cc, generated, binary, audited)
        result = run([str(binary)])
        assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    print('PASS rewrite I/O: argv snapshots, binary text and empty files, failures, early exit, 8 invalid calls, ABI isolation, native lexer and typed IR drivers; ARC audited', flush=True)


if __name__ == '__main__':
    main()
