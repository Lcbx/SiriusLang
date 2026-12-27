#!/usr/bin/env python3
"""Check generic payload attribution, including clone lineage and lazy data."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_array_sites import SITE_FLAGS, instrument, parse_sites
from benchmark_empty_arrays import LAZY
from benchmark_escape import run
from benchmark_memory import MEMORY
from benchmark_static_literals import PROFILE, STATIC
from build_support import ARC_FLAGS, BuildCache, C_FLAGS, compiler_override, link_flags, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import RUNTIME, RUNTIME_C
from test_support import ownership_policies, require_assertions

PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    s_array_profile_init(3);
    int64_t value = 7;
    S_Array *a = s_array_profile_make(1, 0, NULL, sizeof(value), NULL, NULL);
    a = s_array_append_item_take(a, &value);
    a = s_array_append(a, &value);
    S_Array *saved = s_array_retain(a);
    a = s_array_append_item_take(a, &value);
    assert(s_array_length(a) == 3 && s_array_length(saved) == 2);
    S_Array *b = s_array_profile_make_take(2, 1, &value, sizeof(value), NULL, NULL);
    S_Array *unknown = s_array_new(sizeof(value), NULL, NULL);
    unknown = s_array_append(unknown, &value);
#ifdef SIRIUS_ARC_AUDIT
    const void *roots[] = {a, saved, b, unknown};
    s_arc_audit_check_roots(roots, 4);
#endif
    s_array_release(unknown);
    s_array_release(b);
    s_array_release(a);
    s_array_release(saved);
    return 0;
}
'''
# Generic record-array construction exercises MIR-site annotation matching.
SOURCE = '''rec Box(value: i64)
rec Word(value: string)
let U = Box | Word

def main() -> i64
	var a = Array[Box]()
	a = a.append(Box(7))
	let saved = a
	a = a.append(Box(8))
	print(saved[!0].value)
	print(len(a))
	let words = [Word("hello")]
	let wrapped: Array[U] = words
	print(wrapped[!0] == U.Word(Word("hello")))
	return 0
'''


def main():
    policies = ownership_policies('default', 'reuse-slots')
    require_assertions()
    cc = require_cc()
    with tempfile.TemporaryDirectory(prefix='rewrite-array-sites-test-') as td:
        root = Path(td)
        c, source, generated = root / 'probe.c', root / 'probe.sirius', root / 'generated.c'
        binary = executable_path(root / 'probe')
        c.write_text(PROBE, encoding='utf-8')
        sites = [dict(id=i) for i in range(3)]
        for abi in ((), STATIC):
            for lazy in ((), LAZY):
                for audit in ((), ARC_FLAGS):
                    flags = [cc, *C_FLAGS, *abi, *lazy, *audit, *MEMORY, *PROFILE, *SITE_FLAGS, '-I', RUNTIME]
                    run([*flags, c, RUNTIME_C, *link_flags(cc), '-o', binary])
                    result = subprocess.run([binary], env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1'), capture_output=True, timeout=30)
                    assert result.returncode == 0 and not result.stdout, result
                    stderr = normalize_newlines(result.stderr)
                    if audit:
                        assert stderr.endswith(b'Sirius ARC audit: clean exit\n'), stderr
                        stderr = stderr.removesuffix(b'Sirius ARC audit: clean exit\n')
                    row = parse_sites(stderr, sites)
                    zero, first, second = row['sites']
                    # 4-element original plus 4-element clone, one element at site 2,
                    # and a runtime-only 4-element array = 104 live bytes at peak.
                    assert row['memory']['kinds']['array_data']['peak'] == 104, row
                    assert (first['births'], first['clones'], first['empty_births'], first['first_grows']) == (2, 1, 1, 1), first
                    assert (first['copied_elements'], first['copied_bytes']) == (2, 16), first
                    assert (first['allocated'], first['resize_in'], first['resize_out']) == ((16 if lazy else 24), 64, (16 if lazy else 24)), first
                    assert (first['at_peak'], first['used_at_peak'], first['max_length'], first['max_capacity']) == (64, 40, 3, 4), first
                    assert (second['at_peak'], second['births'], second['used_at_peak']) == (8, 1, 8), second
                    # Peak occurs on reserve, before the next append publishes length.
                    assert (zero['at_peak'], zero['used_at_peak'], zero['size_min']) == (32, 0, 8), zero
                    try:
                        parse_sites(stderr + stderr, sites)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('duplicate profile accepted')
        compiler = compiler_override() or BuildCache(cc).rewrite_seed()
        source.write_text(SOURCE, encoding='utf-8')
        for mode in policies:
            run([compiler, '--escape-report', *mode, source, generated])
            code, sites = instrument(generated.read_text(encoding='utf-8'))
            generated.write_text(code, encoding='utf-8')
            extra = ['-Wno-unused-function'] if 'clang' in Path(cc).name else []
            for audit in ((), ARC_FLAGS):
                run([cc, *C_FLAGS, *extra, *LAZY, *audit, *MEMORY, *PROFILE, *SITE_FLAGS, '-I', RUNTIME,
                     generated, RUNTIME_C, *link_flags(cc), '-o', binary])
                result = subprocess.run([binary], env=dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1', SIRIUS_ARC_AUDIT_MIR_INTERVAL='1'), capture_output=True, timeout=30)
                assert result.returncode == 0, result
                stderr = normalize_newlines(result.stderr)
                if audit:
                    assert stderr.endswith(b'Sirius ARC audit: clean exit\n'), stderr
                    stderr = stderr.removesuffix(b'Sirius ARC audit: clean exit\n')
                assert result.stdout.splitlines() == [b'7', b'2', b'true'], result
                row = parse_sites(stderr, sites)
                assert any(s['function'].startswith('rewrap_') and s['births'] == 1 for s in row['sites']), row
                assert any(s['clones'] == 1 and s['max_length'] == 2 and s['function'] == 'main' for s in row['sites']), row
    print('PASS array site attribution: independent expected peaks, CoW lineage, both ABIs and lazy policy')


if __name__ == '__main__':
    main()
