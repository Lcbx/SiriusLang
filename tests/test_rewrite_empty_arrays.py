#!/usr/bin/env python3
"""Opt-in empty arrays: independent byte ledger, CoW and logical loans."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_empty_arrays import VARIANTS, SENTINEL, LAZY
from benchmark_rewrite_memory import MEMORY, parse_memory
from benchmark_rewrite_escape import run
from benchmark_rewrite_static_literals import STATIC
from build_support import ARC_FLAGS, C_FLAGS, BuildCache, compile_c, compiler_override, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, RUNTIME
from test_support import require_assertions

MODES = ('', '--conservative-ownership', '--scope-drops', '--reuse-slots', '--combined-drops', '--combined-reuse')
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
SOURCE = '''rec Box(rows: Array[i64], words: Array[string])

def empty() -> Array[i64]
	return Array[i64]()

def count(a: Array[i64], n: i64) -> i64
	if n == 0
		return len(a)
	return count(a, n - 1)

def main() -> i64
	let a = empty()
	let b = empty()
	var c = a.append(7).append(9)
	let saved = c
	c[!0] = 4
	print(count(a, 3))
	print(len(b))
	print(saved[!0])
	print(c[!0])
	let words = Array[string]()
	var grown = words.append("a").append("b")
	let old = grown
	grown[!0] = "z"
	print(len(words))
	print(old[!0])
	print(grown[!0])
	let rows = Array[Array[i64]]()
	var nested = rows.append(a).append(b)
	let before = nested
	nested[!0] = nested[!0].append(6)
	print(len(rows))
	print(len(before[!0]))
	print(len(nested[!1]))
	print(nested[!0][!0])
	let boxes = Array[Box]().append(Box(a, words))
	print(len(boxes[!0].rows))
	print(len(boxes[!0].words))
	return 0
'''
EXPECTED = b'0\n0\n7\n4\n0\na\nz\n0\n0\n0\n6\n0\n0\n'

# Unknown addresses must not be accepted just because they have the sentinel
# refcount. A real sentinel is registered with a stable loan identity.
PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <string.h>
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    S_Array_i64 *a = s_array_i64_make(0, NULL);
    S_Array_i64 *b = s_array_i64_make(0, NULL);
    assert(a == b && a->refcount == SIZE_MAX && a->length == 0 && a->capacity == 0);
    uint64_t identity = s_arc_audit_identity(a);
    assert(identity && s_arc_audit_identity(b) == identity);
    if (!strcmp(argv[1], "corrupt")) { a->refcount = 1; s_arc_audit_check_edges(); }
    if (!strcmp(argv[1], "extent")) { a->capacity = 1; s_arc_audit_check_edges(); }
    if (!strcmp(argv[1], "forged")) {
        S_Array_i64 forged = { .refcount = SIZE_MAX, .length = 0, .capacity = 0 };
        const void *roots[] = {&forged};
        s_arc_audit_check_roots(roots, 1);
    }
    if (!strcmp(argv[1], "bounds")) s_array_i64_set(&a, 0, 3);
    assert(!s_array_i64_get(a, 0).has_value);
    assert(s_array_i64_retain(a) == b);
    s_array_i64_release(a);
    S_Array_i64 *c = s_array_i64_append_take(a, 7);
    assert(c != b && s_arc_audit_identity(c) != identity && c->refcount == 1);
    assert(c->length == 1 && c->data[0] == 7 && b->length == 0);
    const void *roots[] = {b, b, c};
    s_arc_audit_check_roots(roots, 3);
    s_array_i64_release(c);
    s_array_i64_release(b);
    assert(s_arc_audit_identity(a) == identity);
    return 0;
}
'''


def main():
    require_assertions()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_seed()
    with tempfile.TemporaryDirectory(prefix='rewrite-empty-array-test-') as td:
        root = Path(td)
        binary = executable_path(root / 'probe')
        for variant in VARIANTS.values():
            for abi in ((), STATIC):
                for audit in ((), ARC_FLAGS):
                    run([cc, *C_FLAGS, *variant, *abi, *audit, *MEMORY, '-I', RUNTIME,
                         DRIVERS / 'memory_profile.c', *link_flags(cc), '-o', binary])
                    result = run([binary])
                    memory, rest = parse_memory(result.stderr)
                    assert not result.stdout and not memory['live'] and not rest, result
        print('PASS 16 byte-ledger configurations', flush=True)
        source, generated = root / 'fixture.sirius', root / 'fixture.c'
        source.write_text(SOURCE, encoding='utf-8')
        for abi in ((), STATIC):
            flags = (*abi, *ARC_FLAGS, *SENTINEL, *LAZY)
            runtime = cache.runtime(flags)
            for mode in MODES:
                run([compiler, *(['--static-literals'] if abi else []), '--loan-audit',
                     *([mode] if mode else []), source, generated])
                compile_c(cc, generated, binary, runtime, extra_flags=(*flags, '-I', str(ROOT / 'tools')))
                result = subprocess.run([binary], env=ENV, capture_output=True, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, EXPECTED, b'Sirius ARC audit: clean exit\n'), (mode, abi, result)
        print('PASS 12 native loan/ARC/CoW configurations', flush=True)
        source = root / 'probe.c'
        source.write_text(PROBE, encoding='utf-8')
        flags = (*ARC_FLAGS, *SENTINEL)
        compile_c(cc, source, binary, cache.runtime(flags), extra_flags=flags)
        assert run([binary, 'clean']).returncode == 0
        for mode, code, message in (('corrupt', 86, b'refcount changed'), ('extent', 86, b'extent changed'), ('forged', 86, b'untracked heap child edge'), ('bounds', 1, b'index out of bounds')):
            result = subprocess.run([binary, mode], capture_output=True, timeout=30)
            assert result.returncode == code and message in result.stderr, (mode, result)
        print('PASS sentinel identity, corruption, forged-root and bounds probes', flush=True)


if __name__ == '__main__':
    main()
