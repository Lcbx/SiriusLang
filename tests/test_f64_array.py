#!/usr/bin/env python3
"""Strict floating array kernels: broadcasting, rounding, ownership and typing."""
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from benchmark_escape import parse_report, RETURN

PROGRAM = '''rec Particle(x: f64, vx: f64, label: string)
def literal()
	return [1.5, 2.5] * 2.0
def empty()
	return Array[f64]() / 0.0
def scale(a: Array[f64])
	return 2.0 * a
def show(a: Array[f64]) -> i64
	print(len(a))
	for v in a
		print(v)
	return 0
def main() -> i64
	var a = [1.5, -2.0, 4.0]
	let snapshot = a
	let r0 = show(a + a)
	let r1 = show(a - [1.0])
	let r2 = show([1.0] - a)
	let r3 = show(a * [2.0, 3.0, 4.0])
	let r4 = show(scale(a))
	let r5 = show(a / 2.0)
	let r6 = show(8.0 / a)
	let r7 = show(-a)
	let r8 = show([2.0] / [4.0])
	let r9 = show(empty() + [1.0])
	let r10 = show([1.0] - empty())
	let r11 = show(-empty())
	let r12 = show(empty() + empty())
	let r13 = show(literal())
	let r14 = show(-[0.0, -0.0])
	let r15 = show(1.0 / [0.0, -0.0])
	let r16 = show([0.0, 1.0] / 0.0)
	let r17 = show([1.7976931348623157e308] * 2.0)
	let r18 = show([4.9406564584124654e-324] / 2.0)
	let r19 = show([1.0000000000000002] * 0.9999999999999998 - 1.0)
	let nan = 0.0 / 0.0
	let r20 = show([nan] + [2.0])
	a += 2.0
	a[!0] = 100.0
	let r21 = show(snapshot)
	let r22 = show(a)
	var p = SoA[Particle]().append(Particle(1.0, 2.0, "first")).append(Particle(3.0, 4.0, "second"))
	let saved = p
	p.x = p.x + p.vx * 0.5
	let r23 = show(saved.x)
	let r24 = show(p.x)
	print(p.label[!0])
	return 0
'''
# Use the same binary64 formatting precision as the runtime. In particular,
# observe the sign of zero and don't compare NaN by ordinary equality.
GROUPS = [[3,-4,8],[.5,-3,3],[-.5,3,-3],[3,-6,16],[3,-4,8],
          [.75,-1,2],[8/1.5,-4,2],[-1.5,2,-4],[.5],[],[],[],[],[3,5],
          [-0.0,0.0],[float('inf'),-float('inf')],[float('nan'),float('inf')],
          [float('inf')],[0.0],[0.0],[float('nan')],[1.5,-2,4],[100,0,6],[1,3],[2,5]]
EXPECTED = ''.join(str(len(group))+'\n'+''.join(format(v,'.17g')+'\n' for v in group) for group in GROUPS).encode()+b'first\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'float_array.sirius', root/'float_array.c'
        binary = executable_path(root/'float_array')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, capture_output=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags=audit, expected=EXPECTED, trap=None):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            if trap:
                assert r.returncode == 1 and trap in r.stderr and normalize_newlines(r.stdout) == expected, r
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0,expected,b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), r
        source.write_text(PROGRAM, encoding='utf-8')
        for policy in policies:
            text = emit(*policy)
            for op in ('add','sub','mul','div','neg'):
                assert f's_array_f64_{op}(' in text, op
            assert 'S_COLUMN_REGION_KERNEL' not in text  # aggregate consuming helpers use ordinary MIR
            execute(text)
        execute(emit(), ('-O2','-ffp-contract=off'))
        execute(emit(), ('-O2','-march=native','-ffp-contract=off') if sys.platform == 'linux' else ('-O2','-ffp-contract=off'))
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, _ = instrument(reuse)
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1]/'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined','-fno-omit-frame-pointer'))
        for expr in ('[1.0,2.0] + [3.0,4.0,5.0]', 'Array[f64]() / [1.0,2.0]'):
            source.write_text('def main() -> i64\n\treturn len('+expr+')\n')
            execute(emit(), expected=b'', trap=b'array shape mismatch')
        source.write_text('rec Particle(x: f64)\ndef main() -> i64\n\tvar p = SoA[Particle]().append(Particle(1.0))\n\tp.x = p.x + [1.0,2.0]\n\treturn 0\n')
        execute(emit(), expected=b'', trap=b'SoA column length mismatch')
        # Evaluation order of the two operands precedes the shape check.
        source.write_text('def a() -> Array[f64]\n\tprint(1)\n\treturn [0.0,0.0]\ndef b() -> Array[f64]\n\tprint(2)\n\treturn [0.0,0.0,0.0]\ndef main() -> i64\n\treturn len(a() / b())\n')
        execute(emit(), expected=b'1\n2\n', trap=b'array shape mismatch')
        for expr in ('[1.0] + 1','[1] + 1.0','[1.0] + [2]', '[1.0] % 2.0','2.0 % [1.0]', '[1.0] % [2.0]', '[[1.0]] * 2.0','[1.0] & [2.0]', 'SoA[Particle]() + 1.0'):
            source.write_text('rec Particle(x: f64)\ndef main() -> i64\n\tlet invalid = '+expr+'\n\treturn 0\n')
            r = run_command([str(compiler), str(source), str(generated)], capture_output=True, timeout=30)
            assert r.returncode != 0, expr
        source.write_text('def fresh() -> Array[f64]\n\treturn [2.0] * 3.0\ndef main() -> i64\n\treturn i64(fresh()[!0]) - 6\n')
        plain, sites = parse_report(emit('--escape-report'))
        assert plain == emit()
        assert [(s.kind,s.flags) for s in sites if s.name=='fresh'] == [('array-trivial',0),('array-f64-computed',RETURN)], sites
        graph = root/'modules'
        graph.mkdir()
        (graph/'Lib.sirius').write_text('export def scale(x)\n\treturn 2.0 * x\nexport def bias(x)\n\treturn x - 1.0\n')
        (graph/'Main.sirius').write_text('import Lib alias L\ndef main() -> i64\n\tlet a = L.scale([2.0, 4.0])\n\tlet b = L.bias(a)\n\tprint(b[!1])\n\tprint(L.scale(6.0))\n\tprint(L.bias(5.0))\n\treturn 0\n')
        run_command([str(compiler), '--compile-modules', str(graph), 'Main', str(generated)], check=True, capture_output=True, timeout=120)
        execute(generated.read_text(), expected=b'7\n12\n4\n')
        verifier = cache.rewrite_driver('f64-array-ir', DRIVERS / 'f64_array_ir.sirius', extra_modules=MODULES)
        r = run_command([str(verifier)], capture_output=True, timeout=30)
        assert (r.returncode, normalize_newlines(r.stdout), r.stderr) == (0,b'PASS f64 array IR\n',b''), r
        unsafe = run_command([cc,'-std=c11','-ffast-math','-I',str(RUNTIME),'-c',str(RUNTIME_C),'-o',str(root/'unsafe.o')], capture_output=True, timeout=30)
        assert unsafe.returncode != 0 and b'Sirius f64 requires strict floating-point semantics' in unsafe.stderr, unsafe
    print('PASS f64 arrays: strict binary64, broadcasting, selected modes, ARC, loans, slots and typed MIR')

if __name__ == '__main__':
    main()
