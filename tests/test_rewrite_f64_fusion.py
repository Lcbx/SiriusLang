#!/usr/bin/env python3
"""Strict floating DAGs, mixed-type regions, shape traps and native ARC."""
import itertools
import math
import os
import platform
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from soa_scalar_reference import scalar_reference, exclusion_counts

FUNCTIONS = '''rec Particle(x: f64, vx: f64, label: string)
def affine(a: Array[f64], b: Array[f64], factor: f64) -> Array[f64]
	return a * factor + b - 1.0
def tree(a: Array[f64], b: Array[f64], c: Array[f64]) -> Array[f64]
	let t = a + b
	return t * t - (c + t)
def cancel(a: Array[f64]) -> Array[f64]
	return (a + 1.0) - 1.0
def negate(a: Array[f64]) -> Array[f64]
	return -(a * 1.0)
def rounding(a: Array[f64], b: Array[f64]) -> Array[f64]
	return a * b - 1.0
def scalar_math(a: Array[f64], x: f64) -> Array[f64]
	return -(a * (x + 2.0) - 7.0)
def dead(a: Array[f64], b: Array[f64]) -> Array[f64]
	let unused = a + b
	return a * 2.0 + 1.0
def dividing(a: Array[f64], b: Array[f64]) -> Array[f64]
	return a / b + 1.0
def show(a: Array[f64]) -> i64
	print(len(a))
	for v in a
		print(v)
	return 0
def update(p: SoA[Particle], a: Array[i64], flag: bool) -> SoA[Particle]
	var rows = p
	var ints = a
	for i in 0..2
		if flag
			rows.x = rows.x + rows.vx * 0.5
			ints = ints * 2 + 1
	print(ints[!0])
	return rows
'''


def binary(a, b, op):
    if len(a) == len(b):
        n = len(a)
    elif len(a) == 1:
        n = len(b)
    elif len(b) == 1:
        n = len(a)
    else:
        raise ValueError('shape')
    return [op(a[0 if len(a) == 1 else i], b[0 if len(b) == 1 else i]) for i in range(n)]


def literal(values):
    return '[' + ','.join(repr(x) for x in values) + ']' if values else 'Array[f64]()'


