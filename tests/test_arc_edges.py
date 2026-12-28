#!/usr/bin/env python3
"""Independent physical heap edges, including generated inline scanners."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import ownership_policies, run_list
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines

SOURCE = '''rec Pair(first: string, second: string)
rec Empty(value: i64)
let Choice = Empty | Pair
rec Box(value: Optional[Choice])
def observe(values: Array[Box], map: Dict[string,Box]) -> i64
\treturn len(values) + len(map)
def main() -> i64
\tlet text = "hello"
\tlet pair = Pair(text, text)
\tlet choice: Choice = pair
\tlet box = Box(Choice?(choice))
\tvar values = [box, Box(Choice?())]
\tlet old = values
\tvalues = values.append(box)
\tvar map = Dict[string,Box]().insert(text, box)
\tlet old_map = map
\tmap = map.insert("other", Box(Choice?()))
\tprint(observe(old, old_map))
\tprint(observe(values, map))
\treturn 0
'''

# Use the actual emitted scanner/copy/drop definitions, but construct a heap
# with exactly known roots. Corruption leaves the shadow ledger internally
# consistent, so only scanning the actual inline fields can detect it.
PROBE = r'''
#undef main
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    bool bad = !strcmp(argv[1], "duplicate");
    bool missing = !strcmp(argv[1], "missing");
    bool bad_dict = !strcmp(argv[1], "dict");
    S_String *text = s_string_from_utf8("hello");
    RBOX box = {.f0 = {.has_value = true, .value = {.tag = 1, .data.p1 = {text, text}}}};
    if (!bad && !bad_dict) s_string_retain(text);
    bool missing_dict = !strcmp(argv[1], "missing-dict");
    if (bad_dict || missing_dict || !strcmp(argv[1], "dict-clean")) {
        uint64_t key = 7;
        S_Dict *d = s_dict_new(sizeof key, sizeof box, NULL, NULL, copy_item_BOX, drop_item_BOX, s_hash_i64_key, s_eq_i64_key);
        if (!missing_dict) s_dict_arc_audit_entries(d, NULL, scan_item_BOX);
        d = s_dict_insert_entries_take(d, &key, &box, false, true);
        s_arc_audit_check_edges();
        S_Dict *old = s_dict_retain(d);
        RBOX absent = box; absent.f0.has_value = false;
        for (uint64_t i = 8; i < 32; ++i)
            d = s_dict_insert_entries_take(d, &i, &absent, false, true);
        const void *roots[] = {d, old};
        s_arc_audit_check_roots(roots, 2);
        s_dict_release(d);
        s_dict_release(old);
        return 0;
    }
    S_Array *a = s_array_make_take(1, &box, sizeof box, copy_item_BOX, drop_item_BOX);
    if (!missing) s_array_arc_audit_elements(a, scan_item_BOX);
    s_arc_audit_check_edges();
    // Absent optional and inactive union storage must not count as edges.
    RBOX absent = box; absent.f0.has_value = false;
    RBOX inactive = box; inactive.f0.value.tag = 0;
    S_Array *old = s_array_retain(a);
    a = s_array_append_item_take(a, &absent);
    a = s_array_append_item_take(a, &inactive);
    const void *roots[] = {a, old};
    s_arc_audit_check_roots(roots, 2);
    s_array_release(old);
    s_array_release(a);
    return 0;
}
'''


def main():
    policies = ownership_policies('default', 'conservative', 'scope-drops', 'reuse-slots')
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'source.sirius', root / 'generated.c'
        binary = executable_path(root / 'program')
        source.write_text(SOURCE, encoding='utf-8')
        for flags in policies:
            run_list([compiler, *flags, source, generated], check=True)
            compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_EDGE_REPORT': '1'}):
                result = run_list([binary])
            assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'3\n5\n'), result
            assert re.search(rb'\b6 edge checkpoints\b', result.stderr), result
        # Requesting edge scans from runtime-only instrumentation must fail,
        # just as missing root/MIR instrumentation does.
        compile_c(cache.cc, generated, binary, runtime)
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '1'}):
            result = run_list([binary])
        assert result.returncode == 86 and b'no edge checkpoints' in result.stderr, result
        code = generated.read_text(encoding='utf-8')
        box = re.search(r's_array_arc_audit_elements\([^,]+, scan_item_(st1_\d+_\d+_\d+_\d+)\);', code).group(1)
        probe = root / 'probe.c'
        probe.write_text('#define main fixture_main\n' + code + PROBE.replace('BOX', box), encoding='utf-8')
        compile_c(cache.cc, probe, binary, runtime, extra_flags=ARC_FLAGS)
        for mode in ('clean', 'dict-clean'):
            result = run_list([binary, mode])
            assert result.returncode == 0 and not result.stderr, (mode, result)
        for mode, message in [('duplicate', b'heap child credits missing'), ('dict', b'heap child credits missing'), ('missing', b'missing array edge scanner'), ('missing-dict', b'missing dictionary edge scanner')]:
            result = run_list([binary, mode])
            assert result.returncode == 86 and message in result.stderr, (mode, result)
    print('PASS recursive ARC edges: selected modes, optional/union inactive fields, duplicate edges, missing scanner and CoW clone')


if __name__ == '__main__':
    main()
