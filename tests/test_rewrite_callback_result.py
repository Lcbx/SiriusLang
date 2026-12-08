#!/usr/bin/env python3
"""Compile-time callback result projection and ordinary library mapping."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

FUNCTIONS = '''import Std.FunctionalCore alias F
import Native alias N

def negative(x: i64) -> bool
	return x < 0

def twice(x: i64) -> i64
	return 2 * x

def plus(x: i64) -> i64
	return x + 1

def dangerous(x: i64) -> i64
	return 1 / x

def choose(flag: bool) -> Fn[i64, i64]
	if flag
		return twice
	return plus

def forward(values, callback)
	return F.map(values, callback)

def first(values, callback)
	return forward(values, callback)[!0]

def empty(callback)
	return Array[Fn.result_type(callback)]()

def typed_empty(callback: Fn[i64, bool])
	return Array[Fn.result_type(callback)].with_capacity(2)

def through_alias(callback)
	let f = callback
	var result = Array[Fn.result_type(f)]()
	result = result.append(f(-1))
	return result

def map(x: i64) -> i64
	return x + 7
'''
# No Array[bool] annotation, literal or intrinsic map in this graph: a
# constructed result must intern a previously absent descriptor on demand.
BODY = '''def main() -> i64
	let a = [-1, 0, 3]
	let flags = forward(a, negative)
	print(flags[!0])
	print(flags[!2])
	print(first(a, negative))
	let result = F.map(a, N.widen)
	print(result[!2])
	let dynamic = choose(false)
	print(F.map(a, dynamic)[!2])
	print(len(F.map(Array[i64](), dangerous)))
	print(len(empty(N.widen)))
	print(len(typed_empty(negative)))
	print(through_alias(negative)[!0])
	let alias = negative
	var direct = Array[Fn.result_type(alias)].with_capacity(1)
	direct = direct.append(true)
	print(direct[!0])
	print(a[!0])
	print(map(5))
	return 0
'''
EXPECTED = b'true\nfalse\ntrue\n3.5\n4\n0\n0\n0\ntrue\ntrue\n-1\n12\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='callback-result-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/FunctionalCore.sirius', root/'Std/FunctionalCore.sirius')
        (root/'Native.sirius').write_text('''inline C """
    static double widen(int64_t x) { return (double)x + 0.5; }
"""
export extern C def widen(x: i64) -> f64
''')
        source, generated, binary = root/'Main.sirius', root/'generated.c', executable_path(root/'native')
        def compile_source(*args):
            generated.unlink(missing_ok=True)
            policy = next((arg for arg in args if arg in {p[0] for p in POLICIES if p}), '')
            options = [arg for arg in args if arg != policy]
            return run_command([compiler, *options, '--compile-modules' + (policy[1:] if policy else ''), root, 'Main', generated], capture_output=True, timeout=90)
        def native(extra=(), expected=EXPECTED):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, result
        source.write_text(FUNCTIONS + BODY)
        for policy in POLICIES:
            result = compile_source(*policy)
            assert result.returncode == 0, (policy, result)
            assert 's_map_' not in generated.read_text(), 'library map must not lower to intrinsic'
            native()
        assert compile_source('--reuse-slots').returncode == 0
        reused = generated.read_text()
        for flag, policy in (('--loan-audit', ['--reuse-slots']), ('--slot-audit', [])):
            result = compile_source(flag, *policy)
            assert result.returncode == 0, result
            native()
            if flag == '--loan-audit':
                check_loans(reused, generated.read_text())
            else:
                check_slots(generated.read_text(), reused)
        assert compile_source().returncode == 0
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(extra=('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # No concrete Fn query or explicit bool array in this graph. Both
        # inferred generic and fully annotated wrappers use the ordinary
        # concrete checker to instantiate the imported named signature.
        source.write_text("""import Std.FunctionalCore alias F

def negative(x: i64) -> bool
	return x < 0

def forward(values, callback)
	return F.map(values, callback)

def named(values)
	return F.map(values, negative)

def fixed(values: Array[i64])
	return named(values)

def main() -> i64
	print(forward([1, -1], negative)[!1])
	print(fixed([1, -1])[!1])
	return 0
""")
        result = compile_source()
        assert result.returncode == 0, result
        assert 's_map_' not in generated.read_text()
        native(expected=b'true\ntrue\n')
        for body in ('let a = empty(1)', 'let a = F.map([1], 1)',
                     'let a = F.map([1.0], negative)',
                     'let a = Array[Fn.result_type(missing)]()',
                     'let f = 1\n\tlet a = Array[Fn.result_type(f)].with_capacity(1)',
                     'let f = negative\n\tlet a = Array[Fn.result_type(f)]().append(1)',
                     'let f = negative\n\tlet a = Array[Fn.result_type(f)].with_capacity(1.0)',
                     'let f = negative\n\tlet a = Array[Fn.result_type(f())]()'):
            source.write_text(FUNCTIONS + 'def main() -> i64\n\t' + body + '\n\treturn 0\n')
            result = compile_source()
            assert result.returncode == 1 and not generated.exists(), (body, result)
        print('PASS callback result type construction, ordinary library map, empty results, forwarding and ownership')


if __name__ == '__main__':
    main()
