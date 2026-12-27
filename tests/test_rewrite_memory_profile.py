#!/usr/bin/env python3
"""Compare byte accounting to independent allocator calls and ARC."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import require_assertions
from build_support import C_FLAGS, link_flags, require_cc
from benchmark_memory import MEMORY, parse_memory
from benchmark_escape import run
from benchmark_static_literals import STATIC
from project_paths import executable_path
from rewrite_paths import DRIVERS, RUNTIME


def main():
    require_assertions()
    cc = require_cc()
    with tempfile.TemporaryDirectory(prefix='rewrite-memory-profile-') as td:
        binary = executable_path(Path(td) / 'probe')
        for abi in ((), STATIC):
            for audit in ((), ('-DSIRIUS_ARC_AUDIT',)):
                run([cc, *C_FLAGS, *abi, *audit, *MEMORY, '-I', RUNTIME,
                     DRIVERS / 'memory_profile.c', *link_flags(cc), '-o', binary])
                result = subprocess.run([binary], capture_output=True, timeout=60,
                                        env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1'))
                assert result.returncode == 0 and not result.stdout, result
                memory, rest = parse_memory(result.stderr)
                assert rest == (b'Sirius ARC audit: clean exit\n' if audit else b''), rest
                assert memory['peak'] > 0 and not memory['live'], memory
                assert all(m['allocs'] or m['resizes'] for m in memory['kinds'].values()), memory
                for invalid in (result.stderr + result.stderr, result.stderr.splitlines()[0] + b'\n'):
                    try:
                        parse_memory(invalid)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('accepted invalid memory report')
    print('PASS requested byte profile: both ABIs, independent allocator ledger and ARC')


if __name__ == '__main__':
    main()
