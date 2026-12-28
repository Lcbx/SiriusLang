#!/usr/bin/env python3
"""Differential rank-one fusion: shape DAGs, versioned slots and native ARC."""
import itertools
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from soa_scalar_reference import scalar_reference, exclusion_counts
from benchmark_escape import parse_report

FUNCTIONS = '''rec Particle(mass: i64, label: string)
def affine(a: Array[i64], b: Array[i64], factor: i64) -> Array[i64]
	return a * factor + b - 1
def tree(a: Array[i64], b: Array[i64], c: Array[i64]) -> Array[i64]
	let t = a + b
	return t * t - (c + t)
def versions(a: Array[i64], b: Array[i64]) -> Array[i64]
	var x = a
	x = x + b
	x = x * x
	return x - a
def scalar_math(a: Array[i64], factor: i64) -> Array[i64]
	return -(a * (factor + 2) - 7)
def unused(a: Array[i64], b: Array[i64], scalar: i64) -> Array[i64]
	return a * 2 + 3
def dead(a: Array[i64], b: Array[i64]) -> Array[i64]
	let ignored = a + b
	return a * 2 + 3
def dividing(a: Array[i64], b: Array[i64], c: Array[i64]) -> Array[i64]
	return a / b + c
def single(a: Array[i64]) -> Array[i64]
	return a * 2
def effect(a: Array[i64], b: Array[i64]) -> Array[i64]
	print(77)
	return a * 2 + b
def called(a: Array[i64]) -> Array[i64]
	return single(a) + 1
def branch(a: Array[i64], b: Array[i64], flag: bool) -> Array[i64]
	if flag
		return a * 2 + b
	return a - b
'''


def signed(n):
    return ((n + 2**63) % 2**64) - 2**63


def binary(a, b, op):
    if len(a) == len(b):
        n = len(a)
    elif len(a) == 1:
        n = len(b)
    elif len(b) == 1:
        n = len(a)
    else:
        raise ValueError('shape')
    return [signed(op(a[0 if len(a) == 1 else i], b[0 if len(b) == 1 else i])) for i in range(n)]


def tree(a, b, c):
    t = binary(a, b, lambda x, y: x+y)
    return binary(binary(t, t, lambda x, y: x*y), binary(c, t, lambda x, y: x+y), lambda x, y: x-y)


def literal(values):
    if not values:
        return 'Array[i64]()'
    return '[' + ','.join('(-9223372036854775807 - 1)' if v == -2**63 else str(v) for v in values) + ']'


