#!/usr/bin/env python3
"""Trusted scalar C externals: raw blocks, typed ABI, imports and verifier."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c, C_FLAGS, link_flags
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, DRIVERS
from project_paths import ROOT
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans


NATIVE = '''inline C """
    #include <math.h>
    /* Sirius does not lex the braces, quotes, spaces or escapes here. */
    static int64_t negative(int64_t x) { return x < 0 ? x : -x; }
    static bool is_negative(int64_t x) { return x < 0; }
    static int64_t min_number(void) { return INT64_MIN; }
    static double mixed(int64_t x, bool b, double z, int64_t y) {
        return b ? (double)x + z - (double)y : z;
    }
    static int64_t v(int64_t p0) { return p0; }
    static int64_t p0(int64_t x) { return x + 1; }
    static inline int64_t hidden(int64_t x) { return x; }
    static int64_t c_escape(void) { return '\\n'; }
"""
export extern C def negative(x: i64) -> i64
export extern C def is_negative(x: i64) -> bool
export extern C def min_number() -> i64
export extern C def mixed(x: i64, b: bool, z: f64, y: i64) -> f64
export extern C def sqrt(x: f64) -> f64
export extern C def v(x: i64) -> i64
export extern C def p0(x: i64) -> i64
export extern C def c_escape() -> i64
'''
BODY = '''def main() -> i64
	let retained = ["old", "value"]
	var copy = retained
	copy[!0] = "new"
	print(negative(7))
	print(negative(-9))
	print(is_negative(-7))
	print(is_negative(7))
	print(min_number())
	print(sqrt(81.0))
	print(mixed(-4, true, 0.5, 2))
	print(v(-123))
	print(p0(-123))
	print(c_escape())
	print(retained[!0])
	print(copy[!0])
	return 0
'''
EXPECTED = b'-7\n-9\ntrue\nfalse\n-9223372036854775808\n9\n-5.5\n-123\n-122\n10\nold\nnew\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-ffi-') as td:
        root = Path(td)
        source, generated, binary = root/'Single.sirius', root/'generated.c', executable_path(root/'native')
        flags = ('-DSIRIUS_ARC_AUDIT',)
        runtime = cache.runtime(flags)

        def compile_source(*args):
            return run_command([compiler, *args, generated], capture_output=True, timeout=90)

        def native(extra=()):
            compile_c(cc, generated, binary, cache.runtime(flags + extra), extra_flags=flags + extra + ('-I', str(ROOT/'tools')))
            result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == EXPECTED and not result.stderr, result

        # CRLF in the raw block must neither affect its bytes nor break line accounting.
        source.write_bytes((NATIVE + BODY).replace('\n', '\r\n').encode())
        for policy in policies:
            result = compile_source(*policy, source)
            assert result.returncode == 0, (policy, result)
            text = generated.read_text()
            assert text.count('static int64_t negative(int64_t x)') == 1
            assert 'extern int64_t (negative)(int64_t);' in text
            assert 'extern double (sqrt)(double);' in text
            native()
        assert compile_source('--reuse-slots', source).returncode == 0
        reused = generated.read_text()
        for mode, policy in (('--loan-audit', ['--reuse-slots']), ('--slot-audit', [])):
            result = compile_source(mode, *policy, source)
            assert result.returncode == 0, result
            native()
            audited = generated.read_text()
            if mode == '--loan-audit':
                check_loans(reused, audited)
            else:
                check_slots(audited, reused)
        result = compile_source(source)
        assert result.returncode == 0, result
        native(('-O2', '-ffp-contract=off'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))

        # Module graph emits raw blocks once, even through a diamond. External
        # symbols are not module-qualified; Sirius declarations are.
        (root/'Native.sirius').write_text(NATIVE + 'extern C def hidden(x: i64) -> i64\n')
        (root/'Other.sirius').write_text('import Native alias N\nexport def forward(x: i64) -> i64\n\treturn N.negative(x)\n')
        body = BODY.replace('negative(', 'N.negative(').replace('is_N.negative(', 'N.is_negative(')
        for name in ('min_number', 'sqrt', 'mixed', 'v', 'p0', 'c_escape'):
            body = body.replace(name+'(', 'N.'+name+'(')
        body = body.replace('N.negative(7)', 'O.forward(7)')
        (root/'Main.sirius').write_text('import Other alias O\nimport Native alias N\n'+body)
        result = compile_source('--compile-modules', root, 'Main')
        assert result.returncode == 0, result
        text = generated.read_bytes()
        assert text.count(b'static int64_t negative(int64_t x)') == 1
        assert compile_source('--compile-modules', root, 'Main').returncode == 0 and text == generated.read_bytes()
        native()
        (root/'Main.sirius').write_text('import Native alias N\ndef main() -> i64\n\treturn N.hidden(0)\n')
        result = compile_source('--compile-modules', root, 'Main')
        assert result.returncode == 1 and b'unknown or ambiguous function' in result.stderr, result

        # Native effects remain sequenced even when their result is unused and
        # when calls pass through wrappers or imported module declarations.
        effects = '''inline C """
