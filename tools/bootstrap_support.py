#!/usr/bin/env python
"""Shared self-hosted C generation and byte-for-byte bootstrap verification."""
from itertools import zip_longest
from pathlib import Path
import sys

from build_support import BuildCache, compile_c, execute, register_compiler
from project_paths import ROOT, normalize_newlines


def generate_rewrite_fixed_point(cache: BuildCache, work: Path, *, max_generations: int = 8) -> tuple[bytes, Path]:
	"""Generate and compile successive rewrite generations without legacy tools."""
	current = cache.rewrite_seed()
	previous = None
	for generation in range(1, max_generations + 1):
		generated = work / f'rewrite_generation_{generation}.c'
		execute([str(current), '--compile-modules', str(ROOT / 'src'), 'main', str(generated)])
		result = generated.read_bytes()
		if previous == result:
			print(f'PASS rewrite C bootstrap fixed point at generation {generation}')
			return result, current
		binary = work / (f'rewrite_generation_{generation}.exe' if sys.platform == 'win32' else f'rewrite_generation_{generation}')
		compile_c(cache.cc, generated, binary, cache.runtime(cache.compiler_flags), runtime_dir=ROOT / 'runtime', extra_flags=cache.compiler_flags)
		current = register_compiler(binary, audited=bool(cache.compiler_flags))
		previous = result
	raise AssertionError(f'Rewrite C did not reach a fixed point in {max_generations} generations')


def check_committed(committed: Path, generated: bytes) -> None:
	checked_in = normalize_newlines(committed.read_bytes())
	if checked_in == generated:
		print('PASS committed bootstrap C matches')
		return
	for line, (expected, actual) in enumerate(zip_longest(
		checked_in.split(b'\n'), generated.split(b'\n')), 1):
		if expected != actual:
			raise AssertionError(
				f'Committed bootstrap C differs at line {line}. '
				'Run python tools/generate_bootstrap.py after checking changes.\n'
				f'committed: {str((expected or b"")[:160])}\n'
				f'generated: {str((actual or b"")[:160])}')