def program():
    lines = [FUNCTIONS, '''def show(a: Array[i64]) -> i64
	print(len(a))
	for v in a
		print(v)
	return 0
def main(cli_args) -> i64
	let args = cli_args
	if len(args) > 1
		if args[!1] == "mismatch"
			return len(affine([1, 2], [3, 4, 5], 2))
		if args[!1] == "empty-mismatch"
			return len(tree([1, 2], [3, 4, 5], Array[i64]()))
		if args[!1] == "dead"
			return len(dead([1, 2], [3, 4, 5]))
		if args[!1] == "division"
			return len(dividing([1, 2], [0], [3, 4, 5]))
		if args[!1] == "effect"
			return len(effect([1, 2], [3, 4, 5]))
		return 99
''']
    expected = []
    def show(expression, result):
        lines.append(f'\tlet ignored{len(expected)} = show({expression})\n')
        expected.extend([len(result), *result])
    # The complete cross-product covers singleton intermediate expansion,
    # repeated operands, zero-length propagation, odd tails and wraparound.
    inputs = ([], [2**63-1], [-2**63, 2, -3], [3, 2, 1, 0, -1])
    for a, b, c in itertools.product(inputs, repeat=3):
        try:
            result = tree(a, b, c)
        except ValueError:
            continue
        show(f'tree({literal(a)}, {literal(b)}, {literal(c)})', result)
    show('affine([1, -2, 3], [7], 4)', [10, -2, 18])
    show('versions([1, 2], [3])', [15, 23])
    show('scalar_math([-9223372036854775807 - 1, 2], 5)', [signed(7+2**63), -7])
    show('scalar_math(Array[i64](), 9)', [])
    show('unused([2], [9, 8, 7], 42)', [7])
    show('dead([2], [5])', [7])
    show('dividing([6, 8], [2], [1])', [4, 5])
    show('called([1, 2])', [3, 5])
    show('branch([2, 3], [1], true)', [5, 7])
    lines.append('''\tvar a = [1, 2, 3]
	let saved = a
	a = affine(a, a, 2)
	a[!0] = 100
''')
    show('a', [100, 5, 8])
    show('saved', [1, 2, 3])
    lines.append('''\tvar p = SoA[Particle]().append(Particle(7, "first")).append(Particle(8, "second"))
	let snapshot = p
	p.mass = affine(p.mass, [1], 3)
''')
    show('snapshot.mass', [7, 8])
    show('p.mass', [21, 24])
    lines.append('\tprint(p.label[!0])\n\treturn 0\n')
    return ''.join(lines), ''.join(f'{v}\n' for v in expected).encode() + b'first\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    reference = ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    fixture, expected = program()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'fusion.sirius', root/'fusion.c'
        binary_path = executable_path(root/'fusion')
        source.write_text(fixture, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def build(text, flags):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary_path, cache.runtime(flags), extra_flags=flags)
        def execute(flags):
            result = run_command([str(binary_path)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, expected, b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), result
        def traps():
            for case, message, stdout in (
                ('mismatch', b'array shape mismatch', b''),
                ('empty-mismatch', b'array shape mismatch', b''),
                ('dead', b'array shape mismatch', b''),
                ('division', b'division by zero', b''),
                ('effect', b'array shape mismatch', b'77\n'),
            ):
                result = run_command([str(binary_path), case], env=env, capture_output=True, timeout=30)
                assert result.returncode == 1 and message in result.stderr and normalize_newlines(result.stdout) == stdout, (case, result)
        for policy in policies:
            text = emit(*policy)
            assert exclusion_counts(text) == {'excluded_fused_kernels': 7, 'excluded_column_kernels': 0}, policy
            assert scalar_reference(text)[1] == 7
            for flags in (audit, audit + reference, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',)):
                build(text, flags)
                execute(flags)
                traps()
        text = emit('--reuse-slots')
        assert check_slots(emit('--slot-audit'), text)['excluded_fused_kernels'] == 7
        assert check_loans(text, emit('--loan-audit', '--reuse-slots'))['excluded_fused_kernels'] == 7
        checked, stats = instrument(text)
        assert stats['excluded_fused_kernels'] == 7
        flags = audit + ('-I', str(Path(__file__).resolve().parents[1]/'tools'))
        build(checked, flags)
        execute(flags)
        build(text, ())
        execute(())
        traps()
        flags = audit + ('-DSIRIUS_EMPTY_I64_SENTINEL',)
        build(text, flags)
        execute(flags)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            flags = audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer')
            build(text, flags)
            execute(flags)
        # Escape reporting is intentionally unfused, so every reported
        # allocation site corresponds to the actually emitted reference.
        source.write_text('def f(a: Array[i64]) -> Array[i64]\n\treturn a * 2 + 1\ndef main() -> i64\n\treturn len(f([3])) - 1\n')
        plain, sites = parse_report(emit('--escape-report'))
        # The preferred owned kernel parameter changes the call ABI;
        # escape reporting deliberately describes the original unfused ABI.
        assert scalar_reference(emit())[1] == 1
        assert 'S_ARRAY_FUSION_KERNEL' not in plain
        assert len([s for s in sites if s.name == 'f' and s.kind == 'array-i64-computed']) == 2
        # Audit format checking must not silently strip unknown native code.
        try:
            scalar_reference(text.replace('out = s_array_i64_make(', 'printf("oops"); out = s_array_i64_make(', 1))
        except ValueError:
            pass
        else:
            raise AssertionError('malformed kernel envelope accepted')
    print('PASS array fusion: shape DAGs, slot versions, selected modes, exact native ARC, reference parity and audit exclusions')


if __name__ == '__main__':
    main()
