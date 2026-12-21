#!/usr/bin/env python3
"""Explicit single-rounding scalar and array FMA, including independent exact oracle."""
import itertools
import math
import os
import platform
import random
import struct
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from soa_scalar_reference import scalar_reference, exclusion_counts


def exact(a, b, c):
    return float(Fraction(a) * Fraction(b) + Fraction(c))


def literal(x):
    if isinstance(x, list):
        return '[' + ','.join(map(repr, x)) + ']' if x else 'Array[f64]()'
    return repr(x)


def fixture():
    lines = ['''rec Particle(x: f64, v: f64)
def scalar(a: f64, b: f64, c: f64)
	return fma(a, b, c)
def array(a: Array[f64], b: Array[f64], c: Array[f64])
	return fma(a, b, c)
def fused(a: Array[f64], b: Array[f64], c: Array[f64]) -> Array[f64]
	return -fma(a, b, c)
def scalar_inside(a: Array[f64], x: f64, y: f64, z: f64) -> Array[f64]
	return fma(a, fma(x, y, z), 1.0) - 2.0
def effect(x: f64) -> f64
	print(x)
	return x
def show(a: Array[f64]) -> i64
	print(len(a))
	for x in a
		print(x)
	return 0
def main(cli_args) -> i64
	let args = cli_args
	if len(args) > 1
		if args[!1] == "unfused"
			return len(array([1.0,2.0], [1.0], [1.0,2.0,3.0]))
		if args[!1] == "fused"
			return len(fused([1.0,2.0], [1.0], [1.0,2.0,3.0]))
		if args[!1] == "empty"
			return len(fused(Array[f64](), [1.0], [1.0,2.0]))
		if args[!1] == "first"
			return len(fused([1.0,2.0], [1.0,2.0,3.0], [1.0]))
		if args[!1] == "column"
			var p = SoA[Particle]().append(Particle(1.0,2.0))
			p.x = fma(p.x, 2.0, [1.0,2.0]) + 1.0
			return 0
''']
    expected = []
    def scalar(expr, value):
        lines.append('\tprint(' + expr + ')\n'); expected.append(float(value))
    def show(expr, values):
        lines.append(f'\tlet r{len(lines)} = show({expr})\n')
        expected.append(len(values)); expected.extend(values)
    x, y = 1.0000000000000002, .9999999999999998
    scalar('scalar(1.0000000000000002,0.9999999999999998,-1.0)', exact(x,y,-1.0))
    scalar('1.0000000000000002 * 0.9999999999999998 - 1.0', 0.0)
    scalar('fma(1.7976931348623157e308,2.0,-1.7976931348623157e308)', sys.float_info.max)
    scalar('fma(4.9406564584124654e-324,0.5,4.9406564584124654e-324)', 1e-323)
    scalar('fma(-0.0,2.0,-0.0)', -0.0)
    scalar('fma(-0.0,2.0,0.0)', 0.0)
    scalar('fma(1.0,1.0,-1.0)', 0.0)
    scalar('fma(1.0/0.0,0.0,1.0)', math.nan)
    scalar('fma(1.0/0.0,2.0,1.0)', math.inf)
    scalar('fma(0.0/0.0,2.0,1.0)', math.nan)
    # Independent exact rational arithmetic; inputs range over 800 binary exponents.
    rng = random.Random(37)
    for _ in range(80):
        a,b,c = (math.ldexp(rng.uniform(-2,2), rng.randrange(-400,401)) for _ in range(3))
        scalar('scalar(' + ','.join(map(repr,(a,b,c))) + ')', exact(a,b,c))
    operands = [2.0, [], [3.0], [1.0, -2.0], [1.0, -2.0, 3.0]]
    for a,b,c in itertools.product(operands, repeat=3):
        if all(not isinstance(v,list) for v in (a,b,c)):
            continue
        dims = {len(v) for v in (a,b,c) if isinstance(v,list) and len(v) != 1}
        if len(dims) > 1:
            continue
        n = next(iter(dims),1)
        def cell(v,i):
            return v[0 if len(v)==1 else i] if isinstance(v,list) else v
        vals = [exact(*(cell(v,i) for v in (a,b,c))) for i in range(n)]
        show('fma(' + ','.join(map(literal,(a,b,c))) + ')', vals)
        if all(isinstance(v,list) for v in (a,b,c)):
            show('fused(' + ','.join(map(literal,(a,b,c))) + ')', [-v for v in vals])
    show('fused([1.0000000000000002],[0.9999999999999998],[-1.0])', [-exact(x,y,-1.)])
    show('scalar_inside([1.0,2.0],1.0000000000000002,0.9999999999999998,-1.0)', [exact(v,exact(x,y,-1.),1.)-2. for v in (1.,2.)])
    lines.append('''	var a = [1.0,2.0]
	let snapshot = a
	a = fma(a,2.0,a) + 1.0
	a[!0] = 100.0
	var rows = SoA[Particle]().append(Particle(1.0,2.0)).append(Particle(3.0,4.0))
	let saved = rows
	rows.x = fma(rows.x,2.0,rows.v) + 1.0
''')
    show('a',[100.,7.]); show('snapshot',[1.,2.]); show('rows.x',[5.,11.]); show('saved.x',[1.,3.]); show('rows.v',[2.,4.])
    lines.append('\tprint(fma(effect(2.0), effect(3.0), effect(4.0)))\n')
    expected.extend((2.0, 3.0, 4.0, 10.0))
    lines.append('\treturn 0\n')
    return ''.join(lines), expected


