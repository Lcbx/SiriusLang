#!/usr/bin/env python3
"""Consuming aggregate-array transformations: compiled callers and ARC roots."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path
from rewrite_paths import DRIVERS, ENTRY, MODULES
from test_support import ownership_policies, run_command
from soa_scalar_reference import exclusion_counts

SOURCE = '''rec Pair(a: i64, b: i64)
def step(p: SoA[Pair], bias: Array[i64], factor: i64) -> SoA[Pair]
	var q = p
	q.a = q.a * factor + bias
	return q
def main() -> i64
	var q = SoA[Pair]().append(Pair(1, 11)).append(Pair(2, 12)).append(Pair(3, 13))
	let saved = q
	q = step(q, [4], 2)
	print(q.a[!0])
	print(q.b[!-1])
	print(saved.a[!0])
	let previous = q.a
	q.a = previous * 2 + 1
	print(previous[!0])
	print(q.a[!0])
	return 0
'''

RECORD_SOURCE = SOURCE.replace('rec Pair(a: i64, b: i64)',
    'rec Pair(a: Array[i64], b: Array[i64])').replace('SoA[Pair]', 'Pair').replace(
    'Pair().append(Pair(1, 11)).append(Pair(2, 12)).append(Pair(3, 13))',
    'Pair([1, 2, 3], [11, 12, 13])')

# The public source function owns p0 and borrows the bias in the default ABI.
# Directly exercise its entire compiled path, not merely the synthetic helper.
PROBE = r'''
#include <assert.h>
#include <stdlib.h>
static SOA rows(size_t n) {
    int64_t a[] = {1,2,3}, b[] = {11,12,13};
    return (SOA){.f0=s_array_i64_make(n,a), .f1=s_array_i64_make(n,b)};
}
static void check(S_Array_i64 *a, int64_t x, int64_t y, int64_t z) {
    assert(a->length == 3 && a->data[0] == x && a->data[1] == y && a->data[2] == z);
}
static SOA trap_saved;
static void check_trap_snapshot(void) {
    assert(trap_saved.f0->data[0] == 1 && trap_saved.f1->data[0] == 11);
    fputs("snapshot unchanged before trap\n", stderr);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    if (argc > 1) {
        size_t n = argv[1][0] == 'l' ? 1 : 3;
        trap_saved = rows(n);
        int64_t other[] = {4, 5};
        S_Array_i64 *bias = s_array_i64_make(2, other);
        assert(atexit(check_trap_snapshot) == 0);
        (void)STEP(retain_SOA(trap_saved), bias, 2);
        return 2;
    }
    int64_t four = 4;
    S_Array_i64 *bias = s_array_i64_make(1, &four);
    SOA p = rows(3);
    uint64_t id = s_arc_audit_identity(p.f0), other = s_arc_audit_identity(p.f1);
    size_t cap = p.f0->capacity;
    assert(id && other && p.f0->refcount == 1);
    SOA q = STEP(p, bias, 2);
    check(q.f0, 6, 8, 10); check(q.f1, 11, 12, 13);
#if defined(SIRIUS_ARRAY_FRESH_RESULT) || defined(SIRIUS_ARRAY_UNFUSED_REFERENCE)
    assert(s_arc_audit_identity(q.f0) != id); (void)cap;
#else
    assert(s_arc_audit_identity(q.f0) == id && q.f0->capacity == cap);
#endif
    assert(s_arc_audit_identity(q.f1) == other);
    const void *roots[] = {q.f0, q.f1, bias};
    s_arc_audit_check_roots(roots, 3);
    release_SOA(q);

    /* Shared receiver: sibling identity is preserved, selected column detaches. */
    p = rows(3); id = s_arc_audit_identity(p.f0);
    q = STEP(retain_SOA(p), bias, 2);
    check(p.f0, 1, 2, 3); check(q.f0, 6, 8, 10);
    assert(s_arc_audit_identity(q.f0) != id && p.f1 == q.f1);
    const void *shared[] = {p.f0,p.f1,q.f0,q.f1,bias};
    s_arc_audit_check_roots(shared,5);
    release_SOA(p); release_SOA(q);
    s_array_i64_release(bias);

    /* Two columns of one aggregate share storage. Keep the sibling intact. */
    p = rows(3);
    s_array_i64_release(p.f1); p.f1 = s_array_i64_retain(p.f0);
    id = s_arc_audit_identity(p.f0);
    q = STEP(p, p.f1, 2);
    check(q.f0, 3, 6, 9); check(q.f1, 1, 2, 3);
    assert(s_arc_audit_identity(q.f0) != id && s_arc_audit_identity(q.f1) == id);
    const void *siblings[] = {q.f0,q.f1};
    s_arc_audit_check_roots(siblings,2);
    release_SOA(q);

    /* Explicit projected snapshot, with no second aggregate credit. */
    p = rows(3); S_Array_i64 *saved = s_array_i64_retain(p.f0);
    q = STEP(p, saved, 2);
    check(saved, 1, 2, 3); check(q.f0, 3, 6, 9);
    assert(q.f0 != saved);
    const void *projection[] = {q.f0,q.f1,saved};
    s_arc_audit_check_roots(projection,3);
    release_SOA(q); s_array_i64_release(saved);

#ifdef ORDINARY_RECORD
    /* A singleton field can grow, unlike a logical SoA column. The sibling
       can have an independent length and must retain its identity. */
    p = rows(1); id = s_arc_audit_identity(p.f0);
    s_array_i64_release(p.f1);
    int64_t sibling[] = {11,12,13};
    p.f1 = s_array_i64_make(3, sibling);
    other = s_arc_audit_identity(p.f1);
    int64_t grow[] = {4,5};
    bias = s_array_i64_make(2, grow);
    q = STEP(p, bias, 2);
    assert(q.f0->length == 2 && q.f0->data[0] == 6 && q.f0->data[1] == 7);
    assert(s_arc_audit_identity(q.f0) != id && s_arc_audit_identity(q.f1) == other);
    check(q.f1, 11, 12, 13);
    const void *grown[] = {q.f0,q.f1,bias};
    s_arc_audit_check_roots(grown,3);
    release_SOA(q); s_array_i64_release(bias);
#endif

    /* Zero-length inputs and singleton scalar-like broadcasting. */
    p = rows(0); bias = s_array_i64_make(1, &four);
    q = STEP(p, bias, 2);
    assert(q.f0->length == 0 && q.f1->length == 0);
    release_SOA(q); s_array_i64_release(bias);
    s_arc_audit_check_roots(NULL,0);
    return 0;
}
'''



# Generic f64 storage is opaque: exercise its public typed-cell API rather
# than using the specialized integer buffer layout in the probe above.
FLOAT_PROBE = r'''
#include <assert.h>
#include <stdlib.h>
static S_Array *cells(size_t n, const double *data) {
    return s_array_make(n, data, sizeof(double), NULL, NULL);
}
static void check(S_Array *a, size_t n, const double *data) {
    assert(s_array_length(a) == n);
    for (size_t i = 0; i < n; ++i) assert(s_array_f64_data(a)[i] == data[i]);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    const double input[] = {1,2,3}, expected[] = {6,8,10}, four = 4;
    S_Array *bias = cells(1, &four);
    SOA p = {.f0=cells(3,input), .f1=cells(3,input)};
    uint64_t id = s_arc_audit_identity(p.f0), other = s_arc_audit_identity(p.f1);
    SOA q = STEP(p, bias, 2.0);
    check(q.f0,3,expected); check(q.f1,3,input);
#if defined(SIRIUS_ARRAY_FRESH_RESULT) || defined(SIRIUS_ARRAY_UNFUSED_REFERENCE)
    assert(s_arc_audit_identity(q.f0) != id);
#else
    assert(s_arc_audit_identity(q.f0) == id);
#endif
    assert(s_arc_audit_identity(q.f1) == other);
    const void *roots[] = {q.f0,q.f1,bias};
    s_arc_audit_check_roots(roots,3);
    release_SOA(q);

    /* Shared receiver and independently retained sibling alias. */
    p = (SOA){.f0=cells(3,input), .f1=cells(3,input)};
    q = STEP(retain_SOA(p), bias, 2.0);
    check(p.f0,3,input); check(q.f0,3,expected);
    assert(p.f0 != q.f0 && p.f1 == q.f1);
    release_SOA(p); release_SOA(q);
    p.f0 = cells(3,input); p.f1 = s_array_retain(p.f0);
    q = STEP(p,bias,2.0);
    check(q.f0,3,expected); check(q.f1,3,input);
    assert(q.f0 != q.f1);
    release_SOA(q); s_array_release(bias);

    /* Growth is legal only for the ordinary record. */
    p = (SOA){.f0=cells(1,input), .f1=cells(1,input)};
    bias = cells(2,input);
    if (argc > 1) {
        (void)STEP(p,bias,2.0);
        return 2;
    }
#ifdef ORDINARY_RECORD
    q = STEP(p,bias,2.0);
    const double grown[] = {3,4};
    check(q.f0,2,grown); check(q.f1,1,input);
    release_SOA(q);
#else
    release_SOA(p);
#endif
    s_array_release(bias);
    s_arc_audit_check_roots(NULL,0);
    return 0;
}
'''


def test_float_and_singleton(cc, cache, compiler, audit, policies):
    env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'region.sirius', root/'region.c'
        binary = executable_path(root/'region')
        def emit(text, *policy):
            source.write_text(text, encoding='utf-8')
            run_command([str(compiler), *policy, str(source), str(generated)], check=True, timeout=120)
            return generated.read_text(encoding='utf-8')
        for ordinary in (False, True):
            record = 'Pair' if ordinary else 'SoA[Pair]'
            field = 'Array[f64]' if ordinary else 'f64'
            value = 'Pair([1.0,2.0,3.0], [1.0,2.0,3.0])' if ordinary else (
                'SoA[Pair]().append(Pair(1.0,1.0)).append(Pair(2.0,2.0)).append(Pair(3.0,3.0))')
            text = f'''rec Pair(a: {field}, b: {field})
def step(p: {record}, bias: Array[f64], factor: f64) -> {record}
\tvar q = p
\tq.a = q.a * factor + bias
\treturn q
def main() -> i64
\tvar q = {value}
\tlet saved = q
\tq = step(q, [4.0], 2.0)
\tprint(q.a[!0])
\tprint(saved.a[!0])
\treturn 0
'''
            for policy in policies:
                c = emit(text, *policy)
                assert exclusion_counts(c)['excluded_column_kernels'] == 0
                assert exclusion_counts(c)['excluded_fused_kernels'] == 1
                compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
                r = run_command([str(binary)], env=dict(env, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1'), capture_output=True, timeout=30)
                assert r.returncode == 0 and r.stdout.splitlines() == [b'6', b'1'], (policy,r)
                assert b'Sirius ARC audit: clean exit' in r.stderr, r
            c = emit(text)
            match = re.search(r'static inline (Rst1_\d+_\d+_\d+_\d+) (sf1_\d+_\d+_\d+_\d+)\(\1 p0, S_Array \*p1, double p2\) \{\nS_MIR_FUNCTION', c)
            assert match, 'missing emitted f64 step'
            aggregate, function = match.groups()
            generated.write_text(c[:c.index('int main(')] + FLOAT_PROBE.replace('STEP',function).replace('SOA',aggregate), encoding='utf-8')
            configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',),
                              audit + ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',),
                              audit + ('-DSIRIUS_FIELD_RETAIN_REFERENCE',)]
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                configurations.append(audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
            for flags in configurations:
                if ordinary:
                    flags += ('-DORDINARY_RECORD',)
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
                r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert r.returncode == 0 and b'Sirius ARC audit: clean exit' in r.stderr, (flags,r)
                if not ordinary:
                    r = run_command([str(binary), 'grow'], env=env, capture_output=True, timeout=30)
                    assert r.returncode == 1 and b'SoA column length mismatch' in r.stderr, (flags,r)
        # Both integer and floating singleton SoA values use ordinary MIR.
        # Scalar-only numeric regions need no saved extent; independent array
        # operands require a checked extent even when broadcasting succeeds.
        for cell, handle, length, release, data in [
            ('i64', 'S_Array_i64', 'a->length', 's_array_i64_release', 'a->data'),
            ('f64', 'S_Array', 's_array_length(a)', 's_array_release', 's_array_f64_data(a)'),
        ]:
            one, two, four = ('1', '2', '4') if cell == 'i64' else ('1.0', '2.0', '4.0')
            singleton = f'''rec Single(a: {cell})
def scalar(p: SoA[Single], factor: {cell}) -> SoA[Single]
	var q = p
	q.a = q.a * factor + {four}
	return q
def step(p: SoA[Single], bias: Array[{cell}]) -> SoA[Single]
	var q = p
	q.a = q.a * {two} + bias
	return q
def main(cli_args) -> i64
	let q = SoA[Single]().append(Single({one}))
	let args = cli_args
	if len(args) > 1
		if args[!1] == "empty"
			print(len(step(q, Array[{cell}]())))
		elif args[!1] == "shape"
			print(len(step(q.append(Single({two})).append(Single({four})), [{one},{two}])))
		else
			print(len(step(q, [{one},{two}])))
	else
		print(step(q, [{four}]).a[!0])
		print(scalar(q, {two}).a[!0])
		print(len(scalar(SoA[Single](), {two})))
		print(len(step(SoA[Single](), [{four}])))
		print(len(step(SoA[Single](), Array[{cell}]())))
		print(q.a[!0])
	return 0
'''
            for policy in policies:
                c = emit(singleton, *policy)
                assert exclusion_counts(c)['excluded_column_kernels'] == 0, policy
                assert exclusion_counts(c)['excluded_fused_kernels'] == 2, policy
                # The only extent mismatch trap is in the array-operand helper.
                diagnostic = ''.join('\\%03o' % b for b in b'SoA column length mismatch')
                assert c.count('s_panic("' + diagnostic + '")') == 1, policy
                for flags in (audit, audit + ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)):
                    compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
                    r = run_command([str(binary)], env=dict(env, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1'), capture_output=True, timeout=30)
                    assert r.returncode == 0 and r.stdout.splitlines() == [b'6', b'6', b'0', b'0', b'0', b'1'] and b'Sirius ARC audit: clean exit' in r.stderr, (policy,flags,r)
                    for case, message in [('grow', b'SoA column length mismatch'), ('empty', b'SoA column length mismatch'), ('shape', b'array shape mismatch')]:
                        r = run_command([str(binary), case], env=env, capture_output=True, timeout=30)
                        assert r.returncode == 1 and message in r.stderr, (policy,flags,case,r)
            # Diagnostic escaping must work even when no function has a
            # runtime string slot (e.g. a purely numeric native program).
            numeric_only = singleton[:singleton.index('def main(')] + f'''def main() -> i64
	let q = SoA[Single]().append(Single({one}))
	print(step(q, [{four}]).a[!0])
	return 0
'''
            c = emit(numeric_only)
            assert c.count('s_panic("' + diagnostic + '")') == 1
            compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert r.returncode == 0 and r.stdout.splitlines() == [b'6'] and b'Sirius ARC audit: clean exit' in r.stderr, r
            c = emit(singleton, '--reuse-slots')
            from check_rewrite_slot_occupancy import check as check_slots
            from check_rewrite_loan_operands import check as check_loans
            assert check_slots(emit(singleton, '--slot-audit'), c)['excluded_column_kernels'] == 0
            assert check_loans(c, emit(singleton, '--loan-audit', '--reuse-slots'))['excluded_column_kernels'] == 0
            # Probe the scalar-only and checked helpers through actual compiled
            # callers. A successful unique transform keeps its buffer identity.
            c = emit(singleton)
            scalar = re.search(r'static inline (Rst1_\d+_\d+_\d+_\d+) (sf1_\d+_\d+_\d+_\d+)\(\1 p0, (?:uint64_t|double) p1\) \{\nS_MIR_FUNCTION', c)
            step = re.search(r'static inline (Rst1_\d+_\d+_\d+_\d+) (sf1_\d+_\d+_\d+_\d+)\(\1 p0, ' + handle + r' \*p1\) \{\nS_MIR_FUNCTION', c)
            assert scalar and step and scalar[1] == step[1], 'missing singleton source functions'
            aggregate = scalar[1]
            ctype = 'int64_t' if cell == 'i64' else 'double'
            factory = 's_array_i64_make(n, v)' if cell == 'i64' else 's_array_make(n, v, sizeof(double), NULL, NULL)'
            probe = f'''#include <assert.h>
static {handle} *cells(size_t n, const {ctype} *v) {{ return {factory}; }}
static void check({handle} *a, size_t n, {ctype} first) {{
    assert({length} == n);
    if (n) assert({data}[0] == first);
}}
int main(int argc, char **argv) {{
    s_rewrite_init(argc, argv);
    const {ctype} values[] = {{1,2,3}}, four = 4;
    {handle} *bias = cells(1, &four);
    {aggregate} p = {{.f0=cells(3, values)}};
    uint64_t id = s_arc_audit_identity(p.f0);
    {aggregate} q = {scalar[2]}(p, 2);
    check(q.f0, 3, 6);
#if defined(SIRIUS_ARRAY_FRESH_RESULT) || defined(SIRIUS_ARRAY_UNFUSED_REFERENCE)
    assert(s_arc_audit_identity(q.f0) != id);
#else
    assert(s_arc_audit_identity(q.f0) == id);
#endif
    id = s_arc_audit_identity(q.f0);
    q = {step[2]}(q, bias);
    check(q.f0, 3, 16);
#if defined(SIRIUS_ARRAY_FRESH_RESULT) || defined(SIRIUS_ARRAY_UNFUSED_REFERENCE)
    assert(s_arc_audit_identity(q.f0) != id);
#else
    assert(s_arc_audit_identity(q.f0) == id);
#endif
    p = retain_{aggregate}(q);
    q = {step[2]}(q, bias);
    check(q.f0, 3, 36); check(p.f0, 3, 16);
    assert(q.f0 != p.f0);
    release_{aggregate}(p); release_{aggregate}(q); {release}(bias);
    s_arc_audit_check_roots(NULL, 0);
    return 0;
}}
'''
            generated.write_text(c[:c.index('int main(')] + probe, encoding='utf-8')
            configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',), audit + ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',)]
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                configurations.append(audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
            for flags in configurations:
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
                r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert r.returncode == 0 and b'Sirius ARC audit: clean exit' in r.stderr, (cell, flags, r)


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    for ordinary, source_text in [(False, SOURCE), (True, RECORD_SOURCE)]:
        env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1')
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source, generated = root/'column.sirius', root/'column.c'
            binary = executable_path(root/'column')
            source.write_text(source_text, encoding='utf-8')
            def emit(*opts):
                run_command([str(compiler), *opts, str(source), str(generated)], check=True, timeout=120)
                return generated.read_text(encoding='utf-8')
            for policy in policies:
                text = emit(*policy)
                # The self-projection is private; the separately retained projection
                # in main must not be rewritten into an aggregate-consuming call.
                assert exclusion_counts(text)['excluded_column_kernels'] == 0, policy
                compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
                r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert r.returncode == 0 and r.stdout.splitlines() == [b'6', b'13', b'1', b'6', b'13'], (policy,r)
                assert b'Sirius ARC audit: clean exit' in r.stderr, r
            text = emit()
            match = re.search(r'static inline (Rst1_\d+_\d+_\d+_\d+) (sf1_\d+_\d+_\d+_\d+)\(\1 p0, S_Array_i64 \*p1, uint64_t p2\) \{\nS_MIR_FUNCTION',text)
            assert match, 'missing emitted source step'
            soa, function = match.groups()
            probe = PROBE.replace('STEP',function).replace('SOA',soa)
            generated.write_text(text[:text.index('int main(')] + probe, encoding='utf-8')
            # The C probe owns its roots manually, so interval checkpoints inside
            # the source caller cannot reconcile those until a generated frame is entered.
            env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
            configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',),
                              audit + ('-DSIRIUS_FIELD_RETAIN_REFERENCE',),
                              audit + ('-DSIRIUS_ARRAY_UNFUSED_REFERENCE',),
                              audit + ('-DSIRIUS_EMPTY_I64_SENTINEL',)]
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                configurations.append(audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
            for flags in configurations:
                if ordinary:
                    flags += ('-DORDINARY_RECORD',)
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
                r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert r.returncode == 0 and r.stdout == b'', (flags,r)
                assert b'Sirius ARC audit: clean exit' in r.stderr, r
                traps = [('shape',b'array shape mismatch')]
                if not ordinary:
                    traps.append(('length',b'SoA column length mismatch'))
                for name, message in traps:
                    trap = run_command([str(binary), name], env=env, capture_output=True, timeout=30)
                    assert trap.returncode == 1 and message in trap.stderr and b'snapshot unchanged before trap' in trap.stderr, (flags,name,trap)
    driver = cache.rewrite_driver('soa-kernel-reuse-ir', DRIVERS / 'soa_kernel_reuse_ir.sirius', extra_modules=MODULES)
    raw = run_command([str(driver)], capture_output=True, timeout=30)
    assert raw.returncode == 0 and b'S_MIR_FUNCTION' in raw.stdout and b'S_COLUMN_REGION_KERNEL' not in raw.stdout, raw
    test_float_and_singleton(cc, cache, compiler, audit, policies)
    print('PASS aggregate array kernel reuse: actual compiled caller, column identity, sibling/projection aliases, shape and length traps, exact ARC')


if __name__ == '__main__':
    main()
