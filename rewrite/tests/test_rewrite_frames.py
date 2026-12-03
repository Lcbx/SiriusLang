#!/usr/bin/env python3
"""Validate frame measurement against a native recursive, branched fixture."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from benchmark_rewrite_frames import CLEAN, instrument, parse_counts
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, compile_rewrite_c

SOURCE = '''rec Box(text: string)

def descend(n: i64, box: Box) -> string
	if n == 0
		return box.text
	return descend(n - 1, box)

def identity(n: i64) -> i64
	return n

def main() -> i64
	let box = Box("saved")
	for i in 0..3
		print(descend(identity(i), box))
	return 0
'''


def main():
    cache = BuildCache(require_cc())
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else cache.native_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-frame-test-') as tmp:
        root = Path(tmp)
        source = root / 'input.sirius'
        source.write_text(SOURCE, encoding='utf-8')
        generated = root / 'generated.c'
        subprocess.run([str(compiler), str(source), str(generated)], check=True, timeout=240)
        code = generated.read_text(encoding='utf-8')
        audited = root / 'runtime.o'
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        for sample_every in (1, 2):
            profile, rows = instrument(code, sample_every)
            assert len(rows) == 3, rows
            recursive, scalar, entry = rows
            assert recursive['return_sites'] == 2 and entry['return_sites'] == 1, rows
            assert any(k.startswith('r') for k in recursive['groups']), recursive
            path = root / 'profile.c'
            path.write_text(profile, encoding='utf-8')
            binary = executable_path(root / 'program')
            compile_rewrite_c(cache.cc, path, binary, audited)
            result = subprocess.run([str(binary)], capture_output=True, check=True, timeout=30)
            assert normalize_newlines(result.stdout) == b'saved\nsaved\nsaved\n', result
            parse_counts(result.stderr, rows, sample_every)
            assert recursive['calls'] == recursive['returns'] == 6, recursive
            assert entry['calls'] == entry['returns'] == 1, entry
            assert scalar['calls'] == scalar['returns'] == 3 and scalar['zero_cells'] == 0, scalar
            for row in rows:
                assert row['zero_visits'] == row['cleanup_visits'] == row['calls'] * row['zero_cells']
            assert recursive['zero_cells'] > 0 and entry['zero_cells'] > 0
            try:
                parse_counts(result.stderr.splitlines()[0] + b'\n', rows, sample_every)
            except ValueError:
                pass
            else:
                raise AssertionError('truncated profile accepted')
        # Do not silently miscount after an emitter cleanup layout change.
        changed = CLEAN.sub(lambda m: m[0].replace('i < ' + m[1], 'i < ' + str(int(m[1]) + 1)), code, count=1)
        assert changed != code
        try:
            instrument(changed, 2)
        except ValueError:
            pass
        else:
            raise AssertionError('mismatched cleanup count accepted')
    print('PASS frame measurement: exact recursive calls/returns, both return edges, inline records, scalar-only frames, ARC, sampling and malformed layout rejection')


if __name__ == '__main__':
    main()
