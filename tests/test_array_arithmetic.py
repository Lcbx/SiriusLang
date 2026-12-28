#!/usr/bin/env python3
"""Rank-one integer kernels: broadcasting, traps, ownership and generated MIR."""
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from test_support import ownership_policies, run_command
from rewrite_paths import DRIVERS, MODULES, ENTRY
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument
from benchmark_escape import parse_report, RETURN

PROGRAM = '''rec Particle(mass: i64, label: string)
def scale(a: Array[i64], factor: i64)
	return factor * a
def bias(a: Array[i64])
	return 10 - a
def literal()
	return [1, 2] * 2
def empty_literal()
	return 10 - Array[i64]()
def fresh() -> Array[i64]
	let input = [7, 8]
	return input * 3
def show(a: Array[i64]) -> i64
	print(len(a))
	for v in a
		print(v)
	return 0
def main() -> i64
	var a = [1, -2, 3]
	let saved = a
	let b = a + a
	let ignored0 = show(b)
	let ignored1 = show(bias(a))
	let ignored2 = show(scale(a, -2))
	let ignored3 = show(a - [2])
	let ignored4 = show([2] - a)
	let ignored5 = show([2] + [4])
	let ignored6 = show(a * [3, 4, 5])
	let ignored7 = show(-a)
	let ignored8 = show(a / 2)
	let ignored9 = show(10 / a)
	let ignored10 = show(a % 2)
	let ignored11 = show(10 % a)
	let empty = Array[i64]()
	let ignored12 = show(empty + [1])
	let ignored13 = show([1] - empty)
	let ignored14 = show(empty * 7)
	let ignored15 = show(empty / 0)
	let ignored16 = show(empty + empty)
	let ignored17 = show([9223372036854775807] + 1)
	let ignored18 = show([-9223372036854775807 - 1] - 1)
	let ignored19 = show([-9223372036854775807 - 1] * 2)
	let ignored20 = show(-[-9223372036854775807 - 1])
	a += 2
	a[!0] = 100
	let ignored21 = show(saved)
	let ignored22 = show(a)
	var p = SoA[Particle]().append(Particle(7, "first")).append(Particle(8, "second"))
	let snapshot = p
	p.mass = p.mass * 3 + [1]
	let ignored23 = show(snapshot.mass)
	let ignored24 = show(p.mass)
	print(p.label[!0])
	let ignored27 = show(literal())
	let ignored25 = show(empty_literal())
	let ignored26 = show(fresh())
	return 0
'''
EXPECTED = b''.join((str(v)+'\n').encode() for group in [
    [2,-4,6], [9,12,7], [-2,4,-6], [-1,-4,1], [1,4,-1], [6],
    [3,-8,15], [-1,2,-3], [0,-1,1], [10,-5,3], [1,0,1], [0,0,1],
    [],[],[],[],[],[-2**63],[2**63-1],[0],[-2**63], [1,-2,3], [100,0,5], [7,8], [22,25]
] for v in [len(group),*group]) + b'first\n2\n2\n4\n0\n2\n21\n24\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'arith.sirius', root/'arith.c'
        binary = executable_path(root/'arith')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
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
            for op in ('add','sub','mul','div','rem'):
                assert f's_array_i64_{op}(' in text, op
            execute(text)
            execute(text, ())
        source.write_text('def fresh() -> Array[i64]\n\tlet input = [7, 8]\n\treturn input * 3\ndef main() -> i64\n\treturn fresh()[!0] - 21\n')
        plain, sites = parse_report(emit('--escape-report'))
        assert plain == emit()
        fresh_sites = [site for site in sites if site.name == 'fresh']
        assert [(site.kind, site.flags) for site in fresh_sites] == [('array-i64', 0), ('array-i64-computed', RETURN)], fresh_sites
        source.write_text(PROGRAM, encoding='utf-8')
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, _ = instrument(reuse)
        execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1]/'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined','-fno-omit-frame-pointer'))
        for expression, message in (
            ('[1,2] + [3,4,5]', b'array shape mismatch'),
            ('Array[i64]() + [3,4]', b'array shape mismatch'),
            ('[1,2] / [0,0,0]', b'array shape mismatch'),
            ('[1,2] / [1,0]', b'division by zero'),
            ('10 % [1,0]', b'division by zero'),
            ('[-9223372036854775807 - 1] / -1', b'integer overflow'),
            ('[-9223372036854775807 - 1] % [-1]', b'integer overflow'),
        ):
            source.write_text('def main() -> i64\n\tlet a = '+expression+'\n\treturn len(a)\n')
            execute(emit(), expected=b'', trap=message)
        # Eager, left-to-right argument evaluation precedes a shape trap.
        source.write_text('def a() -> Array[i64]\n\tprint(1)\n\treturn [0,0]\ndef b() -> Array[i64]\n\tprint(2)\n\treturn [0,0,0]\ndef main() -> i64\n\treturn len(a() / b())\n')
        execute(emit(), expected=b'1\n2\n', trap=b'array shape mismatch')
        for expression in ('[true] + 1', '["x"] + ["y"]', '[[1]] * 2', '1 + [true]', '[1] + true', '[1] & [2]', '-[false]', 'SoA[Particle]() + 1'):
            source.write_text('rec Particle(mass: i64)\ndef main() -> i64\n\tlet a = '+expression+'\n\treturn 0\n')
            r = run_command([str(compiler), str(source), str(generated)], capture_output=True, timeout=30)
            assert r.returncode != 0, expression
        # Parameter-derived result inference in a linked generic template.
        graph = root/'modules'
        graph.mkdir()
        (graph/'Lib.sirius').write_text('export def scale(x)\n\treturn 2 * x\nexport def bias(x)\n\treturn x - 1\n')
        (graph/'Main.sirius').write_text('import Lib alias L\ndef main() -> i64\n\tlet a = L.scale([2, 4])\n\tlet b = L.bias(a)\n\tprint(b[!1])\n\tprint(L.scale(6))\n\tprint(L.bias(5))\n\treturn 0\n')
        run_command([str(compiler), '--compile-modules', str(graph), 'Main', str(generated)], check=True, timeout=120)
        execute(generated.read_text(), expected=b'7\n12\n4\n')
        verifier = cache.rewrite_driver('array-arithmetic-ir', DRIVERS/'array_arithmetic_ir_test_driver.sirius', extra_modules=MODULES)
        r = run_command([str(verifier)], capture_output=True, timeout=30)
        assert (r.returncode, normalize_newlines(r.stdout), r.stderr) == (0,b'PASS array arithmetic IR\n',b''), r
    print('PASS integer array arithmetic: broadcasts, traps, selected modes, ARC, loans, slots and typed MIR')

if __name__ == '__main__':
    main()
