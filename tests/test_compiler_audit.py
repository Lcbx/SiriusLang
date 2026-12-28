#!/usr/bin/env python3
"""Whole compiler-process ARC audit, including expected diagnostic exits."""
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import ownership_modes, run_list
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines


# Fault injection uses the real runtime, not a mock of the exit marker. The
# clean case exercises table growth, relocation, retain/release and root scans.
PROBE = r'''
#include "sirius_rewrite_runtime.h"
#include <string.h>
typedef struct { const void *child; size_t refcount; } ProbeOwner;
static void scan_owner(const void *object, S_ArcAuditVisit visit, void *context) {
    const ProbeOwner *owner = object;
    visit(owner->child, context);
    visit(owner->child, context);  /* two independent owning occurrences */
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    if (!strcmp(argv[1], "empty")) return 0;
    if (!strcmp(argv[1], "panic")) s_panic("probe panic");
    S_Array_i64 *a = s_array_i64_make(0, NULL);
    if (!strcmp(argv[1], "leak")) return 1;
    if (!strcmp(argv[1], "credit")) s_arc_audit_retain(a, 99);
    if (!strcmp(argv[1], "root")) s_arc_audit_check_roots(NULL, 0);
    if (!strcmp(argv[1], "physical-high")) {
        a->refcount++;
        s_arc_audit_check_edges();
    }
    if (!strcmp(argv[1], "physical-low")) {
        a->refcount--;
        const void *roots[] = {a};
        s_arc_audit_check_roots(roots, 1);
    }
    S_Array_i64 *objects[1024];
    for (size_t i = 0; i < 1024; ++i) objects[i] = s_array_i64_make(0, NULL);
    for (size_t i = 0; i < 1024; ++i) {
        a = s_array_i64_append_take(a, (int64_t)i);
        s_array_i64_retain(objects[i]);
        s_array_i64_release(objects[i]);
    }
    /* Deterministic relocation and scanner preservation, independent of
       whether the platform allocator moves the growing array. */
    size_t child = 1;
    ProbeOwner old = {&child, 1}, moved = old;
    s_arc_audit_new(&child, 0);
    s_arc_audit_retain(&child, ++child);
    s_arc_audit_new(&old, offsetof(ProbeOwner, refcount));
    s_arc_audit_watch(&old, scan_owner);
    s_arc_audit_relocate((uintptr_t)&old, &moved);
    old.refcount = 0; /* The scanner must not read the previous address. */
    if (!strcmp(argv[1], "physical-moved")) moved.refcount++;
    const void *roots[1026];
    roots[1025] = &moved;
    roots[0] = a;
    for (size_t i = 0; i < 1024; ++i) roots[i + 1] = objects[i];
    s_arc_audit_check_roots(roots, 1026);
    s_arc_audit_release(&moved, --moved.refcount);
    s_arc_audit_release(&child, --child);
    s_arc_audit_release(&child, --child);
    for (size_t i = 0; i < 1024; ++i) s_array_i64_release(objects[(i * 17) % 1024]);
    s_array_i64_release(a);
    return 2;
}
'''


def audit_rejects(command, expected):
    try:
        run_list(command, check=False)
    except RuntimeError as error:
        assert 'Compiler ARC audit did not complete cleanly' in str(error), error
        assert expected in str(error), error
    else:
        raise AssertionError(f'Unclean compiler process accepted: {command}')


