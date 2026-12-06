#!/usr/bin/env python3
"""Check independent column identity, exact ARC graph and copied payload bytes."""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_memory import MEMORY, checked_profile
from benchmark_rewrite_static_literals import PROFILE
from build_support import BuildCache, compile_c, require_cc
from project_paths import executable_path
from test_support import run_command

PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <string.h>
typedef struct { bool a; uint64_t b; bool c; } Row;
static const S_SoaField fields[] = {
    {offsetof(Row, a), sizeof(bool)}, {offsetof(Row, b), sizeof(uint64_t)},
    {offsetof(Row, c), sizeof(bool)}
};
static const S_SoaLayout layout = {sizeof(Row), 3, fields};
static S_SoaColumn col(S_Array *a, size_t j) {
    return s_array_soa_field(a, j,
                             j == 1 ? sizeof(uint64_t) : sizeof(bool));
}
static void roots(S_Array *a, S_Array *b, S_Array *c) {
    const void *live[] = {a, b, c};
    s_arc_audit_check_roots(live, 3);
}
static void expect(S_Array *a, int64_t i, bool flag, uint64_t word, bool other) {
    Row row;
    assert(s_array_read_soa(a, i, &row));
    assert(row.a == flag && row.b == word && row.c == other);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    Row rows[] = {{true, 10, false}, {false, 20, true}, {true, 30, true}};
    S_Array *a = s_array_make_soa(3, rows, &layout);
    if (argc > 1) {
        /* Correct index, wrong width for this column. */
        (void)s_array_soa_field(a, 1, sizeof(bool));
        return 2;
    }
    S_Array *b = s_array_retain(a);
    roots(a, b, NULL);
    uint64_t word = 40;
    s_array_set_soa_field(&b, -1, 1, sizeof word, &word);
    assert(a != b && s_array_is_unique(b));
    assert(col(a, 0).data == col(b, 0).data && col(a, 2).data == col(b, 2).data);
    assert(col(a, 1).data != col(b, 1).data);
    roots(a, b, NULL);
    const unsigned char *unique = col(b, 1).data;
    word = 50;
    s_array_set_soa_field(&b, -1, 1, sizeof word, &word);
    assert(col(b, 1).data == unique);
    bool flag = false;
    /* The group is already unique, but this column is not. */
    s_array_set_soa_field(&b, -1, 0, sizeof flag, &flag);
    assert(col(a, 0).data != col(b, 0).data && col(a, 2).data == col(b, 2).data);
    expect(a, 2, true, 30, true); expect(b, 2, false, 50, true);
    roots(a, b, NULL);
    S_Array *c = s_array_retain(b);
    Row extra = {true, 60, false};
    c = s_array_append_item_take(c, &extra);
    assert(s_array_length(c) == 4 && s_array_length(b) == 3);
    for (size_t j = 0; j < 3; ++j) assert(col(b, j).data != col(c, j).data);
    expect(c, 2, false, 50, true); expect(c, 3, true, 60, false);
    roots(a, b, c);
    /* Row replacement must detach the still-shared sibling column. */
    s_array_set_item_take(&b, 2, &extra);
    expect(a, 2, true, 30, true); expect(b, 2, true, 60, false);
    expect(c, 2, false, 50, true);
    assert(col(a, 2).data != col(b, 2).data);
    roots(a, b, c);
    s_array_release(a); s_array_release(b); s_array_release(c);
    roots(NULL, NULL, NULL);
    /* Empty snapshots require no column buffers until append. */
    a = s_array_make_soa(0, NULL, &layout);
    b = s_array_retain(a);
    assert(!col(a, 0).data && !col(a, 0).length);
    b = s_array_append_item_take(b, &extra);
    assert(!s_array_length(a) && s_array_length(b) == 1);
    roots(a, b, NULL);
    expect(b, 0, true, 60, false);
    s_array_release(a); s_array_release(b);
    roots(NULL, NULL, NULL);
    return 0;
}
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    flags = ('-DSIRIUS_EXPERIMENTAL_SOA', '-DSIRIUS_ARC_AUDIT', *PROFILE, *MEMORY)
    env = dict(os.environ)
    for name in ('SIRIUS_ARC_AUDIT_REPORT', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL',
                 'SIRIUS_ARC_AUDIT_ROOT_INTERVAL', 'SIRIUS_ARC_AUDIT_EDGE_INTERVAL'):
        env.pop(name, None)
    with tempfile.TemporaryDirectory() as td:
        source = Path(td) / 'probe.c'
        source.write_text(PROBE)
        binary = executable_path(Path(td) / 'probe')
        compile_c(cc, source, binary, cache.runtime(flags), extra_flags=flags)
        r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
        assert r.returncode == 0 and not r.stdout, r
        report = checked_profile(r.stderr)
        counts = report['ownership']
        # Three initial columns, six detaches (3 rows each), three first
        # materializations from an empty group; no full-row CoW accounting.
        assert counts['soa_new'] == counts['soa_free'] == 12, counts
        assert counts['soa_clone'] == 6 and counts['soa_copied'] == 18, counts
        # 2 word clones and 4 boolean clones; target C bool width is 1 on
        # supported hosts. Sum the actual copied bytes, not capacity bytes.
        assert counts['soa_copied_bytes'] == 3 * (2 * 8 + 4), counts
        assert counts['array_clone'] == 3 and counts['array_copied'] == 0, counts
        invalid = run_command([str(binary), 'bad-field'], env=env, capture_output=True, timeout=30)
        assert invalid.returncode != 0 and b'invalid SoA column' in invalid.stderr, invalid
    print('PASS independent column identity, exact ARC roots, append/row detach, empty snapshot and copy counters')


if __name__ == '__main__':
    main()
