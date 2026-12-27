#!/usr/bin/env python3
"""Measure native lexer throughput; this is not an end-to-end benchmark."""
import statistics
import argparse
import subprocess
import tempfile
import time
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc
from project_paths import ROOT
from rewrite_paths import BENCHMARKS, MODULES


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
	args = parser.parse_args()
	cache = BuildCache(require_cc(args.cc))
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
				if result.stdout != expected:
					raise RuntimeError('Lexer output changed between runs')
				if iteration:
					times.append(elapsed)
			print(f'{name}: current {statistics.median(times):.3f}s (median of 5)')


if __name__ == '__main__':
	main()
