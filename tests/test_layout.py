#!/usr/bin/env python3
"""Guard the rewrite source inventory, driver paths and test discovery."""
import os
import re
import subprocess
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import require_assertions
require_assertions()

from project_paths import ROOT
from rewrite_paths import BENCHMARKS, DRIVERS, ENTRY, MODULES, REWRITE, SOURCE
from test_all import select_scripts


def benchmark_layout():
    assert not list(ROOT.glob('*.py')), 'Put Python scripts in tools/, tests/ or benchmarks/; scratch work in .build/'
    misplaced = [p for directory in (ROOT / 'tools', ROOT / 'tests')
                 for p in directory.rglob('*.py')
                 if re.match(r'(?:bench(?:mark)?|profil(?:e|ing))[_-]', p.name)]
    assert not misplaced, ('Measurement runners belong in benchmarks/', misplaced)
    runners = sorted(p for p in BENCHMARKS.glob('*.py')
                     if p.name.startswith(('benchmark_', 'profile_')))
    assert runners, 'No benchmark runners found'
    for path in BENCHMARKS.rglob('*.py'):
        assert path.parent == BENCHMARKS, ('Keep measurement Python in benchmarks/', path)
        assert re.fullmatch(r'(?:benchmark|profile|support)_[a-z][a-z0-9_]*\.py', path.name), path
        assert not path.name.startswith(('benchmark_rewrite_', 'profile_rewrite_')), path
    inventory = re.findall(r'\]\(((?:benchmark|profile)_[a-z0-9_]+\.py)\)',
                           (BENCHMARKS / 'README.md').read_text(encoding='utf-8'))
    assert len(inventory) == len(set(inventory)), ('Duplicate runner entries', inventory)
    assert set(inventory) == {p.name for p in runners}, ('Update benchmarks/README.md', inventory, runners)
    return runners


def benchmark_help(runners):
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    env['CC'] = 'sirius-layout-no-toolchain'
    env['SIRIUS_COMPILER'] = 'sirius-layout-no-compiler'
    with tempfile.TemporaryDirectory(prefix='sirius-benchmark-help-') as td:
        for script in runners:
            result = subprocess.run([sys.executable, '-E', '-B', str(script), '--help'],
                                    cwd=td, env=env, capture_output=True, timeout=30)
            assert result.returncode == 0, (script, result.stdout, result.stderr)
            assert b'usage:' in result.stdout.lower(), (script, result.stdout)
        assert not list(Path(td).iterdir()), '--help must not leave generated files'
    print(f'PASS benchmark layout: {len(runners)} indexed runners, standalone help without a toolchain')


def main() -> None:
    runners = benchmark_layout()
    assert ENTRY == SOURCE / 'main.sirius' and ENTRY.is_file()
    assert set(SOURCE.glob('*.sirius')) == set(MODULES) | {ENTRY}
    assert len(MODULES) == len(set(MODULES))
    suites = set((REWRITE / 'tests').glob('test_*.py'))
    for script in suites:
        for name in re.findall(r"DRIVERS / '([^']+\.sirius)'", script.read_text(encoding='utf-8')):
            assert (DRIVERS / name).is_file(), (script, name)
    assert {p.name for p in BENCHMARKS.glob('*.sirius')} == {
        'grouped_tags.sirius',
        'lexer_bench.sirius',
        'type_facts_diamond.sirius'}
    assert not (ROOT / 'rewrite').exists()
    assert not (ROOT / 'runtime/sirius_runtime.c').exists()
    discovered = set(select_scripts(ROOT / 'tools', groups=('rewrite',)))
    grouped = suites - {ROOT / 'tests' / 'test_test_all.py'}
    assert discovered == grouped, (grouped - discovered, discovered - grouped)
    assert set(select_scripts(ROOT / 'tests')) == suites
    documents = sorted(ROOT.glob('*.md'))
    for directory in ('docs', 'benchmarks', 'runtime'):
        documents.extend(sorted((ROOT / directory).rglob('*.md')))
    for document in documents:
        text = document.read_text(encoding='utf-8')
        for target in re.findall(r'python ((?:tests|tools|benchmarks)/[^`\s]+\.py)', text):
            assert (ROOT / target).is_file(), (document, target)
        for target in re.findall(r'`(tests/(?:drivers/)?[\w.]+\.(?:py|sirius))`', text):
            assert (REWRITE / target).is_file(), (document, target)
        # Generic declaration syntax has brackets followed by parentheses;
        # code spans and fenced examples are not Markdown links.
        prose = re.sub(r'^```[^\n]*\n.*?^```[^\n]*$', '', text, flags=re.MULTILINE | re.DOTALL)
        prose = re.sub(r'`[^`\n]+`', 'CODE', prose)
        for target in re.findall(r'\[[^]]+\]\(([^)]+)\)', prose):
            if not target.startswith(('https:', 'http:', '#')):
                assert (document.parent / target.split('#', 1)[0]).exists(), (document, target)
    benchmark_help(runners)
    print(f'PASS rewrite layout: {len(MODULES)} modules, {len(suites)} suites, drivers, benchmarks, documentation links')


if __name__ == '__main__':
    main()