def main():
    policies = ownership_policies()
    cc = require_cc(); cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT','-ffp-contract=off')
    reference = ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)
    env = dict(os.environ,SIRIUS_ARC_AUDIT_MIR_INTERVAL='1',SIRIUS_ARC_AUDIT_REPORT='1')
    fixture_text, expected = fixture()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); source, generated = root/'fma.sirius', root/'fma.c'; binary = executable_path(root/'fma')
        source.write_text(fixture_text,encoding='utf-8')
        def emit(*opts):
            run_command([str(compiler),*opts,str(source),str(generated)],check=True,timeout=180)
            return generated.read_text()
        def execute(code,flags,traps=True):
            generated.write_text(code,encoding='utf-8')
            compile_c(cc,generated,binary,cache.runtime(flags),extra_flags=flags)
            result=run_command([str(binary)],env=env,capture_output=True,timeout=30)
            assert result.returncode==0,result
            assert normalize_newlines(result.stderr)==(b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''),result
            actual=result.stdout.decode().splitlines(); assert len(actual)==len(expected),(len(actual),len(expected))
            for i,(a,b) in enumerate(zip(actual,expected)):
                if isinstance(b,int): assert int(a)==b,(i,a,b)
                elif math.isnan(b): assert math.isnan(float(a)),(i,a,b)
                else: assert struct.pack('>d',float(a))==struct.pack('>d',b),(i,a,b)
            if traps:
                for arg in ('unfused','fused','empty','first','column'):
                    r=run_command([str(binary),arg],env=env,capture_output=True,timeout=30)
                    message=b'SoA column length mismatch' if arg=='column' else b'array shape mismatch'
                    assert r.returncode==1 and message in r.stderr and not r.stdout,(arg,r)
        for policy in policies:
            code=emit(*policy)
            assert code.count('static inline S_Array *s_array_f64_fma(') == 1, policy
            assert ' = fma(k' in code, policy
            assert scalar_reference(code)[1] == exclusion_counts(code)['excluded_fused_kernels'] >= 4
            execute(code,audit); execute(code,audit+reference)
        code=emit('--reuse-slots'); check_slots(emit('--slot-audit'),code); check_loans(code,emit('--loan-audit','--reuse-slots'))
        execute(code,audit+('-DSIRIUS_ARRAY_FRESH_RESULT',)); execute(code,audit+('-DSIRIUS_LAZY_EMPTY_ARRAY_DATA',))
        configs=[('-O2','-ffp-contract=off')]
        if sys.platform=='linux' and platform.machine() in ('x86_64','aarch64'): configs.append(('-O2','-march=native','-ffp-contract=off'))
        for flags in configs:
            execute(code,flags); execute(code,flags+reference)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'): execute(code,audit+('-fsanitize=address,undefined','-fno-omit-frame-pointer'),traps=False)
        source.write_text('def main() -> i64\n\tprint(fma(2.0,3.0,4.0))\n\treturn 0\n')
        scalar_code=emit()
        assert 's_array_f64_fma(' not in scalar_code and ' = fma(' in scalar_code
        for expr in ('fma()','fma(1,2.0,3.0)','fma(1.0,[2],3.0)','fma(1.0,2.0,true)','fma(1.0,2.0)','fma(1.0,2.0,3.0,4.0)','fma([[1.0]],2.0,3.0)'):
            source.write_text('def main() -> i64\n\tlet x = '+expr+'\n\treturn 0\n')
            r=run_command([str(compiler),str(source),str(generated)],capture_output=True,timeout=60)
            assert r.returncode!=0,expr
    print(f'PASS FMA: {len(expected)} output checks, exact rational oracle, shape/column traps, selected modes, fused/reference parity')


if __name__=='__main__': main()