def fixture():
    lines = [FUNCTIONS, '''def main() -> i64
	let args = arguments()
	if len(args) > 1
		if args[!1] == "mismatch"
			return len(affine([1.0,2.0], [3.0,4.0,5.0], 2.0))
		if args[!1] == "empty-mismatch"
			return len(tree([1.0,2.0], [3.0,4.0,5.0], Array[f64]()))
		if args[!1] == "dead"
			return len(dead([1.0,2.0], [3.0,4.0,5.0]))
		if args[!1] == "column-length"
			var p = SoA[Particle]().append(Particle(1.0,2.0,"p"))
			p.x = p.x * 2.0 + [1.0,2.0]
			return 0
''']
    expected = []
    def show(expr, values):
        lines.append('\tlet r' + str(len(lines)) + ' = show(' + expr + ')\n')
        expected.append(str(len(values)))
        expected.extend(format(v, '.17g') for v in values)
    arrays = [[], [2.0], [1.0, -2.0], [0.0, -0.0, 0.1]]
    for a,b in itertools.product(arrays, repeat=2):
        try:
            vals = binary([x*0.25 for x in a], b, lambda x,y: x+y)
        except ValueError:
            continue
        show(f'affine({literal(a)}, {literal(b)}, 0.25)', [v-1.0 for v in vals])
    for a,b,c in itertools.product(arrays, repeat=3):
        try:
            t = binary(a,b,lambda x,y:x+y)
            result = binary([v*v for v in t],binary(c,t,lambda x,y:x+y),lambda x,y:x-y)
        except ValueError:
            continue
        show(f'tree({literal(a)}, {literal(b)}, {literal(c)})', result)
    show('rounding([1.0000000000000002], [0.9999999999999998])', [0.0])
    show('cancel([9007199254740992.0, 1.0, -0.0])', [(x+1.0)-1.0 for x in [9007199254740992.0,1.0,-0.0]])
    show('negate([0.0,-0.0,4.9406564584124654e-324])', [-0.0,0.0,-5e-324])
    show('rounding([1.7976931348623157e308], [2.0])', [math.inf])
    show('negate([0.0/0.0, 1.0/0.0, -1.0/0.0])', [math.nan,-math.inf,math.inf])
    show('scalar_math([0.1, 0.0, -0.0], -2.5)', [-(x*(-2.5+2.0)-7.0) for x in [.1,0.,-0.]])
    show('dividing([0.0,1.0,-1.0], [0.0])', [math.nan, math.inf,-math.inf])
    lines.append('''	var a = [1.0,2.0]
	let snapshot = a
	a = affine(a,a,2.0)
	a[!0] = 100.0
''')
    show('a',[100.0,5.0]); show('snapshot',[1.0,2.0])
    lines.append('''	let p = SoA[Particle]().append(Particle(1.0,2.0,"first")).append(Particle(3.0,4.0,"second"))
	let updated = update(p,[2],true)
''')
    expected.append('11')
    show('p.x',[1.0,3.0]); show('updated.x',[3.0,7.0]); show('updated.vx',[2.0,4.0])
    lines.append('\tprint(updated.label[!0])\n\treturn 0\n'); expected.append('first')
    return ''.join(lines), ('\n'.join(expected)+'\n').encode()


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT', '-ffp-contract=off')
    reference = ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    fixture_text, expected = fixture()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'float_fusion.sirius', root/'float_fusion.c'
        binary_path = executable_path(root/'float_fusion')
        source.write_text(fixture_text, encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags, traps=True):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary_path, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary_path)], env=env, capture_output=True, timeout=30)
            wanted_stderr = b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0,expected,wanted_stderr), result
            if traps:
                for case, message in [('mismatch',b'array shape mismatch'),('empty-mismatch',b'array shape mismatch'),('dead',b'array shape mismatch'),('column-length',b'SoA column length mismatch')]:
                    result = run_command([str(binary_path), case], env=env, capture_output=True, timeout=30)
                    assert result.returncode == 1 and message in result.stderr and not result.stdout, (case,result)
        for policy in POLICIES:
            text = emit(*policy)
            # Six whole-function kernels and the float and integer update regions.
            # Dead array computations and division must remain materialized.
            counts = exclusion_counts(text)
            assert counts == {'excluded_soa_kernels': 0, 'excluded_fused_kernels': 8, 'excluded_column_kernels': 0}, (policy, counts)
            assert text.count('out = s_array_f64_make(') == 7, policy
            assert 's_array_f64_div(' in text, 'division must remain unfused'
            assert scalar_reference(text)[1] == counts['excluded_fused_kernels'], counts
            execute(text, audit)
            execute(text, audit + reference)
        text = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), text)
        check_loans(text, emit('--loan-audit','--reuse-slots'))
        instrumented, _ = instrument(text)
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1]/'tools')), traps=False)
        execute(text, audit + ('-DSIRIUS_LAZY_EMPTY_ARRAY_DATA',))
        configurations = [('-O2','-ffp-contract=off')]
        if sys.platform == 'linux' and platform.machine() in ('x86_64','aarch64'):
            configurations.append(('-O2','-march=native','-ffp-contract=off'))
        for flags in configurations:
            execute(text, flags)
            execute(text, flags + reference)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(text, audit + ('-fsanitize=address,undefined','-fno-omit-frame-pointer'), traps=False)
        # Fail closed if arbitrary native statements appear in a float kernel.
        try:
            scalar_reference(text.replace('out = s_array_f64_make(', 'printf("oops"); out = s_array_f64_make(', 1))
        except ValueError:
            pass
        else:
            raise AssertionError('malformed float kernel envelope accepted')
    print('PASS f64 fusion: strict rounding, shape DAGs, mixed-type regions, six policies, native ARC and reference parity')


if __name__ == '__main__':
    main()
