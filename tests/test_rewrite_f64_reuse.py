#!/usr/bin/env python3
"""Verify ordinary generic f64 buffer identity, ownership and fallback."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from rewrite_paths import ENTRY, MODULES
from project_paths import executable_path
from test_support import run_command

SOURCE = '''def kernel(a: Array[f64], b: Array[f64]) -> Array[f64]
	return a * 2.0 + b

def main() -> i64
	return len(kernel([1.0, 2.0, 3.0], [4.0])) - 3
'''

# Test compiled default ABI directly: first argument owned, second borrowed.
# Generic storage is opaque; audit identity rather than a raw address also
# detects allocator address recycling. No test-only runtime layout is needed.
PROBE = r'''
#include <assert.h>
#include <stdlib.h>
static S_Array *three(void) {
    double *cells;
    S_Array *a = s_array_f64_make(0, &cells);
    for (double i = 1; i <= 3; ++i) a = s_array_append(a, &i);
    return a;
}
static S_Array *one(double value) {
    return s_array_make(1, &value, sizeof(value), NULL, NULL);
}
static void check(S_Array *a, double x, double y, double z) {
    const double *cells = s_array_f64_data(a);
    assert(s_array_length(a) == 3 && cells[0] == x && cells[1] == y && cells[2] == z);
}
static void identity(S_Array *out, uint64_t id) {
#ifdef SIRIUS_ARRAY_FRESH_RESULT
    assert(s_arc_audit_identity(out) != id);
#else
    assert(s_arc_audit_identity(out) == id);
#endif
}
static S_Array *trap_input;
static void check_trap_input(void) {
    check(trap_input, 1, 2, 3);
    fputs("input unchanged before shape trap\n", stderr);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    /* The generated main used this helper; replacing main must not create
       a GCC -Wunused-function diagnostic. */
    (void)signed_value;
    if (argc > 1) {
        trap_input = three();
        const double values[] = {4, 5};
        S_Array *mismatch = s_array_make(2, values, sizeof(double), NULL, NULL);
        assert(atexit(check_trap_input) == 0);
        (void)KERNEL(trap_input, mismatch);
        return 2;
    }
    S_Array *a = three(), *b = one(4);
    uint64_t id = s_arc_audit_identity(a);
    const double *old_cells = s_array_f64_data(a);
    assert(id && s_array_is_unique(a));
    S_Array *out = KERNEL(a, b);
    check(out, 6, 8, 10); identity(out, id);
#ifndef SIRIUS_ARRAY_FRESH_RESULT
    assert(s_array_f64_data(out) == old_cells);
#else
    (void)old_cells;
#endif
    const void *roots[] = {out, b};
    s_arc_audit_check_roots(roots, 2);
    s_array_release(out);

    /* A live snapshot forces allocation. */
    a = three(); id = s_arc_audit_identity(a);
    out = KERNEL(s_array_retain(a), b);
    check(out, 6, 8, 10); check(a, 1, 2, 3);
    assert(s_arc_audit_identity(out) != id);
    const void *shared[] = {out, a, b};
    s_arc_audit_check_roots(shared, 3);
    s_array_release(a); s_array_release(out); s_array_release(b);

    /* An expanding singleton and a borrowed full-length leaf cannot be reused. */
    a = one(4); b = three(); id = s_arc_audit_identity(a);
    out = KERNEL(a, b);
    check(out, 9, 10, 11); check(b, 1, 2, 3);
    assert(s_arc_audit_identity(out) != id && out != b);
    roots[0] = out; roots[1] = b; s_arc_audit_check_roots(roots, 2);
    s_array_release(out); s_array_release(b);

    /* A borrowed alias with no additional credit must also force allocation. */
    a = three(); id = s_arc_audit_identity(a);
    out = KERNEL(a, a);
    check(out, 3, 6, 9); assert(s_arc_audit_identity(out) != id);
    roots[0] = out; s_arc_audit_check_roots(roots, 1); s_array_release(out);

    /* Empty plus singleton: reuse even with deferred empty data allocation. */
    double *cells;
    a = s_array_f64_make(0, &cells); b = one(4); id = s_arc_audit_identity(a);
    out = KERNEL(a, b);
    assert(s_array_length(out) == 0); identity(out, id);
    roots[0] = out; roots[1] = b; s_arc_audit_check_roots(roots, 2);
    s_array_release(out); s_array_release(b);
    s_arc_audit_check_roots(NULL, 0);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root/'reuse.sirius', root/'reuse.c'
        for expression in ('a * 2.0 + b', 'fma(a, 2.0, b) + 0.0'):
            source.write_text(SOURCE.replace('a * 2.0 + b', expression), encoding='utf-8')
            run_command([str(compiler), str(source), str(generated)], check=True, timeout=120)
            text = generated.read_text(encoding='utf-8')
            kernel = re.search(r'static inline S_Array \*(sf1_\d+_\d+_\d+_\d+)\(S_Array \*p0, S_Array \*p1\) \{\n#if !defined\(SIRIUS_ARRAY_UNFUSED_REFERENCE\)', text)
            assert kernel, 'missing emitted fused kernel'
            assert 's_array_is_unique(p0) && p0 != p1' in text
            assert 's_array_is_unique(p1)' not in text
            generated.write_text(text[:text.index('int main(')] + PROBE.replace('KERNEL', kernel[1]), encoding='utf-8')
            binary = executable_path(root/'probe')
            env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1')
            env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
            configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',),
                              audit + ('-DSIRIUS_LAZY_EMPTY_ARRAY_DATA',), audit + ('-O2', '-ffp-contract=off')]
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                configurations.append(audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
            for flags in configurations:
                compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
                result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
                assert result.returncode == 0 and not result.stdout and b'Sirius ARC audit: clean exit' in result.stderr, (flags, result)
                trap = run_command([str(binary), 'trap'], env=env, capture_output=True, timeout=30)
                assert trap.returncode == 1 and b'array shape mismatch' in trap.stderr and b'input unchanged before shape trap' in trap.stderr, (flags, trap)
    print('PASS f64 reuse: binary and explicit FMA DAG generic buffer identity, snapshots, singleton/empty, alias and shape guards, exact ARC')


if __name__ == '__main__':
    main()
