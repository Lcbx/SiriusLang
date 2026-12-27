#!/usr/bin/env python3
"""Statically named, N-ary scalar maps: typing, purity, broadcasting and ownership."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

NATIVE = '''inline C """
    #include <math.h>
    static double blend(int64_t x, double y, bool use, double z) {
        return use ? (double)x + y * z : y;
    }
    static int64_t flip(int64_t x) { return x < 0 ? x : -x; }
"""
export extern C def sqrt(x: f64) -> f64
export extern C def blend(x: i64, y: f64, use: bool, z: f64) -> f64
export extern C def flip(x: i64) -> i64
'''
FUNCTIONS = '''def twice(x: i64) -> i64
	return x * 2

def negative(x: i64) -> bool
	return x < 0

def invert(x: bool) -> bool
	return not x

def choose(flag: bool, x: i64, y: i64) -> i64
	if flag
		return x
	return y

def recurse(x: i64) -> i64
	if x <= 0
		return 0
	return 1 + recurse(x - 1)

def local_alloc(x: i64) -> i64
	let values = map_intrinsic(twice, [x, x + 1])
	return values[!1]

def roots(x: Array[f64])
	return map_intrinsic(sqrt, x)

def mark(x: i64) -> i64
	print(x)
	return x

def dangerous(x: i64, y: i64) -> i64
	return x / y
'''
BODY = '''def main() -> i64
	var a = [-7, 0, 5]
	let saved = a
	a = map_intrinsic(twice, a)
	print(a[!0])
	print(saved[!0])
	print(a[!2])
	let c = map_intrinsic(choose, [false, true, true], a, [-1])
	print(c[!0])
	print(c[!1])
	print(c[!2])
	let flags = map_intrinsic(invert, map_intrinsic(negative, saved))
	print(flags[!0])
	print(flags[!1])
	print(flags[!2])
	let r = roots([4.0, 9.0, 16.0])
	print(r[!0])
	print(r[!2])
	let q = map_intrinsic(blend, saved, [0.5], [true, false, true], 2.0)
	print(q[!0])
	print(q[!1])
	print(q[!2])
	let f = map_intrinsic(flip, [(-9223372036854775807 - 1), 4])
	print(f[!0])
	print(f[!1])
	let recursed = map_intrinsic(recurse, [1, 3])
	print(recursed[!1])
	let nested = map_intrinsic(local_alloc, [3, 5])
	print(nested[!0])
	print(nested[!1])
	let empty = map_intrinsic(dangerous, Array[i64](), 0)
	print(len(empty))
	print(len(map_intrinsic(blend, [0], Array[f64](), true, 0.0)))
	print(len(map_intrinsic(invert, Array[bool]())))
	let ordered = map_intrinsic(choose, [true], mark(11), mark(12))
	print(ordered[!0])
	return 0
'''
EXPECTED = b'-14\n-7\n10\n-1\n0\n10\nfalse\ntrue\ntrue\n2\n4\n-6\n0.5\n6\n-9223372036854775808\n-4\n3\n8\n12\n0\n0\n0\n11\n12\n11\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-map-') as td:
        root = Path(td)
        source, generated, binary = root/'Single.sirius', root/'generated.c', executable_path(root/'native')
        def compile_source(*args):
            generated.unlink(missing_ok=True)
            return run_command([compiler, *args, generated], capture_output=True, timeout=90)
        def native(expected=EXPECTED, extra=(), audit=True):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'} if audit else {}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == expected and not result.stderr, result
        source.write_text(NATIVE + FUNCTIONS + BODY)
        for policy in policies:
            result = compile_source(*policy, source)
            assert result.returncode == 0, (policy, result)
            text = generated.read_text()
            helpers = re.findall(r'static inline S_Array(?:_i64)? \*s_map_(sf1_\d+_\d+_\d+_\d+)\(', text)
            assert len(helpers) == len(set(helpers)) == 10, helpers
            assert 's_arc_audit_frame_enter(&map_frame' in text
            native()
        assert compile_source('--reuse-slots', source).returncode == 0
        reused = generated.read_text()
        for flag, policy in (('--loan-audit', ['--reuse-slots']), ('--slot-audit', [])):
            result = compile_source(flag, *policy, source)
            assert result.returncode == 0, result
            native()
            audited = generated.read_text()
            if flag == '--loan-audit':
                check_loans(reused, audited)
            else:
                check_slots(audited, reused)
        assert compile_source(source).returncode == 0
        native(extra=('-O2', '-ffp-contract=off'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(extra=('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        # A template preceding a callback forces ID remapping; imported C and
        # Sirius names must resolve by the ordinary module visibility rules.
        (root/'Native.sirius').write_text(NATIVE + 'extern C def hidden(x: i64) -> i64\n')
        (root/'Other.sirius').write_text('import Native alias N\ndef identity(x)\n\treturn x\nexport def root(x: f64) -> f64\n\treturn N.sqrt(x)\n')
        (root/'Main.sirius').write_text('import Other alias O\nimport Native alias N\ndef main() -> i64\n\tlet a = map_intrinsic(O.root, [9.0, 16.0])\n\tlet b = map_intrinsic(N.blend, [-2], a, true, 1.0)\n\tprint(b[!0])\n\tprint(b[!1])\n\treturn 0\n')
        result = compile_source('--compile-modules', root, 'Main')
        assert result.returncode == 0, result
        native(b'1\n2\n')
        (root/'Main.sirius').write_text('import Native alias N\ndef main() -> i64\n\tlet a = map_intrinsic(N.hidden, [1])\n\treturn 0\n')
        result = compile_source('--compile-modules', root, 'Main')
        assert result.returncode == 1 and b'visible named scalar function' in result.stderr, result
        # Invalid maps, including hidden effects in reachable recursive callees.
        prefix = NATIVE + FUNCTIONS
        invalid = [
            ('map_intrinsic(missing, [1])', b'visible named scalar function'),
            ('map_intrinsic(twice, 1)', b'requires at least one array'),
            ('map_intrinsic(twice, [1.0])', b'scalar argument type mismatch'),
            ('map_intrinsic(twice, [[1]])', b'scalar argument type mismatch'),
            ('map_intrinsic(twice, [1], [2])', b'argument count mismatch'),
            ('map_intrinsic(twice,)', b'argument count mismatch'),
            ('map_intrinsic(twice(1), [1])', b'expected'),
            ('map_intrinsic(mark, [1])', b'map callback must be pure'),
            ('map_intrinsic(roots, [1.0])', b'concrete scalar callback'),
        ]
        for expression, error in invalid:
            source.write_text(prefix + 'def main() -> i64\n\tlet a = ' + expression + '\n\treturn 0\n')
            result = compile_source(source)
            assert result.returncode == 1 and error in result.stderr and not generated.exists(), (expression, result)
        source.write_text(prefix + 'def effect(x: i64) -> i64\n\tif x == 0\n\t\treturn mark(x)\n\treturn indirect(x - 1)\ndef indirect(x: i64) -> i64\n\treturn effect(x)\ndef main() -> i64\n\tlet a = map_intrinsic(indirect, Array[i64]())\n\treturn 0\n')
        result = compile_source(source)
        assert result.returncode == 1 and b'map callback must be pure: mark' in result.stderr, result
        # Shape checks must precede callback traps. Empty maps above do not
        # evaluate the integer division callback even with a zero divisor.
        for expr, error in [('map_intrinsic(dangerous, [1,2], [0,0,0])', b'array shape mismatch'),
                            ('map_intrinsic(dangerous, [1,2], 0)', b'division by zero'),
                            ('map_intrinsic(dangerous, Array[i64](), [0,0])', b'array shape mismatch')]:
            source.write_text(prefix + 'def main() -> i64\n\tlet a = ' + expr + '\n\treturn len(a)\n')
            assert compile_source(source).returncode == 0
            compile_c(cc, generated, binary, cache.runtime())
            result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode != 0 and error in result.stderr and not result.stdout, (expr, result)
        verifier = cache.rewrite_driver('rewrite-map-ir', DRIVERS/'map_ir.sirius', extra_modules=MODULES)
        result = run_command([verifier], capture_output=True, timeout=30)
        assert result.returncode == 0, result
    print('PASS named scalar maps: N-ary/mixed broadcasting, direct calls, ARC roots, purity, imports, shape precedence, invalid MIR')


if __name__ == '__main__':
    main()
