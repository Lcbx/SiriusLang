#!/usr/bin/env python3
"""Inline SoA storage: ordinary array identities and nested ownership."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from test_support import ownership_policies, run_command

PROGRAM = '''enum Tag
	First
	Second
rec Row(flag: bool, mass: i64, tag: Tag)
rec Box(rows: SoA[Row])
rec Missing()
let Variant = Box | Missing
def make() -> SoA[Row]
	return SoA[Row]().append(Row(true, 7, Tag.First())).append(Row(false, 8, Tag.Second()))
def consume() -> Row
	return make()[!-1]
def main() -> i64
	let a = make()
	var xs = [a, a]
	let saved = xs
	xs[!0].mass[!0] = 100
	print(xs[!0].mass[!0])
	print(xs[!1].mass[!0])
	print(saved[!0].mass[!0])
	let d = Dict[i64, SoA[Row]]().insert(1, a)
	print(d[!1].mass[!-1])
	let opt = SoA[Row]?(a)
	let b = opt or SoA[Row]()
	print(Box(b) == Box(make()))
	print(Box(b) != Box(xs[!0]))
	let u = Variant.Box(Box(b))
	print(u == Variant.Box(Box(make())))
	print(consume().mass)
	var box = Box(b)
	box.rows = box.rows.append(Row(true, 30, Tag.Second()))
	print(box.rows.mass[!-1])
	print(len(b))
	return 0
'''
EXPECTED = b'100\n7\n7\n8\ntrue\ntrue\ntrue\n8\n30\n2\n'

# Equivalent physical record and SoA must use the same aggregate helpers.
# Include a managed nested array and NaN to exercise recursive scanning and
# nonreflexive equality even when the column buffers are shared.
COLUMN_RECORD = """rec Row(mass: i64, reading: f64, history: Array[string])
rec Columns(mass: Array[i64], reading: Array[f64], history: Array[Array[string]])
rec Box(rows: SoA[Row])
def main() -> i64
	let row = Row(7, 2.5, [str(8)])
	var rows = SoA[Row]().append(row)
	let saved = rows
	var cols = Columns([7], [2.5], [[str(8)]])
	let old = cols
	rows.history[!0][!0] = str(9)
	cols.history[!0][!0] = str(9)
	print(saved.history[!0][!0])
	print(old.history[!0][!0])
	print(rows.history[!0][!0])
	print(cols.history[!0][!0])
	print(Box(rows) == Box(saved))
	print(cols == old)
	let nan = 0.0 / 0.0
	rows.reading[!0] = nan
	cols.reading[!0] = nan
	print(Box(rows) == Box(rows))
	print(cols == cols)
	return 0
