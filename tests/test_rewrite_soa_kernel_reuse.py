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
from test_support import run_command
from test_rewrite_array_layout import POLICIES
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
#if defined(SIRIUS_ARRAY_FRESH_RESULT) || defined(SIRIUS_ARRAY_UNFUSED_REFERENCE) || defined(SIRIUS_COLUMN_RETAIN_REFERENCE)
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


def main():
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
            for policy in POLICIES:
                text = emit(*policy)
                # The self-projection is private; the separately retained projection
                # in main must not be rewritten into an aggregate-consuming call.
                assert exclusion_counts(text)['excluded_column_kernels'] == 1, policy
                compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
                r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert r.returncode == 0 and r.stdout.splitlines() == [b'6', b'13', b'1', b'6', b'13'], (policy,r)
                assert b'Sirius ARC audit: clean exit' in r.stderr, r
            text = emit()
            match = re.search(r'static inline (R\d+) (f\d+)\(\1 p0, S_Array_i64 \*p1, uint64_t p2\) \{\nS_MIR_FUNCTION',text)
            assert match, 'missing emitted source step'
            soa, function = match.groups()
            probe = PROBE.replace('STEP',function).replace('SOA',soa)
            generated.write_text(text[:text.index('int main(')] + probe, encoding='utf-8')
            # The C probe owns its roots manually, so interval checkpoints inside
            # the source caller cannot reconcile those until a generated frame is entered.
            env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
            configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',),
                              audit + ('-DSIRIUS_COLUMN_RETAIN_REFERENCE',),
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
    print('PASS aggregate array kernel reuse: actual compiled caller, column identity, sibling/projection aliases, shape and length traps, exact ARC')


if __name__ == '__main__':
    main()
