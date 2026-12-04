#!/usr/bin/env python3
"""Validate counter semantics and native benchmark fixtures at small sizes."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, ENTRY, MODULES, RUNTIME, RUNTIME_C, compile_rewrite_c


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
        override = os.environ.get('SIRIUS_REWRITE_COMPILER')
        compiler = Path(override).resolve() if override else BuildCache(cc).rewrite_driver(
            'restart-compiler', ENTRY, extra_modules=MODULES)
        execute([sys.executable, str(ROOT / 'tools/benchmark_rewrite_ownership.py'),
                 '--compiler', str(compiler), '--sizes', '8', '16', '--repeats', '1',
                 '--optimization', '0', '--json', str(root / 'report.json')])
        rows = json.loads((root / 'report.json').read_text())['rows']
        assert len(rows) == 14, rows
        for row in rows:
            case, n, counts = row['case'], row['n'], row['counts']
            kind = ('i64' if case in ('array_i64', 'array_shared') else
                    'dict' if case.startswith('dict') else 'array')
            shared = case in ('array_shared', 'dict_shared')
            assert counts[kind + '_clone'] == (n if shared else 0), row
            assert counts[kind + '_copied'] == (n * (n - 1) // 2 if shared else 0), row
            if not shared and case != 'aggregate':
                assert counts[kind + '_retain'] == 0, row
        print('PASS accumulation: zero clones for five unshared cases; exact shared clone counts', flush=True)
        generated = root / 'updates.c'
        execute([str(compiler), str(DRIVERS / 'consuming_updates.sirius'), str(generated)])
        audited = root / 'audit.o'
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        compile_rewrite_c(cc, generated, binary, audited)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'PASS consuming updates\n', b''), result
        print('PASS consuming updates: argument reads, optional lookups, iteration snapshots, nonself/chained updates, managed elements', flush=True)
        execute([str(compiler), str(DRIVERS / 'field_updates.sirius'), str(generated)])
        compile_rewrite_c(cc, generated, binary, audited)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'0\nPASS field updates\n', b''), result
        print('PASS field updates: nested inline paths, generic/scalar containers, snapshots, sibling aliases, different roots, early returns, indexed fallback', flush=True)
        execute([str(compiler), str(DRIVERS / 'field_accumulation.sirius'), str(generated)])
        compile_rewrite_c(cc, generated, binary, audited)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        expected = b'PASS field accumulation\n'
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result
        profiled = root / 'profiled.o'
        execute([cc, *C_FLAGS, '-DSIRIUS_OWNERSHIP_PROFILE', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(profiled)])
        compile_rewrite_c(cc, generated, binary, profiled)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout)) == (0, expected), result
        counts = parse_profile(result.stderr)
        for kind in ('i64', 'array', 'dict'):
            # The first 32 updates are unique. Exactly one real snapshot
            # forces a clone, including a dictionary overwrite after sharing.
            assert counts[kind + '_clone'] == 1 and counts[kind + '_copied'] == 32, counts
        print('PASS nested field accumulation: exact one clone and 32 copied elements/entries per real snapshot', flush=True)


if __name__ == '__main__':
    main()