"""
COLUMN_EXPECTED = b'8\n8\n9\n9\nfalse\nfalse\nfalse\nfalse\n'


def check_shared_helpers(text):
    assert "soa_length_" not in text
    # The physical record has the same field types in canonical order.
    structs = dict((name, body) for body, name in re.findall(
        r'typedef struct \{\n([^{}]+?)\} (Rst1_\d+_\d+_\d+_\d+);', text))
    pairs = [(a, b) for a, body in structs.items() for b in structs
             if a < b and body == structs[b] and 'S_Array' in body]
    assert len(pairs) == 1, pairs
    soa, record = pairs[0]
    for prefix in ('retain_', 'release_', 'store_', 'equal_'):
        def helper(name):
            body = re.search(r'static inline [^\n]+ ' + prefix + name + r'\([^\n]*?\) \{.*?\n?\}', text, re.S)[0]
            return body.replace(name, 'RECORD')
        assert helper(soa) == helper(record), prefix
    def scanner(name):
        return re.search(r'static inline void scan_item_' + name[1:] + r'\([^\n]+\) \{.*?\n\}', text, re.S)[0].replace('scan_item_' + name[1:], 'scan_item_RECORD').replace(name, 'RECORD')
    assert scanner(soa) == scanner(record)


# This C probe works on compiler-generated helpers, not a second hand-written
# representation. It verifies the actual buffer identities and uses the
# ordinary array ABI to simulate the future zero-copy projection contract.
PROBE = r'''
#include <assert.h>
static void roots(SOA a, SOA b, S_Array_i64 *projected) {
    const void *live[] = {a.f0, a.f1, a.f2, b.f0, b.f1, b.f2, projected};
    s_arc_audit_check_roots(live, sizeof live / sizeof live[0]);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    bool flags[] = {true,false,true};
    int64_t masses[] = {10,20,30};
    uint64_t tags[] = {0,1,0};
    SOA a = {.f0=s_array_make(3,flags,sizeof flags[0],NULL,NULL),
             .f1=s_array_i64_make(3,masses),
             .f2=s_array_make(3,tags,sizeof tags[0],NULL,NULL)};
    SOA b = retain_SOA(a);
    roots(a,b,NULL);
    assert(a.f0 == b.f0 && a.f1 == b.f1 && a.f2 == b.f2);
    s_array_i64_write_cell(&b.f1, -1, 40);
    assert(a.f0 == b.f0 && a.f1 != b.f1 && a.f2 == b.f2);
    assert(a.f1->data[2] == 30 && b.f1->data[2] == 40);
    roots(a,b,NULL);
    S_Array_i64 *projected = s_array_i64_retain(b.f1);
    assert(projected == b.f1);
    roots(a,b,projected);
    s_array_i64_set(&projected, 0, 100);
    assert(projected != b.f1 && b.f1->data[0] == 10);
    roots(a,b,projected);
    s_array_i64_release(projected);
    b.f0 = s_array_append(b.f0, &flags[0]);
    b.f1 = s_array_i64_append_cell(b.f1, masses[0]);
    b.f2 = s_array_append(b.f2, &tags[0]);
    assert(a.f0 != b.f0 && a.f2 != b.f2);
    assert(s_array_length(a.f0) == 3 && s_array_length(b.f0) == 4);
    roots(a,b,NULL);
    s_array_set(&b.f0,3,&flags[1]);
    s_array_i64_set(&b.f1,3,masses[1]);
    s_array_set(&b.f2,3,&tags[1]);
    assert(b.f1->data[3] == 20 && !*(const bool *)s_array_at(b.f0,3) && *(const uint64_t *)s_array_at(b.f2,3) == 1);
    assert(!s_array_at(b.f0,4));
    release_SOA(a); release_SOA(b);
    roots((SOA){0},(SOA){0},NULL);
    return 0;
}
'''


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_compiler()
    flags = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'inline.sirius', root / 'inline.c'
        binary = executable_path(root / 'inline')
        source.write_text(PROGRAM)
        for policy in policies:
            run_command([str(compiler), *policy, str(source), str(generated)], check=True, timeout=120)
            text = generated.read_text()
            assert 'soa_make_R' not in text and 's_array_make_soa(' not in text
            assert 'SIRIUS_EXPERIMENTAL_SOA' not in text
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, EXPECTED, b'Sirius ARC audit: clean exit\n'), r
        # Replace main with a C probe of exactly the helper ABI emitted above.
        assert 'soa_length_' not in text
        match = re.search(r'typedef struct \{\nS_Array \*f0;\nS_Array_i64 \*f1;\nS_Array \*f2;\n\} (Rst1_\d+_\d+_\d+_\d+);', text)
        assert match, 'missing inline column record'
        soa = match[1]
        probe = PROBE.replace('SOA', soa)
        generated.write_text(text[:text.index('int main(')] + probe)
        compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
        probe_env = dict(env)
        probe_env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
        r = run_command([str(binary)], env=probe_env, capture_output=True, timeout=30)
        assert (r.returncode, r.stdout, normalize_newlines(r.stderr)) == (0, b'', b'Sirius ARC audit: clean exit\n'), r
        source.write_text(COLUMN_RECORD)
        for policy in policies:
            run_command([str(compiler), *policy, str(source), str(generated)], check=True, timeout=120)
            check_shared_helpers(generated.read_text())
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, COLUMN_EXPECTED, b'Sirius ARC audit: clean exit\n'), r
    print('PASS inline SoA nested ownership, ordinary column identity, projection ABI, exact ARC roots')


if __name__ == '__main__':
    main()
