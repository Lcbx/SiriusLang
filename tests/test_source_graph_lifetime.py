#!/usr/bin/env python3
"""Processed source units can die before lowering the rest of the graph."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_prepared_declarations import ordinary_modules_fixture
from benchmark_memory import MEMORY, parse_memory
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import run_command


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    flags = ARC_FLAGS + MEMORY
    with tempfile.TemporaryDirectory(prefix='source-graph-lifetime-') as td:
        root = Path(td)
        for source in MODULES:
            shutil.copyfile(source, root / source.name)
        shutil.copyfile(DRIVERS / 'source_graph_lifetime.sirius', root / 'Driver.sirius')
        generated = root / 'driver.c'
        execute([compiler, '--compile-modules', root, 'Driver', generated])
        binary = executable_path(root / 'driver')
        compile_c(cache.cc, generated, binary, cache.runtime(flags), extra_flags=flags)
        fixture = root / 'fixture'
        fixture.mkdir()
        ordinary_modules_fixture(fixture, 16, 32)
        peaks = {}
        for mode in ('unique', 'shared'):
            result = run_command([binary, fixture, mode], capture_output=True, timeout=120,
                                 env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1'))
            assert result.returncode == 0 and normalize_newlines(result.stdout) == b'513\n', result
            memory, other = parse_memory(result.stderr)
            assert other.rstrip() == b'Sirius ARC audit: clean exit', other
            peaks[mode] = memory['peak']
        # Same fixture, runtime, and allocation hooks; avoid an absolute
        # byte budget tied to host pointer size or managed header layout.
        assert peaks['unique'] * 100 <= peaks['shared'] * 90, peaks
    print('PASS source graph lifetime: unique versus shared peak, snapshot preservation, ARC', peaks)


if __name__ == '__main__':
    main()
