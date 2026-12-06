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
from test_support import run_command
from test_rewrite_array_layout import POLICIES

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
    ROW rows[] = {{.f0=true,.f1=10,.f2=0}, {.f0=false,.f1=20,.f2=1}, {.f0=true,.f1=30,.f2=0}};
    SOA a = soa_make_SOA(3, rows), b = retain_SOA(a);
    roots(a,b,NULL);
    assert(a.f0 == b.f0 && a.f1 == b.f1 && a.f2 == b.f2);
    array_set_column_ROWID_explicit_field_1(&b, -1, 40);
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
    b = soa_append_SOA(b, rows[0]);
    assert(a.f0 != b.f0 && a.f2 != b.f2);
    assert(soa_length_SOA(a) == 3 && soa_length_SOA(b) == 4);
    roots(a,b,NULL);
    soa_set_SOA(&b,-1,rows[1]);
    ROW out = {0};
    assert(soa_read_SOA(b,-1,&out) && out.f1 == 20 && !out.f0 && out.f2 == 1);
    assert(!soa_read_SOA(b,4,&out));
    release_SOA(a); release_SOA(b);
    roots((SOA){0},(SOA){0},NULL);
    return 0;
}
'''


def main():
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
        for policy in POLICIES:
            run_command([str(compiler), *policy, str(source), str(generated)], check=True, timeout=120)
            text = generated.read_text()
            assert 'soa_make_R' in text and 's_array_make_soa(' not in text
            assert 'SIRIUS_EXPERIMENTAL_SOA' not in text
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, EXPECTED, b'Sirius ARC audit: clean exit\n'), r
        # Replace main with a C probe of exactly the helper ABI emitted above.
        match = re.search(r'static inline (R\d+) soa_make_\1\(size_t n, const (R(\d+)) \*rows\)', text)
        assert match, 'missing inline SoA constructor'
        soa, row, rowid = match.groups()
        probe = PROBE.replace('SOA', soa).replace('ROWID', rowid).replace('ROW', row)
        generated.write_text(text[:text.index('int main(')] + probe)
        compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
        probe_env = dict(env)
        probe_env.pop('SIRIUS_ARC_AUDIT_MIR_INTERVAL', None)
        r = run_command([str(binary)], env=probe_env, capture_output=True, timeout=30)
        assert (r.returncode, r.stdout, normalize_newlines(r.stderr)) == (0, b'', b'Sirius ARC audit: clean exit\n'), r
    print('PASS inline SoA nested ownership, ordinary column identity, projection ABI, exact ARC roots')


if __name__ == '__main__':
    main()
