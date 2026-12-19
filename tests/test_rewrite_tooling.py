#!/usr/bin/env python3
"""Regression checks for the Python harness itself, not the Sirius language."""
import os
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import build_runtime, run_list
from build_support import BuildCache, compiler_override, link_flags, register_compiler, require_cc
from benchmark_prepared_declarations import dependency_fixture, ordinary_fixture, ordinary_modules_fixture
from profile_result_retries import instrument_semantic, summarize
from benchmark_rewrite_slot_promotion import pe_stack_reserve, windows_constrained_stack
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
                    [compiler, '--slot-audit', source, output],
                    [compiler, '--escape-report', source, output],
                    [compiler, '--escape-report', '--compile-modules', root, 'Main', output],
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
    # Check automatic preference and fallback independently of the host PATH.
    with patch.dict(os.environ, {}, clear=True), \
         patch('build_support.shutil.which', side_effect=lambda name: name if name in ('gcc', 'clang', 'cc') else None), \
         patch('build_support.resolve_executable', side_effect=lambda name: Path(name)):
        assert require_cc() == 'gcc'
    with patch.dict(os.environ, {}, clear=True), \
         patch('build_support.shutil.which', side_effect=lambda name: name if name in ('clang', 'cc') else None), \
         patch('build_support.resolve_executable', side_effect=lambda name: Path(name)):
        assert require_cc() == 'clang'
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
         patch('build_support.link_flags', return_value=()), \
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



def test_windows_stack_probe(root):
    # Synthetic PE headers make the parser and error paths testable on Linux.
    def image(path, reserve, magic=0x20b, fmt='<Q'):
        dos = bytearray(64)
        dos[:2] = b'MZ'
        struct.pack_into('<I', dos, 60, 64)
        coff = bytearray(24)
        coff[:4] = b'PE\0\0'
        optional = bytearray(240 if magic == 0x20b else 224)
        struct.pack_into('<H', coff, 20, len(optional))
        struct.pack_into('<H', optional, 0, magic)
        struct.pack_into(fmt, optional, 72, reserve)
        path.write_bytes(dos + coff + optional)

    binary = root / 'probe.exe'
    for magic, fmt in ((0x10b, '<I'), (0x20b, '<Q')):
        image(binary, 512 * 1024, magic, fmt)
        assert pe_stack_reserve(binary) == 512 * 1024
    image(binary, 2**32 + 65536)
    assert pe_stack_reserve(binary) == 2**32 + 65536
    binary.write_bytes(binary.read_bytes()[:-1])
    rejects(ValueError, lambda: pe_stack_reserve(binary), 'truncated')
    binary.write_bytes(b'not PE')
    rejects(ValueError, lambda: pe_stack_reserve(binary), 'missing DOS')

    with patch('build_support.sys.platform', 'win32'):
        for target, expected in (
                ('x86_64-pc-windows-msvc', ('-Xlinker', '/STACK:524288')),
                ('x86_64-w64-mingw32', ('-Wl,--stack,524288', '-lm', '-lshell32')),
                ('x86_64-w64-windows-gnu', ('-Wl,--stack,524288', '-lm', '-lshell32'))):
            with patch('build_support.execute', return_value=subprocess.CompletedProcess([], 0, target, '')):
                assert link_flags('cc', stack_reserve_bytes=524288) == expected
                assert any('16777216' in flag for flag in link_flags('cc'))
    with patch('build_support.sys.platform', 'linux'):
        assert link_flags('cc') == ('-lm',)

    reference = root / 'reference.c'
    reference.write_bytes(b'fixed point')
    output = root / 'stack-output.c'
    objects = (root / 'compiler.o', root / 'runtime.o')

    def check(code, expected=None, wrong_output=False, wrong_reserve=False):
        def link(command):
            assert all(obj in command for obj in objects)
            reserve = int(command[-3])
            image(Path(command[-1]), 65536 if wrong_reserve else reserve)

        def execute(command, **kwargs):
            assert not output.exists()
            output.write_bytes(b'wrong' if wrong_output else reference.read_bytes())
            return subprocess.CompletedProcess(command, code, b'', b'')
        with patch('benchmark_rewrite_slot_promotion.run', side_effect=link), \
             patch('benchmark_rewrite_slot_promotion.link_flags', side_effect=lambda cc, stack_reserve_bytes: (str(stack_reserve_bytes),)), \
             patch('benchmark_rewrite_slot_promotion.subprocess.run', side_effect=execute):
            action = lambda: windows_constrained_stack('cc', (), objects, root, 'default', reference, output, [512])
            if expected is None:
                rejects(RuntimeError, action, 'expected stack reserve' if wrong_reserve else None)
            else:
                assert action() == {'512': {'reserve_bytes': 524288, 'result': expected}}

    check(0, 'fixed point')
    check(0xc00000fd, 'STATUS_STACK_OVERFLOW')
    check(0xc00000fd - 2**32, 'STATUS_STACK_OVERFLOW')
    check(0xc0000005)  # access violation is not a stack overflow
    check(0, wrong_output=True)
    check(0, wrong_reserve=True)
    print('PASS Windows stack probe tooling: PE reserve, linker flags, fixed point and overflow status')


