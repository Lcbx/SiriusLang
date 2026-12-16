#!/usr/bin/env python
"""Regenerate committed C from Sirius sources after a self-hosting fixed point."""
import argparse
import tempfile
from pathlib import Path

from bootstrap_support import check_committed, generate_rewrite_fixed_point
from build_support import BuildCache, require_cc
from project_paths import ROOT


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--check', action='store_true',
		help='verify committed C instead of overwriting it; no fixtures in either mode')
	parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
	parser.add_argument('--rebuild', action='store_true', help='discard cached native builds')
	parser.add_argument('--audit-compiler', action='store_true', help='build compiler generations with ARC auditing')
	parser.add_argument('--optimize', action='store_true', help='build compiler and its runtime with -O2')
	args = parser.parse_args()
	cache = BuildCache(require_cc(args.cc), rebuild=args.rebuild, audit_compiler=args.audit_compiler, optimize=args.optimize)
	with tempfile.TemporaryDirectory() as tmp:
		generated, _ = generate_rewrite_fixed_point(cache, Path(tmp))
		committed = ROOT / 'bootstrap/compiler.c'
		if args.check:
			check_committed(committed, generated)
		else:
			if committed.read_bytes() != generated:
				committed.write_bytes(generated)
				print(f'Updated {committed.relative_to(ROOT)} (fixtures not run)')
			else:
				print(f'{committed.relative_to(ROOT)} already current (fixtures not run)')


if __name__ == '__main__':
	main()