static int64_t trace = 0;
static int64_t record_value(int64_t x) { trace = trace * 10 + x; return trace; }
static int64_t read_trace(void) { return trace; }
static int64_t event(int64_t x) { printf("%lld\\n", (long long)x); fflush(stdout); return x; }
"""
export extern C impure def record_value(x: i64) -> i64
export extern C impure def read_trace() -> i64
export extern C impure def event(x: i64) -> i64
export def forward(x: i64) -> i64
\treturn record_value(x)
export def pure(x: i64) -> i64
\treturn x + 1
'''
        (root/'Effects.sirius').write_text(effects)
        (root/'Main.sirius').write_text('import Effects alias E\ndef main() -> i64\n\tlet f: Fn[i64, i64] = E.pure\n\tlet first = E.record_value(1)\n\tlet ignored = E.forward(2)\n\tprint(E.record_value(3))\n\tprint(E.read_trace())\n\tprint(f(0))\n\treturn 0\n')
        for policy in policies:
            mode = '--compile-modules' + (policy[0][1:] if policy else '')
            result = compile_source(mode, root, 'Main')
            assert result.returncode == 0, (policy, result)
            compile_c(cc, generated, binary, runtime, extra_flags=flags + ('-O2', '-ffp-contract=off'))
            result = run_command([binary], capture_output=True, timeout=30)
            assert result.returncode == 0 and normalize_newlines(result.stdout) == b'123\n123\n1\n' and not result.stderr, result

        # Exercise outlined kernels and callback specialization on both sides
        # of effects, with loop, short-circuit, trap and CoW boundaries. The
        # C event flushes stdout so the pre-trap effect remains observable.
        (root/'Main.sirius').write_text('''import Effects alias E
def work(f: Fn[i64, i64], a: Array[i64]) -> i64
\tlet ignored = E.event(1)
\tlet first = a * 2 + 1
\tlet ignored2 = E.event(2)
\tlet second = first * 3 + 1
\tvar rows = a
\tfor i in 0..len(rows)
\t\trows[!i] = rows[!i] + E.event(i + 3)
\tlet flag = E.event(0) > 0
\tif flag and E.event(9) > 0
\t\tlet unreachable = E.event(9)
\tif not flag or E.event(9) > 0
\t\tlet ignored4 = E.event(5)
\treturn f(second[!0] + rows[!0])
def fail(a: Array[i64], b: Array[i64]) -> i64
\tlet ignored = E.event(6)
\tlet result = a * 2 + b
\tlet unreachable = E.event(7)
\treturn len(result)
def main(args) -> i64
\tif len(args) > 1
\t\treturn fail([1, 2], [3, 4, 5])
\tvar a = [2, 4]
\tlet snapshot = a
\tprint(work(E.pure, a))
\ta[!0] = 8
\tprint(snapshot[!0])
\tprint(a[!0])
\treturn 0
''')
        for policy in policies:
            mode = '--compile-modules' + (policy[0][1:] if policy else '')
            result = compile_source(mode, root, 'Main')
            assert result.returncode == 0, (policy, result)
            assert 'S_ARRAY_FUSION_KERNEL' in generated.read_text(), policy
            for variant in ((), ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',), ('-DSIRIUS_ARRAY_FRESH_RESULT',)):
                cflags = flags + variant + ('-O2', '-ffp-contract=off')
                compile_c(cc, generated, binary, cache.runtime(cflags), extra_flags=cflags)
                result = run_command([binary], capture_output=True, timeout=30)
                assert result.returncode == 0 and normalize_newlines(result.stdout) == b'1\n2\n3\n4\n0\n5\n22\n2\n8\n' and not result.stderr, (policy, variant, result)
                result = run_command([binary, 'trap'], capture_output=True, timeout=30)
                assert result.returncode == 1 and normalize_newlines(result.stdout) == b'6\n' and b'array shape mismatch' in result.stderr, (policy, variant, result)

        for statement in ('let f: Fn[i64, i64] = E.record_value',
                          'let f: Fn[i64, i64] = E.forward',
                          'let a = map_intrinsic(E.record_value, [1])',
                          'let a = map_intrinsic(E.forward, Array[i64]())'):
            (root/'Main.sirius').write_text('import Effects alias E\ndef main() -> i64\n\t' + statement + '\n\treturn 0\n')
            result = compile_source('--compile-modules', root, 'Main')
            assert result.returncode == 1 and b'map callback must be pure' in result.stderr and b'record_value' in result.stderr and not generated.exists(), (statement, result)
            if 'E.forward' in statement:
                assert b'forward' in result.stderr, (statement, result)

        main_src = 'def main() -> i64\n\treturn 0\n'
        invalid = [
            ('inline C """\n    int x;\n', 'UNCLOSED_STRING'),
            ('inline C "not a block"\n'+main_src, 'triple-quoted C source'),
            ('inline Python """x"""\n'+main_src, "expected 'C'"),
            ('export inline C """x"""\n'+main_src, 'export requires a declaration'),
            ('extern C def x(a) -> i64\n'+main_src, 'external parameter requires'),
            ('extern C def x(a: Array[i64]) -> i64\n'+main_src, 'external parameter requires'),
            ('extern C def x(a: string) -> i64\n'+main_src, 'external parameter requires'),
            ('extern C def x()\n'+main_src, 'external return requires'),
            ('extern C def x() -> string\n'+main_src, 'external return requires'),
            ('extern C def main() -> i64\n', 'main cannot be external'),
            ('extern C def s_ffi_arg0() -> i64\n'+main_src, 'reserved external symbol'),
            ('extern C def x() -> i64\n\treturn 1\n'+main_src, "expected 'def'"),
            ('extern C def x(a: i64) -> i64\nextern C def x(a: i64) -> i64\n'+main_src, 'duplicate function'),
            ('extern C def x(a: i64) -> i64\ndef main() -> i64\n\treturn x(true)\n', 'argument type mismatch'),
            ('extern C def x(a: i64) -> i64\ndef main() -> i64\n\treturn x()\n', 'argument count'),
        ]
        for contents, expected in invalid:
            source.write_text(contents)
            result = compile_source(source)
            assert result.returncode == 1 and expected.encode() in result.stderr and not generated.exists(), (contents, expected, result)
        source.write_bytes(b'inline C """\r\n    /* raw */\r\n"""\r\ndef main() -> i64\r\n\treturn unknown\r\n')
        result = compile_source(source)
        assert result.returncode == 1 and b'5: unknown name: unknown' in result.stderr, result

        # A C ABI mismatch must be diagnosed by the C compiler, not silently
        # accepted as a conversion at the call site. Cross-module incompatible
        # declarations of the same symbol must also be rejected.
        source.write_text('inline C """static double wrong(double x) {return x;}"""\n'
                          'extern C def wrong(x: i64) -> i64\ndef main() -> i64\n\treturn wrong(1)\n')
        assert compile_source(source).returncode == 0
        def c_reject():
            result = run_command([cc, *C_FLAGS, '-Wno-unused-function', '-I', RUNTIME, '-fsyntax-only', generated], capture_output=True, timeout=30)
            assert result.returncode != 0 and b'wrong' in result.stderr, result
        c_reject()
        (root/'A.sirius').write_text('export extern C def wrong(x: i64) -> i64\n')
        (root/'B.sirius').write_text('export extern C def wrong(x: f64) -> f64\n')
        (root/'Main.sirius').write_text('import A alias A\nimport B alias B\ndef main() -> i64\n\tprint(B.wrong(1.0))\n\treturn A.wrong(1)\n')
        assert compile_source('--compile-modules', root, 'Main').returncode == 0
        c_reject()

        # Verify the hand-written typed MIR boundary independently of parsing.
        for path in MODULES:
            (root/path.name).write_bytes(path.read_bytes())
        (root/'Verify.sirius').write_bytes((DRIVERS/'ffi_ir.sirius').read_bytes())
        result = compile_source('--compile-modules', root, 'Verify')
        assert result.returncode == 0, result
        compile_c(cc, generated, binary, runtime, extra_flags=flags)
        result = run_command([binary, root], capture_output=True, timeout=30)
        assert result.returncode == 0 and not result.stderr, result
        # Compile and execute the hand-built split MIR, including a literal in
        # the same function as a foreign call, under both ARC and loan audits.
        split_flags = (*flags, '-DSIRIUS_STATIC_STRINGS')
        split_sources = [root / f'ffi_split{suffix}' for suffix in ('.c', '.dispatch.c', '.literals.c')]
        run_command([cc, *C_FLAGS, *split_flags, '-I', RUNTIME, '-I', ROOT / 'tools',
                     *split_sources, cache.runtime(split_flags), *link_flags(cc), '-o', binary],
                    capture_output=True, check=True, timeout=90)
        env = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1',
                   SIRIUS_ARC_AUDIT_REPORT='1')
        result = run_command([binary], env=env, capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
            0, b'foreign literal\n', b'Sirius ARC audit: clean exit\n'), result
        float_sources = [root / f'ffi_float_split{suffix}' for suffix in ('.c', '.dispatch.c', '.literals.c')]
        assert float_sources[0].read_text(encoding='utf-8').count('static inline S_Array *s_array_f64_fma(') == 1
        for unit in float_sources[1:]:
            assert 'static inline S_Array *s_array_f64_fma(' not in unit.read_text(encoding='utf-8')
        run_command([cc, *C_FLAGS, *split_flags, '-I', RUNTIME, '-I', ROOT / 'tools',
                     *float_sources, cache.runtime(split_flags), *link_flags(cc), '-o', binary],
                    capture_output=True, check=True, timeout=90)
        result = run_command([binary], env=env, capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
            0, b'5\n', b'Sirius ARC audit: clean exit\n'), result
    print('PASS scalar FFI: raw C, C ABI, modules, policies, audits, invalid declarations and typed MIR')


if __name__ == '__main__':
    main()
