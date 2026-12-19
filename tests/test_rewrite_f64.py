#!/usr/bin/env python3
"""Scalar binary64 semantics, exact decimal rounding and aggregate ownership."""
import decimal
import os
import platform
import random
import re
import struct
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compile_c, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''rec Reading(value: f64, samples: Array[f64])
rec Measure(value: f64)
rec Missing()
let Result = Measure | Missing
def mul_add(x: f64, y: f64, z: f64) -> f64
	return x * y + z
def square(x: f64) -> f64
	return x * x
def half()
	return .5
def main() -> i64
	print(0.1 + 0.2)
	print(half())
	print(square(1.5))
	print(7.5 / 2.5)
	print(-1.25 - 2.5)
	print(0.0 == -0.0)
	print(1.0 / -0.0)
	print(1.0 / 0.0)
	let nan = 0.0 / 0.0
	print(nan)
	print(nan == nan)
	print(nan != nan)
	print(nan < 0.0)
	print(nan <= 0.0)
	print(nan > 0.0)
	print(nan >= 0.0)
	print(mul_add(1.0000000000000002, 0.9999999999999998, -1.0))
	print(i64(-3.9))
	print(i64(-9223372036854775808.0))
	print(f64(9007199254740993))
	print(f64(9007199254740995))
	print(f64(9223372036854775807))
	print(f64(-9223372036854775807 - 1))
	print(i64(1.999))
	let a = Reading(nan, [1.0])
	print(a == a)
	let b = Reading(1.0, [nan])
	print(b == b)
	let d = Dict[i64, f64]().insert(1, nan)
	print(d == d)
	let good = Dict[i64, f64]().insert(1, -0.0)
	print(good == Dict[i64, f64]().insert(1, 0.0))
	let option = f64?(nan)
	print(option == option)
	let tagged: Result = Measure(nan)
	print(tagged == tagged)
	var values = [1.0, 2.0]
	let snapshot = values
	values[!0] = 3.5
	print(snapshot[!0])
	print(values[!0])
	print(values[?1] or 0.0)
	var rows = SoA[Reading]().append(Reading(1.5, [3.0]))
	let column = rows.value
	rows.value[!0] += 1.0
	print(column[!0])
	print(rows.value[!0])
	rows.value = [8.0]
	print(rows[!0].value)
	print(str(1.25))
	print(f"${-0.0}")
	return 0
