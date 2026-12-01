#!/usr/bin/env python3
"""Validate counter semantics and native benchmark fixtures at small sizes."""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import C_FLAGS, execute, link_flags, require_cc
from project_paths import ROOT, executable_path
from rewrite_paths import DRIVERS, RUNTIME, RUNTIME_C


def main():
    cc = require_cc()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        binary = executable_path(root / 'control')
        for profile in (False, True):
            flags = ['-DSIRIUS_ARC_AUDIT']
            if profile:
                flags += ['-DSIRIUS_OWNERSHIP_PROFILE', '-DS_DICT_PROFILE']
            execute([cc, *C_FLAGS, *flags, '-I', str(RUNTIME),
                     str(DRIVERS / 'ownership_profile.c'), str(RUNTIME_C),
                     *link_flags(cc), '-o', str(binary)])
            result = subprocess.run([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and not result.stdout, result
            if not profile:
                assert not result.stderr, result
                continue
            lines = result.stderr.splitlines()
            assert len(lines) == 2, result
            counts = parse_profile(next(line for line in lines if line.startswith(b'S_OWNERSHIP_PROFILE ')))
            expected = {
                'alloc_calls': 18, 'realloc_calls': 4,
                'i64_new': 3, 'i64_retain': 2, 'i64_release': 5, 'i64_free': 3,
                'i64_clone': 2, 'i64_copied': 5, 'i64_grow': 2,
                'array_new': 3, 'array_retain': 2, 'array_release': 5, 'array_free': 3,
                'array_clone': 2, 'array_copied': 5, 'array_grow': 2,
                'dict_new': 2, 'dict_retain': 1, 'dict_release': 3, 'dict_free': 2,
                'dict_clone': 1, 'dict_copied': 2, 'dict_grow': 0,
                'string_new': 1, 'string_retain': 1, 'string_release': 2, 'string_free': 1,
            }
            assert counts == expected, (counts, expected)
            dictionary = next(line for line in lines if line.startswith(b'S_DICT_PROFILE '))
            old = dict(part.split(b'=') for part in dictionary.split()[1:])
            assert int(old[b'clone']) == counts['dict_clone']
            assert int(old[b'cloned_entries']) == counts['dict_copied']
        print('PASS ownership profile: unique/shared runtime paths, legacy dictionary counter agreement', flush=True)
        execute([sys.executable, str(ROOT / 'tools/benchmark_rewrite_ownership.py'),
                 '--sizes', '8', '16', '--repeats', '1', '--optimization', '0',
                 '--json', str(root / 'report.json')])
        print('PASS ownership benchmark: seven native workloads, two sizes, ARC and deterministic profiles', flush=True)


if __name__ == '__main__':
    main()
