#!/usr/bin/env python3
"""Semantic rewrites preserve the caller's syntax snapshot and clone it at most once."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c

HEADER = '''let STEP = 7
rec Box(value: i64)
def main() -> i64
\tlet box = Box(5)
\tvar total = 0
'''
BODY = '\ttotal += box.value + STEP\n'


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-semantic-arena-') as td:
        root = Path(td)
        for path in MODULES:
            if path.stem in ('lexer', 'parser', 'semantic', 'ir'):
                shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'semantic_arena_snapshot.sirius', root / 'Main.sirius')
        c, runtime, source = (root / n for n in ('driver.c', 'runtime.o', 'input.sirius'))
        binary = executable_path(root / 'driver')
        execute([str(compiler), '--compile-modules', str(root), 'Main', str(c)])
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE',
                 '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(runtime)])
        compile_rewrite_c(cc, c, binary, runtime)
        for n, expected in (
                (1, b'1\n3688305924239269640\n-2389298134330610562\n'),
                (32, b'32\n2783493394356780734\n-7317563100155116866\n'),
                (128, b'128\n3356713766286651902\n5952562470624887294\n')):
            source.write_text(HEADER + BODY * n + '\treturn total\n', encoding='utf-8', newline='\n')
            result = subprocess.run([str(binary), str(source)], capture_output=True, timeout=60)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected, result
            counts = parse_profile(result.stderr)
            # Original arena must remain intact, but each later rewrite must
            # not clone the already-private resolved arena again.
            assert counts['array_clone'] <= 1, counts
            assert counts['array_copied'] <= 7 * n + 8, counts
        source.write_text(HEADER + BODY * 32 + '\treturn missing\n', encoding='utf-8', newline='\n')
        result = subprocess.run([str(binary), str(source)], capture_output=True, timeout=60)
        assert result.returncode == 1 and normalize_newlines(result.stdout) == b'38: unknown name: missing\n', result
        counts = parse_profile(result.stderr)
        assert counts['array_clone'] <= 1, counts
    print('PASS semantic arena: original and checked fingerprints, failed-check snapshot, ARC and CoW budget')


if __name__ == '__main__':
    main()
