#!/usr/bin/env python3
"""Lexical lifetime metadata, deterministic scope drops, native ARC and CoW."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME_C, compile_rewrite_c


def run(command):
    result = run_command([str(x) for x in command], capture_output=True, timeout=240)
    assert result.returncode == 0, (command, result.returncode, result.stdout, result.stderr)
    return result


def compare(compiler, cc, root, source, expected, audit, profile):
    measurements = []
    generated = root / 'program.c'
    binary = executable_path(root / 'program')
    for flag in (['--conservative-ownership'], ['--scope-drops'], []):
        run([compiler, *flag, source, generated])
        compile_rewrite_c(cc, generated, binary, audit)
        result = run([binary])
        assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
        compile_rewrite_c(cc, generated, binary, profile)
        result = run([binary])
        assert normalize_newlines(result.stdout) == expected, result
        counts, peak = result.stderr.splitlines()
        prefix = b'S_OWNERSHIP_PEAK live_buffers='
        assert peak.startswith(prefix), peak
        measurements.append((parse_profile(counts + b'\n'), int(peak[len(prefix):])))
    return measurements


def main():
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-lexical-') as tmp:
        root = Path(tmp)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audit, ['-DSIRIUS_ARC_AUDIT']),
                            (profile, ['-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'])):
            build_runtime(cc, path, *flags)
        expected = b'11\n22\n11\n22\n11\n22\n8\nleft\n8\n6\n9\n1\n1\n2\n'
        (normal, p0), (scoped, p1), (early, p2) = compare(
            compiler, cc, root, DRIVERS / 'scope_drops.sirius', expected, audit, profile)
        assert scoped['i64_clone'] == 1 and scoped['dict_clone'] == 0, scoped
        assert normal['i64_clone'] > scoped['i64_clone'] and normal['dict_clone'] > scoped['dict_clone'], (normal, scoped)
        print(f'PASS lexical branches, nested loops, match, return, optional, snapshot: '
              f'array clones {normal["i64_clone"]} -> {scoped["i64_clone"]}; '
              f'dict clones {normal["dict_clone"]} -> {scoped["dict_clone"]}; peak {p0} -> {p1}')
        # Equal allocations, independent lexical blocks; conservative mode retains each
        # dead block's buffer until function return. No last-use pass needed.
        source = root / 'peak.sirius'
        source.write_text('def main() -> i64\n\tvar total = 0\n' + ''.join(
            f'\tif true\n\t\tlet a{i} = [1, 2, 3, 4]\n\t\ttotal += len(a{i})\n' for i in range(64))
            + '\tprint(total)\n\treturn 0\n', encoding='utf-8')
        (normal, p0), (scoped, p1), (early, p2) = compare(compiler, cc, root, source, b'256\n', audit, profile)
        assert normal == scoped == early, (normal, scoped, early)
        assert (p0, p1, p2) == (64, 1, 1), (p0, p1, p2)
        print('PASS 64 disjoint lexical blocks: peak buffers 64 -> 1, all counters unchanged')
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'lexical_ir.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        direct_c = root / 'direct.c'
        run([driver, direct_c])
        direct = executable_path(root / 'direct')
        compile_rewrite_c(cc, direct_c, direct, audit)
        result = run([direct])
        assert (result.stdout, result.stderr) == (b'', b''), result
        print('PASS exact edge plans, stable source origins, shadow/iteration lifetimes, malformed metadata')
        print('PASS compact empty clears at entry and branch targets; preserve maybe-owned joins/backedges and shrink slot intervals')
        print('PASS empty backward trampolines, inert Nops, preserved fallthrough jumps and cycles')
        # Source-invalid lexical access remains an error in the opt-in mode.
        source.write_text('def main() -> i64\n\tif true\n\t\tlet x = [1]\n\treturn len(x)\n', encoding='utf-8')
        result = run_command([str(compiler), '--scope-drops', str(source), str(root / 'bad.c')], capture_output=True, timeout=240)
        assert result.returncode == 1 and not (root / 'bad.c').exists(), result
        print('PASS invalid escaped binding rejected')


if __name__ == '__main__':
    main()
