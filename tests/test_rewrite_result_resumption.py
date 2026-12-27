#!/usr/bin/env python3
"""Resuming an inferred body transfers its type/reference prefix buffers."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_prepared_declarations import dependency_fixture
from benchmark_ownership import parse_profile
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, execute, register_compiler, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    flags = ARC_FLAGS + ('-DSIRIUS_OWNERSHIP_PROFILE',)
    with tempfile.TemporaryDirectory(prefix='rewrite-result-resumption-') as td:
        root = Path(td)
        generated = root / 'compiler.c'
        execute([compiler, '--compile-modules', ROOT / 'src', 'main', generated])
        profiled = executable_path(root / 'profiled')
        compile_c(cache.cc, generated, profiled, cache.runtime(flags), extra_flags=flags)
        register_compiler(profiled, audited=True)
        counts = []
        for callee_first in (True, False):
            fixture = root / ('control' if callee_first else 'fanout')
            fixture.mkdir()
            expected = dependency_fixture(fixture, 4, 12, 64, callee_first)
            c = fixture / 'program.c'
            result = run_command([profiled, '--compile-modules', fixture, 'Main', c], capture_output=True, timeout=120)
            assert result.returncode == 0 and not result.stdout, result
            counts.append(parse_profile(result.stderr))
            binary = executable_path(fixture / 'program')
            compile_c(cache.cc, c, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
            result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result
        control, fanout = counts
        # Same bodies, different declaration order. Allow modest unrelated
        # compiler changes, but not a clone of each saved prefix on resume.
        # The previous implementation copied over 26,000 additional elements.
        assert fanout['i64_copied'] <= control['i64_copied'] + 1024, counts
        assert fanout['i64_clone'] <= control['i64_clone'] + 8, counts
    print('PASS result resumption: owned prefixes, bounded CoW, native results and compiler ARC')


if __name__ == '__main__':
    main()