def test_annotated_benchmark(root):
    inferred, annotated = root / 'inferred', root / 'annotated'
    inferred.mkdir()
    annotated.mkdir()
    for fixture, kwargs, expected in (
            (ordinary_fixture, dict(count=3), b'6\n'),
            (ordinary_fixture, dict(count=3, forwarding=True), b'7\n'),
            (ordinary_fixture, dict(count=3, body_steps=2), b'15\n'),
            (ordinary_modules_fixture, dict(modules=2, count=3), b'12\n')):
        for directory in (inferred, annotated):
            for path in directory.glob('*.sirius'):
                path.unlink()
        assert fixture(inferred, **kwargs) == expected
        assert fixture(annotated, **kwargs, annotated_results=True) == expected
        assert sorted(p.name for p in inferred.iterdir()) == sorted(p.name for p in annotated.iterdir())
        for path in inferred.iterdir():
            original = path.read_text(encoding='utf-8')
            variant = (annotated / path.name).read_text(encoding='utf-8')
            assert variant.replace('(x: i64) -> i64\n', '(x: i64)\n') == original
            if path.name != 'Main.sirius':
                assert original != variant
    print('PASS ordinary benchmark fixtures: annotated and inferred bodies agree')


def test_dependency_benchmark(root):
    caller, callee = root / 'caller-first', root / 'callee-first'
    caller.mkdir()
    callee.mkdir()
    assert dependency_fixture(caller, 3, 4, 2) == b'42\n'
    assert dependency_fixture(callee, 3, 4, 2, True) == b'42\n'
    assert (caller / 'Main.sirius').read_bytes() == (callee / 'Main.sirius').read_bytes()
    # Split complete declarations (export belongs to the following function).
    def bodies(path):
        import re
        return sorted(re.findall(r'(?m)^(?:export )?def .*\n(?:\t.*\n)+', path.read_text()))
    assert bodies(caller / 'Library.sirius') == bodies(callee / 'Library.sirius')
    assert len(bodies(caller / 'Library.sirius')) == 15
    assert (caller / 'Library.sirius').read_bytes() != (callee / 'Library.sirius').read_bytes()
    print('PASS fan-out fixture: caller-first and callee-first have identical bodies')


def test_retry_trace():
    original = (ROOT / 'src/semantic.sirius').read_text(encoding='utf-8')
    assert instrument_semantic(original).count('RESULT_ATTEMPT ') == 1
    rejects(ValueError, lambda: instrument_semantic('unexpected checker'))
    # One discarded prefix of two nodes, then one saved prefix of five.
    rows = (b'RESULT_ATTEMPT 0 2 9 1 0 0\n'
            b'RESULT_ATTEMPT 1 4 4 -1 0 0\n'
            b'RESULT_ATTEMPT 0 5 9 2 0 0\n'
            b'RESULT_ATTEMPT 2 4 4 -1 0 0\n'
            b'RESULT_ATTEMPT 0 9 9 -1 5 1\n')
    result = summarize(rows)
    assert result == dict(attempts=5, completed=3, blocked=2, resumed=1,
                          completed_body_nodes=17, prefix_node_visits=19,
                          prepass_node_visits=26, replayed_prefix_nodes=2,
                          replayed_prepass_nodes=9), result
    rejects(ValueError, lambda: summarize(b'RESULT_ATTEMPT 0 2 9 1 8 1\n'))
    rejects(ValueError, lambda: summarize(b'invalid output\n'))
    print('PASS result-retry trace: restart and resumed prefix counts')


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
        test_annotated_benchmark(root)
        test_dependency_benchmark(root)
        test_retry_trace()
        test_windows_stack_probe(root)
        test_goldens(root)
        test_selection(root, cc)
        cache = BuildCache(cc)
        optimized = BuildCache(cc, optimize=True)
        optimized_audit = BuildCache(cc, optimize=True, audit_compiler=True)
        assert optimized.compiler_flags == ('-O2',) and not optimized.audit_compiler
        assert optimized_audit.compiler_flags == ('-O2', '-DSIRIUS_ARC_AUDIT') and optimized_audit.audit_compiler
        plain = cache.runtime()
        audited = cache.runtime(('-DSIRIUS_ARC_AUDIT',))
        profiled = cache.runtime(('-DSIRIUS_OWNERSHIP_PROFILE',))
        assert len({plain, audited, profiled, optimized.runtime(optimized.compiler_flags),
                    optimized_audit.runtime(optimized_audit.compiler_flags)}) == 5
        assert optimized.runtime() == plain
        assert audited == cache.runtime(('-DSIRIUS_ARC_AUDIT',))
        local = build_runtime(cc, root / 'audited.o', '-DSIRIUS_ARC_AUDIT')
        assert local.read_bytes() == audited.read_bytes()
    print('PASS tooling: fresh output, failure diagnostics, golden inventory, compiler selection, driver staging and runtime cache variants')


if __name__ == '__main__':
    main()
