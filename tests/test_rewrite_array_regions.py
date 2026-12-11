#!/usr/bin/env python3
"""MIR region outlining: direct columns, loops, branches, effects and ownership."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from soa_scalar_reference import scalar_reference, exclusion_counts

PROGRAM = '''rec Particle(mass: i64, label: string)
def transform(p: SoA[Particle], factor: i64, offset: i64) -> SoA[Particle]
	var q = p
	for i in 0..2
		q.mass = q.mass * factor + offset
		if i == 0
			q.mass = -(q.mass - 1)
	return q
rec Columns(mass: Array[i64], label: string, extra: Array[string])
def transform_record(p: Columns, factor: i64, offset: Array[i64]) -> Columns
	var q = p
	q.mass = q.mass * factor + offset
	return q
def two(a: Array[i64], b: Array[i64]) -> i64
	let p = a * 2 + 1
	let q = b * 3 - 2
	print(p[!0])
	print(q[!0])
	return len(p) + len(q)
def escapes(a: Array[i64], b: Array[i64]) -> i64
	let t = a + b
	let q = t * 2
	print(t[!0])
	print(q[!0])
	return len(q)
def repeated(a: Array[i64], b: Array[i64]) -> i64
	let t = a + b
	let q = t * t - t
	print(q[!0])
	return len(q)
def branch(a: Array[i64], b: Array[i64], flag: bool) -> i64
	if flag
		let q = a * 2 + b
		return len(q)
	return 0
def effect(a: Array[i64], b: Array[i64]) -> i64
	print(77)
	let q = a * 2 + b
	print(88)
	return len(q)
def dead(a: Array[i64], b: Array[i64], c: Array[i64]) -> i64
	let unused = a + b
	let q = c * 2 + 1
	return len(q)
def separated(a: Array[i64], b: Array[i64]) -> i64
	let t = a + b
	print(99)
	let q = t * 2 + 1
	return len(q)
def main() -> i64
	let args = arguments()
	if len(args) > 1
		if args[!1] == "effect"
			return effect([1, 2], [3, 4, 5])
		if args[!1] == "dead"
			return dead([1, 2], [3, 4, 5], Array[i64]())
		if args[!1] == "separated"
			return separated([1, 2], [3, 4, 5])
		return 99
	var p = SoA[Particle]().append(Particle(7, "first")).append(Particle(8, "second"))
	let snapshot = p
	p = transform(p, 3, 1)
	print(p.mass[!0])
	print(p.mass[!1])
	print(snapshot.mass[!0])
	print(p.label[!0])
	print(len(transform(SoA[Particle](), 3, 1)))
	var c = Columns([7], "label", ["a", "b", "c"])
	let original = c
	c = transform_record(c, 3, [1, 2])
	print(c.mass[!-1])
	print(len(original.mass))
	print(c.label)
	print(c.extra[!-1])
	print(two([3, 4], [5]))
	print(escapes([2, 3], [1]))
	print(repeated([2, 3], [1]))
	print(branch([1, 2], [3, 4, 5], false))
	print(branch([1, 2, 3], [4], true))
	print(effect([1, 2], [3]))
	print(dead([1], [2], Array[i64]()))
	print(separated([1, 2], [3]))
	return 0
'''
# transform: x -> 3x+1 -> 1-(3x+1) -> 3*(-3x)+1
EXPECTED = b'-62\n-71\n7\nfirst\n0\n23\n1\nlabel\nc\n7\n13\n3\n3\n6\n2\n6\n2\n0\n3\n77\n88\n2\n0\n99\n2\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    reference = ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'regions.sirius', root/'regions.c'
        binary = executable_path(root/'regions')
        source.write_text(PROGRAM, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, capture_output=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                0, EXPECTED, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
            for name, stdout in [('effect', b'77\n'), ('dead', b''), ('separated', b'')]:
                r = run_command([str(binary), name], env=env, capture_output=True, timeout=30)
                assert r.returncode == 1 and b'array shape mismatch' in r.stderr and normalize_newlines(r.stdout) == stdout, (name, r)
        # Two regions in transform, one in transform_record, two in two, one each in repeated,
        # branch, effect, dead, separated. The escaping t is not fused.
        expected_kernels = 10
        expected_columns = 3
        for policy in POLICIES:
            text = emit(*policy)
            assert exclusion_counts(text) == {'excluded_soa_kernels': 0, 'excluded_fused_kernels': expected_kernels, 'excluded_column_kernels': expected_columns}, (policy, exclusion_counts(text))
            assert scalar_reference(text)[1] == expected_kernels + expected_columns
            execute(text, audit)
            execute(text, audit + reference)
            execute(text, audit + ('-DSIRIUS_COLUMN_RETAIN_REFERENCE',))
            execute(text, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',))
        text = emit('--reuse-slots')
        assert check_slots(emit('--slot-audit'), text)['excluded_fused_kernels'] == expected_kernels
        assert check_loans(text, emit('--loan-audit', '--reuse-slots'))['excluded_fused_kernels'] == expected_kernels
        checked, stats = instrument(text)
        assert stats['excluded_fused_kernels'] == expected_kernels
        assert stats['excluded_column_kernels'] == expected_columns
        execute(checked, audit + ('-I', str(Path(__file__).resolve().parents[1]/'tools')))
        execute(text, ())
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(text, audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
    driver = cache.rewrite_driver('array-region-ir', DRIVERS/'array_region_ir_test_driver.sirius', extra_modules=MODULES)
    run_command([str(driver)], check=True, timeout=30)
    print('PASS array regions: verified MIR boundaries, six policies, column updates, loops, effects, native ARC and reference parity')


if __name__ == '__main__':
    main()
