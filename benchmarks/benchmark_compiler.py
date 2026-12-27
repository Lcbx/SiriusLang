#!/usr/bin/env python3
"""Measure compilation of a program in the current supported subset."""
import statistics
import hashlib
import argparse
import tempfile
import time
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, register_compiler, run_command
from project_paths import ROOT
from rewrite_paths import ENTRY, MODULES


def loan_regions_source(count: int) -> str:
	# Keep many distinct field loans live across long branching bodies.
	lines = ['rec Box(text: string)', '', 'def count(box: Box, limit: i64) -> i64', '\tvar total = limit']
	lines.extend(f'\tlet loan{j} = box.text' for j in range(count))
	lines.append('\tif limit > 0')
	lines.extend(f'\t\ttotal += {j % 17}' for j in range(400))
	lines.append('\telse')
	lines.extend(f'\t\ttotal -= {j % 11}' for j in range(100))
	lines.extend(f'\ttotal += len(loan{j})' for j in range(count))
	lines.extend(('\treturn total', '', 'def main() -> i64', '\tprint(count(Box("text"), 1))', '\treturn 0', ''))
	return '\n'.join(lines)


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
	workload = parser.add_mutually_exclusive_group()
	workload.add_argument('--bindings', type=int, default=0, help='benchmark this many distinct bindings instead of assignments')
	workload.add_argument('--loan-regions', type=int, default=0, help='benchmark this many field loans across long control-flow regions')
	parser.add_argument('--compiler', type=Path, help='use a matched native build instead of the default development compiler')
	parser.add_argument('--reference', type=Path, help='optional compatible reference compiler executable')
	args = parser.parse_args()
	if args.bindings < 0 or args.loan_regions < 0:
		parser.error('workload size must be nonnegative')
	rewrite = register_compiler(args.compiler.resolve()) if args.compiler else BuildCache(require_cc(args.cc)).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
	reference = register_compiler(args.reference.resolve()) if args.reference else None
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory)
		source = root / 'input.sirius'
		body = '\tvar x = 1\n' + '\tx = x * 3 + 1\n' * 200 + '\tprint(x)\n'
		label = '200 assignments'
		if args.bindings > 0:
			body = '\tlet x0 = 1\n' + ''.join(f'\tlet x{i} = x{i - 1} + 1\n' for i in range(1, args.bindings)) + f'\tprint(x{args.bindings - 1})\n'
			label = f'{args.bindings} bindings'
		text = 'def main() -> i64\n' + body + '\treturn 0\n'
		if args.loan_regions:
			label = f'{args.loan_regions} long-lived field loans'
			text = loan_regions_source(args.loan_regions)
		source.write_text(text, encoding='utf-8')
		times = [[], []]
		digests = [None, None]
		for iteration in range(6):
			for index in (((0, 1) if iteration % 2 == 0 else (1, 0)) if reference else (1,)):
				start = time.perf_counter()
				result = run_command([str((reference, rewrite)[index]), str(source), str(root / 'out.c')], capture_output=True)
				elapsed = time.perf_counter() - start
				if result.returncode:
					raise RuntimeError((result.stdout, result.stderr))
				digest = hashlib.sha256((root / 'out.c').read_bytes()).digest()
				if digests[index] is not None and digests[index] != digest:
					raise RuntimeError('Compiler generated nondeterministic C')
				digests[index] = digest
				if iteration:
					times[index].append(elapsed)
		print(f'{label}: current {statistics.median(times[1]):.3f}s (median of 5)')
		if reference:
			print(f'reference {statistics.median(times[0]):.3f}s (median of 5)')
			print('Generated C: ' + ('identical' if digests[0] == digests[1] else 'different'))


if __name__ == '__main__':
	main()
