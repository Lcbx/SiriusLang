#!/usr/bin/env python3
"""Decimal formatting boundaries, randomized libc comparison and ARC balance."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import require_assertions, run_command
from build_support import BuildCache, compile_c, require_cc
from benchmark_static_literals import PROFILE, STATIC, static_profile
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS


def main():
    require_assertions()
    cache = BuildCache(require_cc())
    with tempfile.TemporaryDirectory(prefix='rewrite-integer-format-') as td:
        binary = executable_path(Path(td) / 'probe')
        for abi in ((), STATIC):
            for audit in ((), ('-DSIRIUS_ARC_AUDIT',)):
                flags = (*abi, *audit, *PROFILE)
                compile_c(cache.cc, DRIVERS / 'integer_format.c', binary,
                          cache.runtime(flags), extra_flags=flags)
                env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1')
                result = run_command([str(binary)], capture_output=True, timeout=60, env=env)
                assert result.returncode == 0 and not result.stdout, result
                stderr = normalize_newlines(result.stderr)
                if audit:
                    clean = b'Sirius ARC audit: clean exit\n'
                    assert stderr.endswith(clean), stderr
                    stderr = stderr[:-len(clean)]
                counts, peak = static_profile(stderr)
                # 4 extrema + 20001 small values + 18 decimal transitions * 10 + random.
                expected = 120185
                assert counts['alloc_calls'] == counts['string_new'] == counts['string_free'] == expected, counts
                assert counts['string_release'] == expected and counts['string_retain'] == 0, counts
                assert peak == 1, peak
    print('PASS integer formatting: 120185 values per configuration, both ABIs, ordinary and exact ARC')


if __name__ == '__main__':
    main()
