#!/usr/bin/env python3
"""Default backward liveness: native results, ARC, CoW and peak live buffers."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c


def run(command):
    return subprocess.run([str(x) for x in command], capture_output=True, check=True, timeout=240)


def compare(compiler, cc, root, source, expected, audited, profiled):
    measurements = []
    generated = root / 'program.c'
    program = executable_path(root / 'program')
    for flag in (['--conservative-ownership'], []):
        run([compiler, *flag, source, generated])
        compile_rewrite_c(cc, generated, program, audited)
        result = run([program])
        assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
        compile_rewrite_c(cc, generated, program, profiled)
        result = run([program])
        assert normalize_newlines(result.stdout) == expected, result
        counts, peak = result.stderr.splitlines()
        prefix = b'S_OWNERSHIP_PEAK live_buffers='
        assert peak.startswith(prefix), peak
        measurements.append((parse_profile(counts + b'\n'), int(peak[len(prefix):])))
    return measurements


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-early-drops-') as tmp:
        root = Path(tmp)
        audited, profiled = root / 'audit.o', root / 'profile.o'
        for path, flags in ((audited, ['-DSIRIUS_ARC_AUDIT']),
                            (profiled, ['-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'])):
            execute([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(path)])
        expected = b'16510\n6\nleft\nright\n34\nsome\nnone\ntrue\nboxbox\n'
        (before, peak_before), (after, peak_after) = compare(
            compiler, cc, root, DRIVERS / 'early_drops.sirius', expected, audited, profiled)
        # 128 loop-local aliases, dead before self-update, must no longer
        # force copies. Live snapshots still force the same one-entry clones.
        assert (before['i64_clone'], before['dict_clone']) == (129, 130), before
        for kind in ('i64', 'dict'):
            assert before[f'{kind}_copied'] == 8129, before
            assert after[f'{kind}_clone'] == after[f'{kind}_copied'] == 1, after
        print(f'PASS dead aliases: clones i64 {before["i64_clone"]} -> {after["i64_clone"]}, '
              f'dict {before["dict_clone"]} -> {after["dict_clone"]}; '
              f'peak buffers {peak_before} -> {peak_after}; snapshots intact')
        # Independent equal-allocation workload: no CoW at all. The only
        # difference is the lifetime of the 64 independently allocated buffers.
        # Many logical slots also exercise liveness beyond the first bitset word.
        source = root / 'peak.sirius'
        source.write_text('def main() -> i64\n\tvar total = 0\n' + ''.join(
            f'\tlet a{i} = [1, 2, 3, 4]\n\ttotal += len(a{i})\n' for i in range(64))
            + '\tprint(total)\n\treturn 0\n', encoding='utf-8')
        (before, peak_before), (after, peak_after) = compare(
            compiler, cc, root, source, b'256\n', audited, profiled)
        assert before == after, (before, after)
        assert before['i64_new'] == before['i64_free'] == 64 and before['i64_clone'] == 0, before
        assert (peak_before, peak_after) == (64, 1), (peak_before, peak_after)
        print(f'PASS independent allocation: peak buffers {peak_before} -> {peak_after}, all 27 counters unchanged')
        # Hand-built typed MIR: check exact insertion sites, repeated operand
        # deduplication, a loop-carried bit-63 slot, and a consumed input.
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'early_drops_ir.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        direct_c = root / 'direct.c'
        run([driver, direct_c])
        program = executable_path(root / 'direct')
        compile_rewrite_c(cc, direct_c, program, audited)
        result = run([program])
        assert (normalize_newlines(result.stdout), result.stderr) == (b'yy\nxx\nxx\nend\n', b''), result
        print('PASS direct MIR: loop backedge, packed bit 63, repeated operands and consumption')
        # A second typed MIR driver checks precise DupInit/MoveInit counts,
        # including a source live on one branch, a loop-carried source, and
        # explicit Drop. Audit both C variants, then compare their ARC counts.
        shutil.copyfile(DRIVERS / 'last_use_transfers_ir.sirius', root / 'Main.sirius')
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        normal_c, early_c = root / 'normal.c', root / 'early.c'
        run([driver, normal_c, early_c])
        expected = b'2\n1\n1\n2\n0\n2\nbranch\nbranch\nloop\nloop\nexplicit\naggregate\n'
        measurements = []
        for generated in (normal_c, early_c):
            compile_rewrite_c(cc, generated, program, audited)
            result = run([program])
            assert (normalize_newlines(result.stdout), result.stderr) == (expected, b''), result
            compile_rewrite_c(cc, generated, program, profiled)
            result = run([program])
            assert normalize_newlines(result.stdout) == expected, result
            counts, peak = result.stderr.splitlines()
            measurements.append(parse_profile(counts + b'\n'))
        before, after = measurements
        for kind in ('i64', 'dict'):
            assert (before[f'{kind}_retain'], after[f'{kind}_retain']) == (2, 1), measurements
            assert (before[f'{kind}_clone'], after[f'{kind}_clone']) == (2, 1), measurements
            assert after[f'{kind}_copied'] == 1, measurements
        assert (before['string_retain'], after['string_retain']) == (13, 2), measurements
        assert (before['string_release'], after['string_release']) == (18, 7), measurements
        print('PASS last-use transfers: six moves, five live copies; aggregate credits moved, snapshots intact')
        # Edge cleanup must run before either branch's update, including
        # OptionalDefault's present edge. One live fallback snapshot remains.
        expected = b'1\n1\n2\n2\n1\n1\n10\n10\n20\n9\n2\n7\n2\n1\n2\n42\n'
        (before, peak_before), (after, peak_after) = compare(
            compiler, cc, root, DRIVERS / 'edge_drops.sirius', expected, audited, profiled)
        assert (before['i64_clone'], after['i64_clone']) == (4, 1), (before, after)
        assert (before['dict_clone'], after['dict_clone']) == (3, 0), (before, after)
        assert after['i64_copied'] == 1 and after['dict_copied'] == 0, after
        assert (peak_before, peak_after) == (3, 2), (peak_before, peak_after)
        print('PASS edge-specific cleanup: both branch directions, optional default, unused parameter, snapshot')
        # Boolean ShortCircuit has scalar operands/result, but a managed
        # value used only in its right-hand expression can die on the skip edge.
        source.write_text('''def choose(flag: bool) -> i64
	var a = [1]
	let alias = a
	let ok = flag or (len(alias) > 0)
	a = a.append(2)
	if ok
		return len(a)
	return 0

def main() -> i64
	print(choose(true))
	print(choose(false))
	return 0
''', encoding='utf-8')
        (before, _), (after, _) = compare(compiler, cc, root, source, b'2\n2\n', audited, profiled)
        assert (before['i64_clone'], after['i64_clone']) == (2, 0), (before, after)
        print('PASS short-circuit skip edge releases alias; both boolean paths preserved')
        # A backedge to original instruction zero must bypass the entry-only
        # parameter drop. Its taken loop-exit edge releases the live parameter.
        shutil.copyfile(DRIVERS / 'edge_drops_ir.sirius', root / 'Main.sirius')
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cc, driver_c, driver, RUNTIME_C)
        run([driver, direct_c])
        compile_rewrite_c(cc, direct_c, program, audited)
        result = run([program])
        assert (normalize_newlines(result.stdout), result.stderr) == (b'live\nlive\n2\n', b''), result
        print('PASS direct edge MIR: entry drop, backedge to original zero, private taken-edge trampoline')
        # Invalid programs must fail before emission in every ownership mode.
        source.write_text('def main() -> i64\n\tlet a = [1]\n\treturn missing\n', encoding='utf-8')
        for flags in ([], ['--early-drops'], ['--conservative-ownership'], ['--scope-drops']):
            result = subprocess.run([str(compiler), *flags, str(source), str(root / 'bad.c')],
                                    capture_output=True, timeout=240)
            assert result.returncode == 1 and b'ERROR ' in result.stderr and not (root / 'bad.c').exists(), result
        print('PASS invalid source rejected in all ownership modes')


if __name__ == '__main__':
    main()
