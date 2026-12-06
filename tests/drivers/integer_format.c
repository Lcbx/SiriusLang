/* Independent libc oracle for decimal conversion; no compiler constant folding. */
#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static void check(int64_t value) {
    char expected[64];
    int n = snprintf(expected, sizeof(expected), "%" PRId64, value);
    assert(n > 0 && (size_t)n < sizeof(expected));
    S_String *actual = s_string_from_i64(value);
    assert(actual->length == (size_t)n);
    assert(memcmp(actual->data, expected, (size_t)n + 1) == 0);
    assert(actual->refcount == 1);
#ifdef SIRIUS_ARC_AUDIT
    const void *roots[] = {actual};
    s_arc_audit_check_roots(roots, 1);
#endif
    s_string_release(actual);
}

int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    check(INT64_MIN);
    check(INT64_MIN + 1);
    check(INT64_MAX);
    check(INT64_MAX - 1);
    for (int64_t n = -10000; n <= 10000; ++n) check(n);
    /* Every decimal-width transition in both signs. */
    for (int64_t power = 10;; power *= 10) {
        for (int64_t delta = -2; delta <= 2; ++delta) {
            check(power + delta);
            check(-(power + delta));
        }
        if (power > INT64_MAX / 10) break;
    }
    /* Deterministic unsigned generator; no out-of-range signed casts. */
    uint64_t state = UINT64_C(0x9e3779b97f4a7c15);
    for (size_t i = 0; i < 100000; ++i) {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        int64_t magnitude = (int64_t)(state >> 1);
        check((state & 1) ? -magnitude : magnitude);
    }
    return 0;
}
