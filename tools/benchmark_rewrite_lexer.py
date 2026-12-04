#!/usr/bin/env python3
"""Measure native lexer throughput; this is not an end-to-end benchmark."""
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from build_support import BuildCache, require_cc
from project_paths import ROOT
from rewrite_paths import BENCHMARKS, MODULES


def main() -> None:
	cache = BuildCache(require_cc())
	lexer = cache.rewrite_driver('restart-lexer-bench', BENCHMARKS / 'lexer_bench.sirius',
		extra_modules=(MODULES[0],))
	with tempfile.TemporaryDirectory() as directory:
		fixture = Path(directory) / 'input.sirius'
		for name, data in [('compiler', (ROOT / 'src/semantic.sirius').read_bytes()),
				('numeric', b'1234567890 123456789.123456789 123456789e-123\n' * 4000)]:
			fixture.write_bytes(data)
			times = []
			expected = None
			for iteration in range(6):
				start = time.perf_counter()
				result = subprocess.run([str(lexer), str(fixture)], capture_output=True, check=True)
				elapsed = time.perf_counter() - start
				if expected is None:
					expected = result.stdout
				assert result.stdout == expected
				if iteration:
					times.append(elapsed)
			print(f'{name}: current {statistics.median(times):.3f}s (median of 5)')


if __name__ == '__main__':
	main()
