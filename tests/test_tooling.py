#!/usr/bin/env python3
"""Regression checks for the Python harness itself, not the Sirius language."""
import os
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import build_runtime, run_list
from build_support import BuildCache, _manifest_entries, compiler_override, link_flags, register_compiler, require_cc
from build_modules import consumed_source_digests, digest, emission_config, emission_inputs
from benchmark_prepared_declarations import dependency_fixture, ordinary_fixture, ordinary_modules_fixture
from profile_result_retries import instrument_semantic, summarize
from benchmark_slot_promotion import pe_stack_reserve, windows_constrained_stack
from project_paths import ROOT
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_lexer import golden_fixtures


def rejects(error, action, diagnostic=None):
    try:
        action()
    except error as caught:
        if diagnostic is not None:
            assert diagnostic in str(caught), caught
    else:
        raise AssertionError(f'Expected {error.__name__}')


def test_manifest_entries(root):
    output = root / 'manifest-check.c'
    manifest = Path(str(output) + '.modules')
    manifest.write_text('Lib\t.module.1.c\nMain\t.module.0.c\n', encoding='utf-8')
    bodies = [(owner, Path(str(output) + suffix)) for owner, suffix in
              [('Lib', '.module.1.c'), ('Main', '.module.0.c')]]
    assert _manifest_entries(output, manifest) == bodies
    for owner, path in bodies:
        (root / f'{owner}.sirius').write_text(owner, encoding='utf-8')
        path.write_text(owner, encoding='utf-8')
    for suffix in ('', '.shared.h', '.dispatch.c', '.literals.c'):
        Path(str(output) + suffix).write_text(suffix or 'entry', encoding='utf-8')
    for path in (output, Path(str(output) + '.literals.c'), *(path for _, path in bodies)):
        Path(str(path) + '.literal-meta').write_bytes(b'metadata')
    for path in (output, *(path for _, path in bodies)):
        Path(str(path) + '.function-meta').write_bytes(b'metadata')
    for path in (output, Path(str(output) + '.dispatch.c'), *(path for _, path in bodies)):
        Path(str(path) + '.dispatch-meta').write_bytes(b'metadata')
    for path in (output, Path(str(output) + '.shared.h'), Path(str(output) + '.dispatch.c'),
                 Path(str(output) + '.literals.c'), *(path for _, path in bodies)):
        Path(str(path) + '.build-meta').write_bytes(b'metadata')

    read_text = Path.read_text
    reads = []
    def tracked_read(path, *args, **kwargs):
        if path == manifest:
            reads.append(path)
            assert len(reads) == 1, 'manifest read more than once'
        return read_text(path, *args, **kwargs)
    with patch.object(Path, 'read_text', tracked_read):
        sources, units = emission_inputs(root, output)
    assert set(sources) == {str(root / 'Lib.sirius'), str(root / 'Main.sirius')}
    assert all(str(path) in units for _, path in bodies) and reads == [manifest]


def test_emission_context(root):
    compiler = root / 'context-compiler'
    compiler.write_bytes(b'compiler one')
    generated = root / 'output.c'
    environment = {'TOKEN': 'private-value', 'CODEX_TOOL_CALL_ID': 'first', 'OTHER': 'x'}
    def config(**changes):
        values = dict(compiler=compiler, root=root, entry='Main', flags=['--loan-audit'],
                      generated=generated, cwd=root, environment=environment)
        values.update(changes)
        return emission_config(**values)
    original = config()
    assert original == config(environment=dict(reversed(list(environment.items()))))
    assert 'private-value' not in repr(original)
    for changed in (dict(root=root / 'other'), dict(entry='Other'), dict(flags=[]),
                    dict(generated=root / 'other.c'), dict(cwd=root / 'other'),
                    dict(compiler_inputs_complete=True),
                    dict(environment={**environment, 'TOKEN': 'different'}),
                    dict(environment={**environment, 'CODEX_TOOL_CALL_ID': 'second'}),
                    dict(environment={'TOKEN': 'private-value'})):
        assert config(**changed) != original, changed
    compiler.write_bytes(b'compiler two')
    assert config() != original
    dependency = root / 'compiler-dependency'
    dependency.write_bytes(b'first')
    with_input = config(compiler_inputs=[dependency])
    assert with_input != config()
    dependency.write_bytes(b'second')
    assert config(compiler_inputs=[dependency]) != with_input
    dependency.unlink()
    rejects(OSError, lambda: config(compiler_inputs=[dependency]))
    print('PASS split emission context captures compiler, paths, flags and full environment')


