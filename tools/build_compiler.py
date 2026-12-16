#!/usr/bin/env python
"""Build the current Sirius compiler using the independent rewrite C seed."""
import argparse
from pathlib import Path
import sys

from build_support import BuildCache, copy_binary, require_cc


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--output', type=Path, default=Path('sirius.exe' if sys.platform == 'win32' else 'sirius'),
		help='output executable path (default: ./sirius or ./sirius.exe)')
	parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
	parser.add_argument('--rebuild', action='store_true', help='clear cached native builds')
	parser.add_argument('--audit-compiler', action='store_true', help='build compiler generations with ARC auditing')
	parser.add_argument('--optimize', action='store_true', help='build compiler and its runtime with -O2')
	args = parser.parse_args()
	cache = BuildCache(require_cc(args.cc), rebuild=args.rebuild, audit_compiler=args.audit_compiler, optimize=args.optimize)
	compiler = cache.rewrite_compiler()
	copy_binary(compiler, args.output)
	print(f'Built {args.output} (current sources)')


if __name__ == '__main__':
	main()
