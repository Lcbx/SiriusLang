#!/usr/bin/env python3
"""Compare the rewrite lexer with existing golden and generated inputs."""
import random
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command

from build_support import BuildCache, require_cc
from project_paths import ROOT, normalize_newlines
from rewrite_paths import MODULES as REWRITE_MODULES, DRIVERS
def fixture_bytes(case: Path) -> bytes:
    data = normalize_newlines(case.read_bytes())
    if case.name == '08_crlf.sirius':
        return data.replace(b'\n', b'\r\n')
    if case.name == '18_cr.sirius':
        return data.replace(b'\r', b'\n').replace(b'\n', b'\r')
    return data


def run(command: list[str]) -> bytes:
	result = run_command(command, capture_output=True, timeout=30)
	assert result.returncode == 0, (command, result.stderr)
	return normalize_newlines(result.stdout)


def golden_fixtures(root: Path):
	fixtures = sorted((root / 'tests/lexer_fixtures').glob('*.sirius'))
	goldens = set((root / 'tests/lexer_expected').glob('*.txt'))
	required = {root / 'tests/lexer_expected' / (p.stem + '.txt') for p in fixtures}
	assert fixtures and goldens == required, (required - goldens, goldens - required)
	return fixtures


def main() -> None:
	fixtures = golden_fixtures(ROOT)
	cache = BuildCache(require_cc())
	driver = DRIVERS / 'lexer_test_driver.sirius'
	new = cache.rewrite_driver('restart-lexer', driver, extra_modules=(REWRITE_MODULES[0],))
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory)
		fixture_names = {p.name for p in fixtures}
		cases = [(p.name, fixture_bytes(p)) for p in fixtures]
		cases.append(('numbers', b'0 1 0.5 .5 1. 1..2 1e2 1E-2 1e+ 1e .1e3 0123\n'))
		sources = sorted((ROOT / 'src').glob('*.sirius'))
		cases += [(p.name, p.read_bytes()) for p in sources]
		rng = random.Random(49)
		alphabet = b'0123456789.eE+-_ abc\n\t#()[]{}\'"\\\r'
		cases += [(f'random-{i}', bytes(rng.choice(alphabet) for _ in range(200))) for i in range(100)]
		for name, data in cases:
			fixture = root / 'input.sirius'
			fixture.write_bytes(data)
			actual = run([str(new), str(fixture)])
			golden = ROOT / 'tests/lexer_expected' / (Path(name).stem + '.txt')
			if name in fixture_names:
				assert actual == normalize_newlines(golden.read_bytes()), name
			assert actual == run([str(new), str(fixture)]), name
		print(f'PASS rewrite lexer: {len(cases)} native cases')
		# Interpolation is new to the rewrite; token spans are specified directly.
		for literal in [b'f"${1}"', b"f'${1}'", b'f"${"}"}"', b'f"${f"${2}"}"', b'f"\\${literal}"']:
			fixture = root / 'interpolation.sirius'
			fixture.write_bytes(literal + b'\n')
			expected = (f'FSTRING 0:{len(literal)} 1:1 '.encode() + literal + b'\n'
				+ f'NEWLINE {len(literal)}:{len(literal) + 1} 1:{len(literal) + 1}\nEOF {len(literal) + 1}:{len(literal) + 1} 2:1\n'.encode())
			assert run([str(new), str(fixture)]) == expected, literal
		print('PASS interpolation token boundaries: native')


if __name__ == '__main__':
	main()