def test_staged_module_sources(root):
    output = root / 'staged.c'
    receipt = Path(str(output) + '.module-sources')
    source = root / 'Main.sirius'
    content = '# été\r\n'.encode() + b'\x00'
    source.write_bytes(content)
    bodies = [('Main', Path(str(output) + '.module.0.c'))]
    header = b'sirius-module-sources-v1\n'
    frame = b'4:Main' + str(len(content)).encode() + b':' + content
    receipt.write_bytes(header + frame)
    assert consumed_source_digests(root, output, bodies) == {str(source): digest(source)}
    for data in (b'bad header' + frame, header, header + frame[:-1],
                 header + frame * 2, header + frame.replace(b'Main', b'Fake'),
                 header + b'04:Main0:'):
        receipt.write_bytes(data)
        rejects(RuntimeError, lambda: consumed_source_digests(root, output, bodies))
    receipt.unlink()
    rejects(RuntimeError, lambda: consumed_source_digests(root, output, bodies))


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
    companions = [Path(str(output) + '.shared.h'), Path(str(output) + '.dispatch.c')]
    split_command = [compiler, '--warnings-as-errors', '--split-dispatch', source, output]
    for path in [output, *companions]:
        path.write_bytes(b'old')
    with patch('build_support.subprocess.run', return_value=ok):
        rejects(RuntimeError, lambda: run_list(split_command), 'without producing nonempty C')
    assert all(not path.exists() for path in [output, *companions])
    def generate_split(*args, **kwargs):
        for path in [output, *companions]:
            path.write_bytes(b'fresh')
        return ok
    with patch('build_support.subprocess.run', side_effect=generate_split):
        assert run_list(split_command, check=True) is ok
    assert all(path.read_bytes() == b'fresh' for path in [output, *companions])
    manifest = Path(str(output) + '.modules')
    literals = Path(str(output) + '.literals.c')
    literal_metadata = [Path(str(output) + '.literal-meta'), Path(str(literals) + '.literal-meta')]
    function_metadata = Path(str(output) + '.function-meta')
    object_manifest = Path(str(output) + '.objects.json')
    object_manifest.write_text('old object plan', encoding='utf-8')
    module_command = [compiler, '--warnings-as-errors', '--split-modules', '--compile-modules', root, 'Main', output]
    for path in [output, *companions, manifest, literals]:
        path.write_bytes(b'old')
    with patch('build_support.subprocess.run', return_value=ok):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    assert all(path.read_bytes() == b'old' for path in [output, *companions, manifest, literals])
    assert object_manifest.read_text(encoding='utf-8') == 'old object plan'
    bodies = [Path(str(output) + f'.module.{i}.c') for i in range(2)]
    unrelated = Path(str(output) + '.module.7.c')
    unrelated.write_bytes(b'keep')
    def generate_modules(args, *rest, body_data=(b'body 0', b'body 1'), literal_data=b'literals',
                         manifest_data='Main\t.module.0.c\nLib\t.module.1.c\n', **kwargs):
        staged = Path(args[-1])
        assert staged.name == output.name and staged.parent != output.parent
        staged_bodies = [Path(str(staged) + f'.module.{i}.c') for i in range(2)]
        assert all(not path.exists() for path in staged_bodies)
        for path in [staged, Path(str(staged) + '.shared.h'), Path(str(staged) + '.dispatch.c')]:
            path.write_bytes(b'fresh')
        Path(str(staged) + '.modules').write_text(manifest_data, encoding='utf-8')
        if literal_data is not None:
            Path(str(staged) + '.literals.c').write_bytes(literal_data)
        for path in (Path(str(staged) + '.literal-meta'), Path(str(staged) + '.literals.c.literal-meta')):
            path.write_bytes(b'metadata')
        Path(str(staged) + '.function-meta').write_bytes(b'function metadata')
        for path in (staged, Path(str(staged) + '.dispatch.c')):
            Path(str(path) + '.dispatch-meta').write_bytes(b'dispatch metadata')
        for path in (staged, Path(str(staged) + '.shared.h'), Path(str(staged) + '.dispatch.c'), Path(str(staged) + '.literals.c')):
            Path(str(path) + '.build-meta').write_bytes(b'build metadata')
        for path, data in zip(staged_bodies, body_data):
            if data is not None:
                path.write_bytes(data)
                Path(str(path) + '.literal-meta').write_bytes(b'metadata')
                Path(str(path) + '.function-meta').write_bytes(b'function metadata')
                Path(str(path) + '.dispatch-meta').write_bytes(b'dispatch metadata')
                Path(str(path) + '.build-meta').write_bytes(b'build metadata')
        return ok
    published = []
    replace = os.replace
    def record_replace(source, target):
        assert not manifest.exists()
        published.append(Path(target))
        replace(source, target)
    with patch('build_support.subprocess.run', side_effect=generate_modules), \
         patch('build_support.os.replace', side_effect=record_replace):
        assert run_list(module_command, check=True) is ok
    assert published[-1] == manifest
    assert not object_manifest.exists()
    assert [path.read_bytes() for path in bodies] == [b'body 0', b'body 1']
    assert all(path.read_bytes() == b'metadata' for path in literal_metadata)
    assert all(Path(str(path) + '.literal-meta').read_bytes() == b'metadata' for path in bodies)
    assert function_metadata.read_bytes() == b'function metadata'
    assert all(Path(str(path) + '.function-meta').read_bytes() == b'function metadata' for path in bodies)
    assert all(Path(str(path) + '.dispatch-meta').read_bytes() == b'dispatch metadata'
               for path in (output, Path(str(output) + '.dispatch.c'), *bodies))
    assert all(Path(str(path) + '.build-meta').read_bytes() == b'build metadata'
               for path in (output, *companions, literals, *bodies))
    assert unrelated.read_bytes() == b'keep'
    def missing_body_metadata(*args, **kwargs):
        result = generate_modules(*args, **kwargs)
        Path(str(Path(args[0][-1])) + '.module.0.c.literal-meta').unlink()
        return result
    with patch('build_support.subprocess.run', side_effect=missing_body_metadata):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    def missing_body_function_metadata(*args, **kwargs):
        result = generate_modules(*args, **kwargs)
        Path(str(Path(args[0][-1])) + '.module.0.c.function-meta').unlink()
        return result
    with patch('build_support.subprocess.run', side_effect=missing_body_function_metadata):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    def missing_body_dispatch_metadata(*args, **kwargs):
        result = generate_modules(*args, **kwargs)
        Path(str(Path(args[0][-1])) + '.module.0.c.dispatch-meta').unlink()
        return result
    with patch('build_support.subprocess.run', side_effect=missing_body_dispatch_metadata):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    def missing_body_build_metadata(*args, **kwargs):
        result = generate_modules(*args, **kwargs)
        Path(str(Path(args[0][-1])) + '.module.0.c.build-meta').unlink()
        return result
    with patch('build_support.subprocess.run', side_effect=missing_body_build_metadata):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    assert manifest.read_text(encoding='utf-8') == 'Main\t.module.0.c\nLib\t.module.1.c\n'
    with patch('build_support.subprocess.run', return_value=fail):
        assert run_list(module_command) is fail
    assert manifest.read_text(encoding='utf-8') == 'Main\t.module.0.c\nLib\t.module.1.c\n'
    for literal_data in (None, b''):
        with patch('build_support.subprocess.run', side_effect=lambda *a, **k: generate_modules(*a, literal_data=literal_data, **k)):
            rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    # A prior body's presence must never make an incomplete new build pass.
    with patch('build_support.subprocess.run', side_effect=lambda *a, **k: generate_modules(*a, body_data=(b'new', None), **k)):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    assert bodies[1].read_bytes() == b'body 1'
    assert manifest.read_text(encoding='utf-8') == 'Main\t.module.0.c\nLib\t.module.1.c\n'
    with patch('build_support.subprocess.run', side_effect=lambda *a, **k: generate_modules(*a, body_data=(b'new', b''), **k)):
        rejects(RuntimeError, lambda: run_list(module_command), 'without producing nonempty C')
    for bad_manifest in ('Main\t.module.0.c\nMain\t.module.1.c\n',
                         'Main\t.module.0.c\nLib\t.module.0.c\n',
                         'Main\t../source.sirius\n', 'Main\t.module.00.c\n',
                         'Main\t.module.m1_1_2_3_4.c\n', 'bad row\n'):
        with patch('build_support.subprocess.run', side_effect=lambda *a, **k: generate_modules(*a, manifest_data=bad_manifest, **k)):
            rejects(RuntimeError, lambda: run_list(module_command), 'Invalid compiler module manifest')
    # A failed publication must not leave a manifest describing mixed outputs.
    def fail_replace(source, target):
        if Path(target) == bodies[0]:
            raise OSError('publication failed')
        replace(source, target)
    with patch('build_support.subprocess.run', side_effect=generate_modules), \
         patch('build_support.os.replace', side_effect=fail_replace):
        rejects(OSError, lambda: run_list(module_command), 'publication failed')
    assert not manifest.exists()
    assert unrelated.read_bytes() == b'keep'
    # Check every candidate for input aliasing before removing any output.
    bodies[0].write_bytes(b'input')
    output.write_bytes(b'keep output')
    alias_command = [compiler, '--split-modules', '--compile-modules', bodies[0], 'Main', output]
    with patch('build_support.subprocess.run', return_value=ok):
        rejects(ValueError, lambda: run_list(alias_command), 'aliases an input')
    assert bodies[0].read_bytes() == b'input' and output.read_bytes() == b'keep output'
    body_metadata = Path(str(bodies[0]) + '.literal-meta')
    body_metadata.write_bytes(b'input')
    alias_command = [compiler, '--split-modules', '--compile-modules', body_metadata, 'Main', output]
    with patch('build_support.subprocess.run', return_value=ok):
        rejects(ValueError, lambda: run_list(alias_command), 'aliases an input')
    assert body_metadata.read_bytes() == b'input' and output.read_bytes() == b'keep output'
    literals.write_bytes(b'input')
    alias_command = [compiler, '--split-modules', '--compile-modules', literals, 'Main', output]
    with patch('build_support.subprocess.run', return_value=ok):
        rejects(ValueError, lambda: run_list(alias_command), 'aliases an input')
    assert literals.read_bytes() == b'input' and output.read_bytes() == b'keep output'
    output.write_bytes(b'fresh C')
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
    links = []
    dummy_runtime = root / 'plain' / 'runtime.o'
    audit_runtime = root / 'audit' / 'runtime.o'

    def translate(command, *, timeout=None):
        calls.append((command, timeout))
        Path(command[-1]).write_bytes(b'fresh generated C')

    def link(_cc, generated, output, _runtime, **kwargs):
        assert generated.read_bytes() == b'fresh generated C'
        links.append(kwargs['extra_flags'])
        output.write_bytes(b'driver')

    with patch.dict(os.environ, {'SIRIUS_COMPILER': python,
                                 'SIRIUS_REWRITE_COMPILER': 'nonexistent-old-override'}), \
         patch.object(cache, 'rewrite_compiler', side_effect=AssertionError('built default compiler')), \
         patch.object(cache, 'runtime', side_effect=lambda flags: audit_runtime if flags else dummy_runtime) as runtime, \
         patch('build_support.link_flags', return_value=()), \
         patch('build_support.execute', side_effect=translate), \
         patch('build_support.compile_c', side_effect=link):
        chosen = compiler_override()
        assert chosen == Path(python)
        assert cache.rewrite_driver('tooling-main', ENTRY, extra_modules=MODULES) == chosen
        driver = cache.rewrite_driver('tooling-verifier', DRIVERS / 'ir_test_driver.sirius',
                                      extra_modules=MODULES, translation_timeout=90)
        assert driver.read_bytes() == b'driver'
        assert len(calls) == 1 and Path(calls[0][0][0]) == chosen and calls[0][0][1] == '--compile-modules'
        assert calls[0][1] == 90
        assert '.build' not in driver.parts  # no persistent override driver cache
        variant = cache.rewrite_driver('tooling-verifier', DRIVERS / 'ir_test_driver.sirius',
                                       extra_modules=MODULES, extra_flags=('-DTEST_VARIANT',))
        assert variant != driver and len(calls) == 2
        assert cache.rewrite_driver('tooling-verifier', DRIVERS / 'ir_test_driver.sirius',
                                    extra_modules=MODULES, extra_flags=('-DTEST_VARIANT',)) == variant
        assert len(calls) == 2 and links == [(), ('-DTEST_VARIANT',)]
        audited_driver = cache.rewrite_driver('tooling-verifier', DRIVERS / 'ir_test_driver.sirius',
                                              extra_modules=MODULES, runtime_flags=('-DTEST_AUDIT',))
        assert audited_driver not in (driver, variant) and len(calls) == 3
        assert runtime.call_args.args == (('-DTEST_AUDIT',),)
        rejects(ValueError, lambda: cache.rewrite_driver('tooling-duplicate',
                DRIVERS / 'ir_test_driver.sirius', extra_modules=(MODULES[0], MODULES[0])), 'Duplicate')
    with patch.dict(os.environ, {'SIRIUS_COMPILER': '', 'SIRIUS_REWRITE_COMPILER': python}):
        assert compiler_override() == Path(python)


