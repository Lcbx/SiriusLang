#!/usr/bin/env python3
"""Regression checks for the Python harness itself, not the Sirius language."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import build_runtime, run_list
from build_support import BuildCache, compiler_override, register_compiler, require_cc
from project_paths import ROOT
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_rewrite_lexer import golden_fixtures


def rejects(error, action, diagnostic=None):
    try:
        action()
    except error as caught:
        if diagnostic is not None:
            assert diagnostic in str(caught), caught
    else:
        raise AssertionError(f'Expected {error.__name__}')


def test_fresh_output(root):
    compiler = register_compiler(root / 'fake-compiler')
    source = root / 'source.sirius'
    source.write_text('source', encoding='utf-8')
    output = root / 'output.c'
    ok = subprocess.CompletedProcess([], 0, b'', b'')
    fail = subprocess.CompletedProcess([], 1, b'', b'ERROR invalid source')

    for command in ([compiler, source, output],
                    [compiler, '--reuse-slots', source, output],
                    [compiler, '--loan-audit', source, output],
                    [compiler, '--loan-audit', '--reuse-slots', source, output],
                    [compiler, '--loan-audit', '--compile-modules-combined-reuse', root, 'Main', output],
                    [compiler, '--compile-modules-scope-drops', root, 'Main', output],
                    [compiler, '--combined-drops', source, output],
                    [compiler, '--compile-modules-combined-reuse', root, 'Main', output]):
        output.write_bytes(b'old C')
        with patch('build_support.subprocess.run', return_value=ok):
            rejects(RuntimeError, lambda: run_list(command), 'without producing nonempty C')
        assert not output.exists()
        output.write_bytes(b'old C')
        with patch('build_support.subprocess.run', return_value=fail):
            assert run_list(command) is fail
        assert not output.exists()

    def empty(*args, **kwargs):
        output.touch()
        return ok

    with patch('build_support.subprocess.run', side_effect=empty):
        rejects(RuntimeError, lambda: run_list([compiler, source, output]), 'without producing nonempty C')
    output.unlink()

    def generate(*args, **kwargs):
        assert not output.exists()
        output.write_bytes(b'fresh C')
        return ok

    output.write_bytes(b'old C')
    with patch('build_support.subprocess.run', side_effect=generate):
        assert run_list([compiler, source, output], check=True) is ok
    assert output.read_bytes() == b'fresh C'
    # A real native test driver can take C files as inputs. Its CLI is not the
    # compiler CLI; leave those files alone, as well as --check-modules inputs.
    with patch('build_support.subprocess.run', return_value=ok):
        run_list([root / 'native-driver', source, output])
        run_list([compiler, '--check-modules', root, 'output.c'])
        rejects(ValueError, lambda: run_list([compiler, source, source]), 'aliases an input')
    assert output.read_bytes() == b'fresh C' and source.read_text() == 'source'


def test_goldens(root):
    fixtures = root / 'tests/lexer_fixtures'
    goldens = root / 'tests/lexer_expected'
    fixtures.mkdir(parents=True)
    goldens.mkdir(parents=True)
    fixture = fixtures / 'required.sirius'
    fixture.write_bytes(b'input')
    rejects(AssertionError, lambda: golden_fixtures(root))
    golden = goldens / 'required.txt'
    golden.write_bytes(b'expected')
    assert golden_fixtures(root) == [fixture]
    fixture.unlink()
    rejects(AssertionError, lambda: golden_fixtures(root))


def test_selection(root, cc):
    # Exercise an executable NAME rather than an absolute C compiler path.
    with patch.dict(os.environ, {'PATH': str(Path(cc).parent) + os.pathsep + os.environ.get('PATH', ''),
                                 'CC': 'nonexistent-sirius-cc'}):
        assert require_cc(Path(cc).name) == cc
        rejects(SystemExit, require_cc, 'Executable not found')
        cache = BuildCache(Path(cc).name)
    assert Path(cache.cc).is_absolute()
    python = str(Path(sys.executable).absolute())
    # The override is chosen for every driver, not just the CLI program. Stub
    # C compilation to verify selection/staging without needing a second seed.
    calls = []
    dummy_runtime = root / 'runtime.o'

    def translate(command):
        calls.append(command)
        Path(command[-1]).write_bytes(b'fresh generated C')

    def link(_cc, generated, output, _runtime, **kwargs):
        assert generated.read_bytes() == b'fresh generated C'
        output.write_bytes(b'driver')

    with patch.dict(os.environ, {'SIRIUS_COMPILER': python,
                                 'SIRIUS_REWRITE_COMPILER': 'nonexistent-old-override'}), \
         patch.object(cache, 'rewrite_compiler', side_effect=AssertionError('built default compiler')), \
         patch.object(cache, 'runtime', return_value=dummy_runtime), \
         patch('build_support.execute', side_effect=translate), \
         patch('build_support.compile_c', side_effect=link):
        chosen = compiler_override()
        assert chosen == Path(python)
        assert cache.rewrite_driver('tooling-main', ENTRY, extra_modules=MODULES) == chosen
        driver = cache.rewrite_driver('tooling-verifier', DRIVERS / 'ir_test_driver.sirius', extra_modules=MODULES)
        assert driver.read_bytes() == b'driver'
        assert len(calls) == 1 and Path(calls[0][0]) == chosen and calls[0][1] == '--compile-modules'
        assert '.build' not in driver.parts  # no persistent override driver cache
        rejects(ValueError, lambda: cache.rewrite_driver('tooling-duplicate',
                DRIVERS / 'ir_test_driver.sirius', extra_modules=(MODULES[0], MODULES[0])), 'Duplicate')
    with patch.dict(os.environ, {'SIRIUS_COMPILER': '', 'SIRIUS_REWRITE_COMPILER': python}):
        assert compiler_override() == Path(python)


def main():
    for script, args in ((ROOT / 'tools/test_all.py', ['--list']),
                         (ROOT / 'tests/test_rewrite_layout.py', [])):
        result = subprocess.run([sys.executable, '-O', str(script), *args], capture_output=True, timeout=30)
        assert result.returncode != 0 and b'require Python assertions' in result.stderr, result
    print('PASS assertion guard: runner and direct suite reject optimized Python')
    cc = require_cc()
    with tempfile.TemporaryDirectory(prefix='sirius-tooling-') as td:
        root = Path(td)
        test_fresh_output(root)
        test_goldens(root)
        test_selection(root, cc)
        cache = BuildCache(cc)
        plain = cache.runtime()
        audited = cache.runtime(('-DSIRIUS_ARC_AUDIT',))
        profiled = cache.runtime(('-DSIRIUS_OWNERSHIP_PROFILE',))
        assert len({plain, audited, profiled}) == 3
        assert audited == cache.runtime(('-DSIRIUS_ARC_AUDIT',))
        local = build_runtime(cc, root / 'audited.o', '-DSIRIUS_ARC_AUDIT')
        assert local.read_bytes() == audited.read_bytes()
    print('PASS tooling: fresh output, failure diagnostics, golden inventory, compiler selection, driver staging and runtime cache variants')


if __name__ == '__main__':
    main()