'''
EXPECTED = b'''0.30000000000000004
0.5
2.25
3
-3.75
true
-inf
inf
nan
false
true
false
false
false
false
0
-3
-9223372036854775808
9007199254740992
9007199254740996
9.2233720368547758e+18
-9.2233720368547758e+18
1
false
false
false
true
false
false
1
3.5
2
1.5
2.5
8
1.25
-0
'''


def decimal_corpus():
    # Python's binary64 parser supplies a separate bit oracle. Include exact
    # halfway rationals (not decimal approximations to those boundaries).
    with decimal.localcontext() as ctx:
        ctx.prec = 2000
        D = decimal.Decimal
        tiny_half = D(2) ** -1075
        normal_half = D(2) ** -1022 - D(2) ** -1075
        overflow_half = D(2) ** 1024 - D(2) ** 970
        literals = ['0.0', '.5', '00000.125', '1e+2', '1E-2', '1e9999999999999999999',
                    '1e-9999999999999999999', '0e9999999999999999999',
                    '0.1', '1.00000000000000011102230246251565404236316680908203125',
                    '1.00000000000000011102230246251565404236316680908203126',
                    '1.00000000000000033306690738754696212708950042724609375',
                    '2.2250738585072014e-308', '2.2250738585072011e-308',
                    '4.9406564584124654e-324', '2.4703282292062327e-324', '2.4703282292062328e-324',
                    '1.7976931348623157e308', '1.7976931348623159e308']
        for center, epsilon in [(tiny_half, D(10) ** -1100), (normal_half, D(10) ** -1100),
                                (overflow_half, D(1))]:
            for x in [center - epsilon, center, center + epsilon]:
                literals.append(format(x, 'f') + ('.0' if x == x.to_integral_value() else ''))
    rng = random.Random(7)
    for _ in range(90):
        digits = ''.join(str(rng.randrange(10)) for _ in range(rng.randrange(1, 80)))
        literals.append(digits + 'e' + str(rng.randrange(-360, 320)))
    return literals


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'float_test.sirius', root/'float_test.c'
        binary = executable_path(root/'float_test')
        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=180)
            return generated.read_text(encoding='utf-8')
        def execute(text, flags=audit, expected=EXPECTED, trap=False):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            if trap:
                assert result.returncode == 1 and b'f64 to i64 out of range' in result.stderr, result
            else:
                assert result.returncode == 0 and normalize_newlines(result.stdout) == expected, result
                assert normalize_newlines(result.stderr) == (b'Sirius ARC audit: clean exit\n' if '-DSIRIUS_ARC_AUDIT' in flags else b''), result
        source.write_text(PROGRAM, encoding='utf-8')
        for policy in policies:
            execute(emit(*policy))
        # Optimizing compiler must not contract the multiply/add. Use the same
        # runtime and explicit native-target optimization when the host supports it.
        execute(emit(), ('-O2', '-ffp-contract=off'))
        if sys.platform == 'linux' and platform.machine() in ('x86_64', 'aarch64'):
            execute(emit(), ('-O2', '-march=native', '-ffp-contract=off'))
        # Unsafe fast-math is rejected in the emitted translation unit.
        unsafe = run_command([cc, '-std=c11', '-ffast-math', '-I', str(Path(__file__).resolve().parents[1] / 'runtime'),
                              '-c', str(generated), '-o', str(root / 'unsafe.o')], capture_output=True, timeout=30)
        assert unsafe.returncode != 0 and b'Sirius f64 requires strict floating-point semantics' in unsafe.stderr, unsafe
        check_slots(emit('--slot-audit'), emit('--reuse-slots'))
        check_loans(emit('--reuse-slots'), emit('--loan-audit', '--reuse-slots'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        for expression in ['i64(0.0 / 0.0)', 'i64(1.0 / 0.0)', 'i64(-1.0 / 0.0)',
                           'i64(9223372036854775808.0)', 'i64(-9223372036854777856.0)']:
            source.write_text('def main() -> i64\n\treturn ' + expression + '\n')
            execute(emit(), (), trap=True)
        for expression in ['1.0 + 1', '1.0 % 2.0', 'f64(true)', 'i64("3")', '1.0 & 2.0',
                           '1.0 == 1', '[1.0] + [2]', 'Dict[f64, i64]()']:
            source.write_text('def main() -> i64\n\tlet invalid = ' + expression + '\n\treturn 0\n')
            r = run_command([str(compiler), str(source), str(generated)], capture_output=True, timeout=60)
            assert r.returncode != 0, expression
        graph = root / "modules"
        graph.mkdir()
        (graph / "Lib.sirius").write_text("export def square(x)\n\treturn x * x\n")
        (graph / "Main.sirius").write_text("import Lib alias L\ndef main() -> i64\n\tprint(L.square(1.5))\n\treturn 0\n")
        run_command([str(compiler), "--compile-modules", str(graph), "Main", str(generated)], check=True, timeout=120)
        execute(generated.read_text(), expected=b"2.25\n")
        literals = decimal_corpus()
        source.write_text('def main() -> i64\n' + ''.join('\tprint(' + x + ')\n' for x in literals) + '\treturn 0\n')
        code = emit()
        actual = [int(x) for x in re.findall(r's_f64_from_bits\(UINT64_C\((\d+)\)\)', code)]
        expected = [struct.unpack('>Q', struct.pack('>d', float(x)))[0] for x in literals]
        assert len(actual) == len(expected), (len(actual), len(expected))
        for literal, a, b in zip(literals, actual, expected):
            assert a == b, (literal, hex(a), hex(b))
        driver = cache.rewrite_driver('f64-ir', DRIVERS / 'f64_ir.sirius', extra_modules=MODULES)
        r = run_command([str(driver)], capture_output=True, timeout=30)
        assert r.returncode == 0, r
    print(f'PASS f64: {len(literals)} exact decimal bit comparisons, selected modes, traps, aggregate equality and typed MIR')


if __name__ == '__main__':
    main()