def main():
    modes = ownership_modes()
    cache = BuildCache(require_cc(), audit_compiler=True)
    # The explicitly audited compiler override can have alternate native flags.
    # Keep the no-override fault-injection check independently seeded.
    compiler = (compiler_override() if os.environ.get('SIRIUS_COMPILER_AUDIT') == '1' else None) or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-compiler-audit-') as td:
        root = Path(td)
        source = root / 'source.sirius'
        output = root / 'output.c'
        source.write_text('def main() -> i64\n\treturn 0\n', encoding='utf-8')
        for flag in modes:
            result = run_list([compiler, *([flag] if flag else []), source, output])
            assert result.returncode == 0 and result.stderr == b'', result
        for command in ([compiler, '--early-drops', source, output],
                        [compiler, '--compile-modules-early-drops', root, 'Main', output]):
            result = run_list(command)
            assert result.returncode == 2 and b'usage:' in result.stderr, result
        source.write_text('def main() -> i64\n\treturn missing_name\n', encoding='utf-8')
        result = run_list([compiler, source, output])
        assert result.returncode == 1 and b'ERROR' in result.stderr and not output.exists(), result
        try:
            run_list([compiler, source, output], check=True)
        except subprocess.CalledProcessError as error:
            assert error.returncode == 1 and b'ERROR' in error.stderr and b'ARC audit' not in error.stderr
        else:
            raise AssertionError('Expected compilation failure')
        result = run_list([compiler])
        assert result.returncode == 2 and b'usage:' in result.stderr, result
        result = run_list([compiler, '--check-modules', ROOT / 'src', 'main'])
        assert result.returncode == 0 and b'main' in result.stdout, result
        (root / 'Main.sirius').write_text('def main() -> i64\n\treturn 17\n', encoding='utf-8')
        for flags in ([], ['--warnings-as-errors']):
            result = run_list([compiler, *flags, '--interpret-modules', root, 'Main'])
            assert result.returncode == 17 and not result.stdout and not result.stderr, result
        if sys.platform == 'win32':
            (root / 'Main.sirius').write_text('def main() -> i64\n\treturn 256\n', encoding='utf-8')
            for flags in ([], ['--warnings-as-errors']):
                result = run_list([compiler, *flags, '--interpret-modules', root, 'Main'])
                assert result.returncode == 256 and not result.stdout and not result.stderr, result
        # Audit a current-source compiler on the full source graph, not just
        # the seed. Compare to the checked-in fixed point independently.
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '100000',
                                     'SIRIUS_ARC_AUDIT_EDGE_REPORT': '1',
                                     'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '2000000',
                                     'SIRIUS_ARC_AUDIT_MIR_REPORT': '1'}):
            result = run_list([compiler, '--compile-modules', ROOT / 'src', 'main', output], timeout=180)
        assert result.returncode == 0, result
        reports = re.fullmatch(rb'Sirius ARC audit: ([0-9]+) edge checkpoints\r?\n'
                               rb'Sirius ARC audit: ([0-9]+) MIR root checkpoints\r?\n', result.stderr)
        assert reports and all(int(value) > 1 for value in reports.groups()), result
        assert output.read_bytes() == normalize_newlines((ROOT / 'bootstrap/compiler.c').read_bytes())
        probe_c = root / 'probe.c'
        probe_c.write_text(PROBE, encoding='utf-8')
        probe = executable_path(root / 'probe')
        compile_c(cache.cc, probe_c, probe, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        with patch.dict(os.environ, {'SIRIUS_COMPILER': str(probe), 'SIRIUS_COMPILER_AUDIT': '1'}):
            assert compiler_override() == probe
            assert run_list([probe, 'empty']).returncode == 0
        assert run_list([probe, 'clean']).returncode == 2
        for mode, expected in (('leak', 'live objects'), ('credit', 'retain credit mismatch'),
                               ('root', 'heap root/child credit mismatch'), ('panic', 'probe panic'),
                               ('physical-high', 'physical refcount 2, shadow credits 1'),
                               ('physical-low', 'physical refcount 0, shadow credits 1'),
                               ('physical-moved', 'physical refcount mismatch')):
            audit_rejects([probe, mode], expected)
        # An unaudited external compiler must not silently pass as audited.
        plain = BuildCache(cache.cc).rewrite_seed()
        with patch.dict(os.environ, {'SIRIUS_COMPILER': str(plain), 'SIRIUS_COMPILER_AUDIT': '1'}):
            assert compiler_override() == plain
            audit_rejects([plain], 'usage:')
            source.write_text('def main() -> i64\n\treturn 0\n', encoding='utf-8')
            audit_rejects([plain, source, output], 'exit 0')
    print('PASS compiler ARC: selected CLI modes, diagnostic and usage exits, full self-compilation, fault detection, unaudited override rejection')


if __name__ == '__main__':
    main()
