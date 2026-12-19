#!/usr/bin/env python3
"""Opt-in MemorySanitizer test of ordinary sparse storage (no ARC zeroing).

Run SIRIUS_TEST_MSAN=1 python tests/test_rewrite_sparse_init.py.
SIRIUS_MSAN_SELF_HOST=1 additionally runs two full native fixed points.
Requires Linux x86-64 and Clang with the MemorySanitizer runtime.
"""
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, C_FLAGS, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS, RUNTIME, RUNTIME_C, SOURCE
from test_support import ownership_modes, run_list
from test_rewrite_loan_audit import loan_fixtures
from test_rewrite_slot_occupancy import SCALAR, alias_body, rejects as rejects_static
from check_rewrite_slot_occupancy import check as check_slots

# Linux x86-64's low fixed executable range is supported by MSan. Avoid
# occasional randomized PIE addresses outside its application-memory ranges.
MSAN = ('-fsanitize=memory', '-fno-pie', '-g')
ENV = dict(os.environ, MSAN_OPTIONS='exit_code=86:halt_on_error=1')


def main():
    modes = ownership_modes()
    if os.environ.get('SIRIUS_TEST_MSAN') != '1':
        print('SKIP optional MemorySanitizer test (set SIRIUS_TEST_MSAN=1)')
        return
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise RuntimeError('MSan test currently supports Linux x86-64 only')
    cc = require_cc(os.environ.get('SIRIUS_MSAN_CC', 'clang'))
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-msan-') as td:
        root = Path(td)
        generated, runtime, binary = root / 'generated.c', root / 'runtime.o', executable_path(root / 'program')
        # Compile *all* application/runtime code with MSan. Never define
        # SIRIUS_ARC_AUDIT or enable automatic C variable initialization.
        subprocess.run([cc, *C_FLAGS, *MSAN, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(runtime)], check=True)

        def build(code):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, runtime, extra_flags=(*MSAN, '-no-pie'))

        def emit(source, mode):
            run_list([compiler, *([mode] if mode else []), source, generated], check=True)
            code = generated.read_text(encoding='utf-8')
            assert '#include "loan_probe.h"' not in code
            return code

        def native(*args, timeout=30):
            return subprocess.run([binary, *args], env=ENV, capture_output=True, timeout=timeout)

        def clean(result, expected):
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result

        def rejects(result):
            assert result.returncode == 86 and b'MemorySanitizer: use-of-uninitialized-value' in result.stderr, result

        # Require a positive control before interpreting a silent sanitizer.
        build('int main(void) { int x; int *p = &x; return *p != 0; }\n')
        rejects(native())
        fixtures = (*loan_fixtures(root),
                    (DRIVERS / 'loan_scopes.sirius', b'7\n99\n9\n'),
                    (DRIVERS / 'scope_drops.sirius', b'11\n22\n11\n22\n11\n22\n8\nleft\n8\n6\n9\n1\n1\n2\n'),
                    (DRIVERS / 'edge_drops.sirius', b'1\n1\n2\n2\n1\n1\n10\n10\n20\n9\n2\n7\n2\n1\n2\n42\n'),
                    (DRIVERS / 'collection_extract_take.sirius', b'PASS collection extract takes\n'),
                    (DRIVERS / 'collection_update_take.sirius', b'PASS collection update takes\n'),
                    (DRIVERS / 'field_take.sirius', b'PASS field replacement takes\n'))
        for fixture, expected in fixtures:
            for mode in modes:
                build(emit(fixture, mode))
                clean(native(), expected)
            print(f'PASS MSan ordinary native C: {fixture.name}, selected modes', flush=True)

        # First write to an uninitialized physical string slot must NOT use
        # the release-before-store helper. ARC root enumeration masks this
        # exact emitter mistake by zeroing all managed cells at frame entry.
        code = emit(DRIVERS / 'loan_scopes.sirius', '--combined-reuse')
        first = re.search(r'^(s\[\d+\]) = (s_string_from_bytes\([^\n]+\));$', code, re.M)
        assert first and 'S_String *s[1]; (void)s;' in code
        bad = code[:first.start()] + f'store_string(&{first[1]}, {first[2]});' + code[first.end():]
        build(bad)
        rejects(native())
        # Exactly the same generated C under exact ARC, without MSan.
        arc_runtime = cache.runtime(ARC_FLAGS)
        compile_c(cc, generated, binary, arc_runtime, extra_flags=ARC_FLAGS)
        audited = subprocess.run([binary], capture_output=True, timeout=30,
                                 env=dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1'))
        assert (audited.returncode, normalize_newlines(audited.stdout), normalize_newlines(audited.stderr)) == (
            0, b'7\n99\n9\n', b'Sirius ARC audit: clean exit\n'), audited
        print('PASS missing first-write initialization masked by exact ARC, rejected by MSan')

        # A consistently wrong physical allocation can produce a stale but
        # fully initialized scalar. MSan and ARC are not logical ID checks.
        scalar = root / 'stale.sirius'
        scalar.write_text(SCALAR, encoding='utf-8')
        plain = emit(scalar, '')
        bad = alias_body(plain, 'v[3]', 'v[1]')
        build(bad)
        clean(native(), b'99\n99\n')
        run_list([compiler, '--slot-audit', scalar, generated], check=True)
        reference = generated.read_text(encoding='utf-8')
        rejects_static(lambda: check_slots(reference, bad), 'stale or uninitialized read')
        print('PASS stale initialized scalar escapes MSan, rejected by logical occupancy')

        if os.environ.get('SIRIUS_MSAN_SELF_HOST') == '1':
            for mode in ('--compile-modules', '--compile-modules-combined-reuse'):
                run_list([compiler, mode, SOURCE, 'main', generated], check=True)
                original = generated.read_bytes()
                compile_c(cc, generated, binary, runtime, extra_flags=(*MSAN, '-no-pie'))
                output = root / 'fixed.c'
                output.unlink(missing_ok=True)
                clean(native(mode, SOURCE, 'main', output, timeout=900), b'')
                assert output.read_bytes() == original
                print(f'PASS MSan ordinary compiler fixed point: {mode}', flush=True)


if __name__ == '__main__':
    main()
