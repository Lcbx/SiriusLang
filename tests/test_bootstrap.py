#!/usr/bin/env python3
"""Prove a clean, independent rewrite bootstrap with the public commands."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_command
from build_support import ARC_FLAGS, compile_c, require_cc, register_compiler
from project_paths import ROOT, executable_path, normalize_newlines


def run(command, cwd, env):
    result = run_command([str(x) for x in command], cwd=cwd, env=env,
                            capture_output=True, timeout=180)
    assert result.returncode == 0, (command, result.stdout, result.stderr)
    return result


def main():
    env = os.environ.copy()
    audited = env.get('SIRIUS_COMPILER_AUDIT') == '1'
    audit_arg = ['--audit-compiler'] if audited else []
    flags = ARC_FLAGS if audited else ()
    for key in ('SIRIUS_COMPILER', 'SIRIUS_REWRITE_COMPILER', 'SIRIUS_COMPILER_AUDIT', 'PYTHONPATH'):
        env.pop(key, None)
    # Copy only active build inputs: no legacy compiler, runtime, runner or cache.
    with tempfile.TemporaryDirectory(prefix='rewrite-clean-bootstrap-') as td:
        root = Path(td)
        for name in ('src', 'runtime', 'bootstrap'):
            shutil.copytree(ROOT / name, root / name)
        tools = root / 'tools'
        tools.mkdir()
        for name in ('build_compiler.py', 'build_support.py', 'generate_bootstrap.py',
                     'bootstrap_support.py', 'project_paths.py', 'rewrite_paths.py'):
            shutil.copyfile(ROOT / 'tools' / name, tools / name)
        seed = root / 'bootstrap/compiler.c'
        original = seed.read_bytes()
        compiler = executable_path(root / 'sirius')
        run([sys.executable, tools / 'build_compiler.py', '--output', compiler, *audit_arg], root, env)
        result = run([sys.executable, tools / 'generate_bootstrap.py', '--check', *audit_arg], root, env)
        assert b'fixed point' in result.stdout and seed.read_bytes() == original
        register_compiler(compiler, audited=audited)
        generated = root / 'regenerated.c'
        run([compiler, '--compile-modules', root / 'src', 'main', generated], root, env)
        assert generated.read_bytes() == original
        # A compiler built from the regenerated seed must compile an actual program.
        rebuilt = executable_path(root / 'rebuilt')
        runtime = root / 'runtime'
        cc = require_cc()
        compile_c(cc, generated, rebuilt, runtime / 'sirius_rewrite_runtime.c', runtime_dir=runtime, extra_flags=flags)
        source = root / 'example.sirius'
        source.write_text('def main() -> i64\n\tvar a = [1, 2]\n\tlet saved = a\n\ta[!0] = 9\n\tprint(saved[!0])\n\tprint(a[!0])\n\treturn 0\n', encoding='utf-8')
        register_compiler(rebuilt, audited=audited)
        program_c = root / 'example.c'
        run([rebuilt, source, program_c], root, env)
        program = executable_path(root / 'example')
        compile_c(cc, program_c, program, runtime / 'sirius_rewrite_runtime.c', runtime_dir=runtime)
        assert normalize_newlines(run([program], root, env).stdout) == b'1\n9\n'
        assert not (root / 'rewrite').exists()
        print(f'PASS independent rewrite seed ({len(original)} bytes), clean fixed point, rebuilt native compiler')


if __name__ == '__main__':
    main()
