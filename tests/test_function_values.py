#!/usr/bin/env python3
"""Scalar function values, generic callbacks and ordinary library loops."""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import ownership_policies, run_command
from rewrite_paths import DRIVERS, MODULES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

FUNCTIONS = '''rec Box(callback: Fn[i64, i64])

def twice(x: i64) -> i64
	return x * 2

def increment(x: i64) -> i64
	return x + 1

def apply(f: Fn[i64, i64], x: i64) -> i64
	return f(x)

def forward(f: Fn[i64, i64], x: i64) -> i64
	return apply(f, x)

def recurse(f: Fn[i64, i64], x: i64) -> i64
	if x == 0
		return f(3)
	return recurse(f, x - 1)

def choose(flag: bool) -> Fn[i64, i64]
	if flag
		return twice
	return increment

def zero() -> i64
	return 42

def mark(x: i64) -> i64
	print(x)
	return x

def effect(x: i64) -> i64
	return mark(x)

def managed(x: string) -> string
	return x
'''
BODY = '''def main() -> i64
	let a = twice
	print(a(3))
	print(forward(a, 3))
	print(forward(increment, 3))
	print(recurse(a, 3))
	var b = choose(false)
	print(b(3))
	b = a
	print(b(3))
	let fs = [twice, increment]
	let c = fs[!1]
	print(c(5))
	let z: Fn[i64] = zero
	print(z())
	var box = Box(twice)
	let old = box
	box.callback = increment
	let first = old.callback
	let second = box.callback
	print(first(5))
	print(second(5))
	let dictionary = Dict[string, Fn[i64, i64]]().insert("first", first).insert("second", second)
	let chosen = dictionary[!"second"]
	print(chosen(7))
	let fallback = fs[?0] or second
	print(fallback(9))
	return 0
'''
EXPECTED = b'6\n6\n4\n6\n4\n6\n6\n42\n10\n6\n8\n18\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-fn-') as td:
        root = Path(td)
        source, generated, binary = root/'Single.sirius', root/'generated.c', executable_path(root/'native')
        def compile_source(*args):
            generated.unlink(missing_ok=True)
            return run_command([compiler, *args, generated], capture_output=True, timeout=90)
        def native(expected=EXPECTED, extra=()):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, result
        source.write_text(FUNCTIONS + BODY)
        for policy in policies:
            result = compile_source(*policy, source)
            assert result.returncode == 0, (policy, result)
            text = generated.read_text()
            assert 's_invoke_' in text
            assert '$callback' in text or len(re.findall(r'static .* sf1_\d+_\d+_\d+_\d+\(', text)) > 8, text[:4000]
            native()
        assert compile_source('--reuse-slots', source).returncode == 0
        reused = generated.read_text()
        for flag, policy in (('--loan-audit', ['--reuse-slots']), ('--slot-audit', [])):
            result = compile_source(flag, *policy, source)
            assert result.returncode == 0, result
            native()
            if flag == '--loan-audit':
                check_loans(reused, generated.read_text())
            else:
                check_slots(generated.read_text(), reused)
        assert compile_source(source).returncode == 0
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(extra=('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # Ordinary generic library functions, including return inference and
        # a foreign function reference with a different scalar result type.
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/Functional.sirius', root/'Std/Functional.sirius')
        (root/'Other.sirius').write_text('''inline C """
    static double widen(int64_t x) { return (double)x + 0.5; }
"""
export extern C def widen(x: i64) -> f64
export def twice(x: i64) -> i64
	return x * 2
''')
        (root/'Main.sirius').write_text('''import Std.Functional alias F
import Other alias O
def apply(f, x)
	return f(x)
def main() -> i64
	let a = [1,2,3]
	let b = F.map_same(a, O.twice)
	let c = F.map_append(a, O.widen, Array[f64].with_capacity(len(a)))
	print(a[!1])
	print(b[!1])
	print(c[!2])
	print(apply(O.twice, 7))
	print(len(F.map_same(Array[i64](), O.twice)))
	return 0
''')
        result = compile_source('--compile-modules', root, 'Main')
        assert result.returncode == 0, result
        native(b'2\n4\n3.5\n14\n0\n')
        for body in ('let a = twice\n\tlet b = a()', 'let a = twice\n\tlet b = a(1.0)',
                     'let a: Fn[f64, f64] = twice', 'let a = effect', 'let a = managed\n\tlet b = a(1)',
                     'let a = twice\n\tlet b = a == a', 'let a = [twice]\n\tlet b = a == a',
                     'let a = Box(twice)\n\tlet b = a == a'):
            source.write_text(FUNCTIONS + 'def main() -> i64\n\t' + body + '\n\treturn 0\n')
            result = compile_source(source)
            assert result.returncode == 1 and not generated.exists(), (body, result)
        # More distinct known callback identities than the clone budget:
        # specialization is optional, so every invocation must still work.
        targets = 66
        source.write_text(''.join(f'def cb{i}(x: i64) -> i64\n\treturn x + {i}\n' for i in range(targets))
                          + 'def apply(f: Fn[i64, i64], x: i64) -> i64\n\treturn f(x)\n'
                          + 'def main() -> i64\n'
                          + ''.join(f'\tprint(apply(cb{i}, 10))\n' for i in range(targets))
                          + '\treturn 0\n')
        result = compile_source(source)
        assert result.returncode == 0, result
        definitions = re.findall(r'^static inline [^\n]* sf1_\d+_\d+_\d+_\d+\([^\n]*\) \{', generated.read_text(), re.MULTILINE)
        assert len(definitions) == targets + 2 + 64, len(definitions)
        native(''.join(f'{10+i}\n' for i in range(targets)).encode())
        verifier = cache.rewrite_driver('rewrite-function-values-ir', DRIVERS / 'function_values_ir.sirius', extra_modules=MODULES)
        result = run_command([verifier], capture_output=True, timeout=30)
        assert result.returncode == 0, result
        generated.write_bytes(result.stdout)
        native(b'changed!\n')
        print('PASS scalar Fn values, callback specialization, generic library loops, ownership and invalid inputs; managed MIR verifier and overwrite')


if __name__ == '__main__':
    main()