def test_cache_coordination(root):
    worker = root / 'cache_worker.py'
    worker.write_text('''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import build_support
build_support.link_flags = lambda cc: ()
root, key, name = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
cache = object.__new__(build_support.BuildCache)
cache.cc, cache.toolchain = 'fake', 'test-toolchain'
(root / (name + '.ready')).touch()
def build(output, folder):
    (root / (name + '.entered')).touch()
    output.write_bytes(b'partial')
    while not (root / 'release').exists():
        time.sleep(0.02)
    output.write_bytes(b'complete')
artifact = cache._artifact('test', (key.encode(),), 'artifact', build, cache_dir=root / 'cache')
assert artifact.read_bytes() == b'complete'
''', encoding='utf-8')

    def wait_for(predicate):
        deadline = time.monotonic() + 30
        while not predicate():
            if time.monotonic() >= deadline:
                raise AssertionError('Timed out waiting for cache workers')
            time.sleep(0.02)

    def start(key, name):
        return subprocess.Popen([sys.executable, str(worker), str(ROOT / 'tools'), str(root), key, name],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    workers = []
    try:
        workers = [start('same', name) for name in ('one', 'two', 'three')]
        workers.append(start('different', 'other'))
        wait_for(lambda: all((root / (name + '.ready')).exists() for name in ('one', 'two', 'three', 'other')))
        wait_for(lambda: (root / 'other.entered').exists() and
                 any((root / (name + '.entered')).exists() for name in ('one', 'two', 'three')))
        # Neither in-progress result is visible in the content-addressed folders.
        assert not list((root / 'cache').rglob('artifact')) or all(
            'building-' in str(path) for path in (root / 'cache').rglob('artifact'))
        (root / 'release').touch()
        for process in workers:
            stdout, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, (stdout, stderr)
        assert sum((root / (name + '.entered')).exists() for name in ('one', 'two', 'three')) == 1
        (root / 'release').unlink()
        crashed = start('crash', 'crashed')
        workers.append(crashed)
        wait_for(lambda: (root / 'crashed.entered').exists())
        crashed.terminate()
        crashed.communicate(timeout=30)
        retry = start('crash', 'retry')
        workers.append(retry)
        wait_for(lambda: (root / 'retry.entered').exists())
        (root / 'release').touch()
        stdout, stderr = retry.communicate(timeout=30)
        assert retry.returncode == 0, (stdout, stderr)
    finally:
        for process in workers:
            if process.poll() is None:
                process.kill()
                process.communicate()
    print('PASS cache coordination: one build per key, independent keys and recovery after termination')


def test_driver_translation_timeout(root):
    worker = root / 'timeout_worker.py'
    source = root / 'timeout_driver.sirius'
    source.write_text('driver', encoding='utf-8')
    worker.write_text('''
import subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import build_support
root, mode = Path(sys.argv[2]), sys.argv[3]
build_support.compiler_override = lambda: Path(sys.executable)
build_support.override_cache_dir = lambda: root / 'timeout-cache'
build_support.link_flags = lambda cc: ()
def translate(command, **kwargs):
    if mode == 'hang':
        return subprocess.run([sys.executable, '-c', 'import time; time.sleep(20)'], **kwargs)
    Path(command[-1]).write_bytes(b'generated')
    return subprocess.CompletedProcess(command, 0, '', '')
def link(cc, source, output, runtime, **kwargs):
    output.write_bytes(b'complete')
build_support.run_command = translate
build_support.compile_c = link
cache = object.__new__(build_support.BuildCache)
cache.cc, cache.toolchain = 'fake', 'test-toolchain'
cache.runtime = lambda flags: root / 'runtime' / 'runtime.o'
try:
    artifact = cache.rewrite_driver('timeout', root / 'timeout_driver.sirius', translation_timeout=0.2)
except subprocess.TimeoutExpired:
    assert mode == 'hang'
else:
    assert mode == 'retry' and artifact.read_bytes() == b'complete'
''', encoding='utf-8')
    for mode in ('hang', 'retry'):
        result = subprocess.run([sys.executable, str(worker), str(ROOT / 'tools'), str(root), mode],
                                capture_output=True, timeout=15)
        assert result.returncode == 0, (mode, result.stdout, result.stderr)
    print('PASS driver translation timeout: timed-out build releases lock and retry succeeds')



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
        with patch('benchmark_slot_promotion.run', side_effect=link), \
             patch('benchmark_slot_promotion.link_flags', side_effect=lambda cc, stack_reserve_bytes: (str(stack_reserve_bytes),)), \
             patch('benchmark_slot_promotion.subprocess.run', side_effect=execute):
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
                         (ROOT / 'tests/test_layout.py', [])):
        result = subprocess.run([sys.executable, '-O', str(script), *args], capture_output=True, timeout=30)
        assert result.returncode != 0 and b'require Python assertions' in result.stderr, result
    print('PASS assertion guard: runner and direct suite reject optimized Python')
    cc = require_cc()
    with tempfile.TemporaryDirectory(prefix='sirius-tooling-') as td:
        root = Path(td)
        test_manifest_entries(root)
        test_emission_context(root)
        test_staged_module_sources(root)
        test_fresh_output(root)
        test_annotated_benchmark(root)
        test_dependency_benchmark(root)
        test_retry_trace()
        test_windows_stack_probe(root)
        test_goldens(root)
        test_selection(root, cc)
        test_cache_coordination(root)
        test_driver_translation_timeout(root)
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
