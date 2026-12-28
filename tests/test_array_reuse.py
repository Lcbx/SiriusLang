#!/usr/bin/env python3
"""Check actual fused result backing identities, not just numerical parity."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path
from rewrite_paths import ENTRY, MODULES
from test_support import run_command

SOURCE = '''def kernel(a: Array[i64], b: Array[i64]) -> Array[i64]
	return a * 2 + b

def main() -> i64
	return len(kernel([1, 2, 3], [4])) - 3
'''

# This deliberately invokes the *compiled* default-ABI function. Its first
# array parameter is owned, its second borrowed. Check result identity and
# exact ARC counts after each call. The same probe runs with forced allocation.
PROBE = r'''
#include <assert.h>
#include <stdlib.h>
static void check(S_Array_i64 *out, int64_t x, int64_t y, int64_t z) {
    assert(out->length == 3 && out->data[0] == x && out->data[1] == y && out->data[2] == z);
}
static S_Array_i64 *three(void) {
    S_Array_i64 *a = s_array_i64_make(0, NULL);
    for (int64_t i = 1; i <= 3; ++i) a = s_array_i64_append_take(a, i);
    return a;
}
static S_Array_i64 *trap_input;
static void check_trap_input(void) {
    check(trap_input, 1, 2, 3);
    fputs("input unchanged before shape trap\n", stderr);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    if (argc > 1) {
        trap_input = three();
        const int64_t other[] = {4, 5};
        S_Array_i64 *mismatch = s_array_i64_make(2, other);
        assert(atexit(check_trap_input) == 0);
        (void)KERNEL(trap_input, mismatch);
        return 2;
    }
    const int64_t four = 4;
    S_Array_i64 *b = s_array_i64_make(1, &four);
    S_Array_i64 *a = three();
    const size_t capacity = a->capacity;
    uint64_t id = s_arc_audit_identity(a);
    assert(id != 0 && a->refcount == 1);
    S_Array_i64 *out = KERNEL(a, b);
    check(out, 6, 8, 10);
#ifdef SIRIUS_ARRAY_FRESH_RESULT
    assert(s_arc_audit_identity(out) != id && out->capacity == 3);
    (void)capacity;
#else
    assert(s_arc_audit_identity(out) == id && out->capacity == capacity);
#endif
    const void *roots[] = {out, b};
    s_arc_audit_check_roots(roots, 2);
    s_array_i64_release(out);

    /* Shared input: retaining the snapshot prevents reuse. */
    a = three();
    id = s_arc_audit_identity(a);
    out = KERNEL(s_array_i64_retain(a), b);
    check(out, 6, 8, 10);
    check(a, 1, 2, 3);
    assert(s_arc_audit_identity(out) != id);
    const void *shared[] = {out, a, b};
    s_arc_audit_check_roots(shared, 3);
    s_array_i64_release(a); s_array_i64_release(out);
    s_array_i64_release(b);

    /* Singleton owned input expanding to length 3 is not reusable. The
       full-length second input is borrowed and may not be modified either. */
    a = s_array_i64_make(1, &four);
    b = three();
    id = s_arc_audit_identity(a);
    out = KERNEL(a, b);
    check(out, 9, 10, 11); check(b, 1, 2, 3);
    assert(s_arc_audit_identity(out) != id && out != b);
    roots[0] = out; roots[1] = b;
    s_arc_audit_check_roots(roots, 2);
    s_array_i64_release(out); s_array_i64_release(b);

    /* A defensive ABI check: one credit with a second borrowed alias of
       the same allocation. Do not retain or observe the alias after call. */
    a = three(); id = s_arc_audit_identity(a);
    out = KERNEL(a, a);
    check(out, 3, 6, 9);
    assert(s_arc_audit_identity(out) != id);
    roots[0] = out; s_arc_audit_check_roots(roots, 1);
    s_array_i64_release(out);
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
        source.write_text(SOURCE, encoding='utf-8')
        run_command([str(compiler), str(source), str(generated)], check=True, capture_output=True, timeout=120)
        text = generated.read_text(encoding='utf-8')
        kernel = re.search(r'static inline S_Array_i64 \*(sf1_\d+_\d+_\d+_\d+)\(S_Array_i64 \*p0, S_Array_i64 \*p1\) \{\n#if !defined\(SIRIUS_ARRAY_UNFUSED_REFERENCE\)', text)
        assert kernel, 'missing emitted fused kernel'
        assert 'p0->refcount == 1 && p0 != p1' in text
        assert 'p1->refcount == 1' not in text, 'borrowed parameter made reusable'
        generated.write_text(text[:text.index('int main(')] + PROBE.replace('KERNEL', kernel[1]), encoding='utf-8')
        binary = executable_path(root/'probe')
        env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1')
        env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
        configurations = [audit, audit + ('-DSIRIUS_ARRAY_FRESH_RESULT',), audit + ('-DSIRIUS_EMPTY_I64_SENTINEL',)]
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            configurations.append(audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        for flags in configurations:
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert result.returncode == 0 and result.stdout == b'', (flags, result)
            assert b'Sirius ARC audit: clean exit' in result.stderr, result
            trap = run_command([str(binary), 'trap'], env=env, capture_output=True, timeout=30)
            assert trap.returncode == 1 and b'array shape mismatch' in trap.stderr and b'input unchanged before shape trap' in trap.stderr, (flags, trap)
    print('PASS array reuse: identity, capacity, shared and borrowed fallback, singleton expansion and alias guard')


if __name__ == '__main__':
    main()
