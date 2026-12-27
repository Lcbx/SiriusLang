#!/usr/bin/env python3
"""Experimental immutable literal pool: bytes, escape, ARC and loan provenance."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import (ARC_FLAGS, C_FLAGS, BuildCache, compile_c, compiler_override,
                           link_flags, require_cc, run_command)
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, RUNTIME
from test_support import ownership_modes
from test_rewrite_loan_audit import loan_fixtures
from test_rewrite_string_emission import byte_fixture, quoted

STATIC = ('-DSIRIUS_STATIC_STRINGS',)
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CLEAN = b'Sirius ARC audit: clean exit\n'
LITERAL = re.compile(r'^static S_String (sl1_\d+_\d+_\d+_\d+) = \{S_STRING_STATIC_RC, (\d+), (".*")\};$', re.M)

# Register actual static addresses, not just a header sentinel. Fault controls
# must never require dereferencing freed storage or invoking undefined behavior.
PROBE = r'''#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <string.h>
static S_String pool[] = {{S_STRING_STATIC_RC, 3, "a\000b"},
                          {S_STRING_STATIC_RC, 0, ""}};
static S_String forged = {S_STRING_STATIC_RC, 3, "a\000b"};
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    s_string_register_literals(pool, 2);
    const char *mode = argv[1];
    if (!strcmp(mode, "unregistered")) s_string_retain(&forged);
    if (!strcmp(mode, "duplicate")) s_string_register_literals(pool, 2);
    if (!strcmp(mode, "corrupt")) { pool[0].refcount = 1; s_arc_audit_check_edges(); }
    if (!strcmp(mode, "forged-root")) {
        const void *roots[] = {&forged};
        s_arc_audit_check_roots(roots, 1);
    }
    if (!strcmp(mode, "heap-sentinel")) {
        S_String *heap = s_string_from_utf8("x");
        heap->refcount = S_STRING_STATIC_RC;
        s_string_release(heap);
    }
    assert(s_arc_audit_identity(&pool[0]) != 0);
    assert(s_arc_audit_identity(&pool[0]) != s_arc_audit_identity(&pool[1]));
    assert(s_arc_audit_identity(&forged) == 0);
    S_String *alias = s_string_retain(&pool[0]);
    S_String *heap = s_string_from_bytes("a\000b", 3);
    assert(s_string_compare(heap, alias) == 0);
    assert(heap != alias && heap->data[3] == '\0');
    const void *roots[] = {alias, &pool[0], &pool[1], heap};
    s_arc_audit_check_roots(roots, 4);
    s_string_release(heap);
    s_string_release(alias);
    s_string_release(&pool[0]);
    assert(pool[0].refcount == S_STRING_STATIC_RC);
    return 0;
}
'''

SOURCE = r'''rec Box(text: string)

def same() -> string
	return "a\0b"

def read(box: Box, n: i64) -> i64
	if n == 0
		return len(box.text)
	return read(box, n - 1)

def forward(value: string) -> string
	return value

def main(cli_args) -> i64
	let a = same()
	let b = forward("a\0b")
	let c = "a\0c"
	print(a == b)
	print(a == c)
	print(a == ("a\0" + "b"))
	var values = [a, "", "é", c]
	let saved = values
	values[!0] = "changed"
	print(saved[!0])
	print(values[!0])
	let d = Dict[string, Box]().insert("a\0b", Box(b)).insert(c, Box("é"))
	print(d[!a].text)
	print(d[!c].text)
	print(read(Box("a\0b"), 4))
	print("".join(saved))
	print(a.slice(1, 3))
	print(a.byte_at(1) or -1)
	print(a.find("\0b") or -1)
	print(a.starts_with("a\0"))
	print(a.ends_with("\0b"))
	print(f"${a}${c}")
	let path = cli_args[!1]
	print(write_text(path, b))
	print(read_text(path) or "missing")
	return 0
'''
EXPECTED = (b'true\nfalse\ntrue\na\0b\nchanged\na\0b\n' + 'é\n'.encode() + b'3\na\0b' + 'é'.encode() +
            b'a\0c\n\0b\n0\n1\ntrue\ntrue\na\0ba\0c\ntrue\na\0b\n')


def main():
    modes = ownership_modes()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    flags = (*STATIC, *ARC_FLAGS, '-I', str(ROOT / 'tools'))
    runtime = cache.runtime((*STATIC, *ARC_FLAGS))
    with tempfile.TemporaryDirectory(prefix='sirius-static-literals-') as td:
        root = Path(td)
        fixture, generated = root / 'fixture.sirius', root / 'generated.c'
        binary = executable_path(root / 'program')
        text = root / 'entrée.txt'
        fixture.write_text(SOURCE, encoding='utf-8')

        def emit(source, mode='', audit=True):
            args = [compiler, '--static-literals', *(['--loan-audit'] if audit else []),
                    *([mode] if mode else []), source, generated]
            run_command(args, capture_output=True, check=True, timeout=90)
            return generated.read_text(encoding='utf-8')

        def native(source, mode, expected, args=()):
            code = emit(source, mode)
            compile_c(cache.cc, generated, binary, runtime, extra_flags=flags)
            result = subprocess.run([binary, *args], env=ENV, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, expected, CLEAN), (mode, source, result)
            return code

        for mode in modes:
            code = native(fixture, mode, EXPECTED, (text,))
            assert text.read_bytes() == b'a\0b'
            assert code.count('{S_STRING_STATIC_RC, 3, "\\141\\000\\142"};') == 1
            assert code.count('{S_STRING_STATIC_RC, 3, "\\141\\000\\143"};') == 1
            assert code.count('{S_STRING_STATIC_RC, 0, ""};') == 1
            assert 's_string_from_bytes(' not in code
            entries = [(length, value) for _, length, value in LITERAL.findall(code)]
            assert len(entries) == len(set(entries))
        print('PASS deduplicated binary/UTF-8 literals, equality, dictionary keys, snapshots, returns, I/O and recursive loans in selected modes', flush=True)

        for source, expected in (*loan_fixtures(root), (DRIVERS / 'loan_scopes.sirius', b'7\n99\n9\n')):
            for mode in modes:
                native(source, mode, expected)
        print('PASS seven existing loan fixtures in selected modes', flush=True)

        # Every byte in valid UTF-8, with octal encoding independent of
        # the target compiler's source encoding.
        value = byte_fixture()
        fixture.write_text('def main() -> i64\n\tprint(' + quoted(value) + ')\n\treturn 0\n', encoding='utf-8')
        code = native(fixture, '--combined-reuse', normalize_newlines(value.encode() + b'\n'))
        data = value.encode('utf-8')
        encoded = ''.join(f'\\{b:03o}' for b in data)
        assert f'{{S_STRING_STATIC_RC, {len(data)}, "{encoded}"}};' in code
        # No pool for a program that never creates a string.
        fixture.write_text('def main() -> i64\n\treturn 0\n', encoding='utf-8')
        assert not LITERAL.search(emit(fixture, audit=False))
        run_command([compiler, fixture, root / 'ordinary.c'], capture_output=True, check=True)
        assert generated.read_bytes() == (root / 'ordinary.c').read_bytes()

        fixture.write_text(SOURCE, encoding='utf-8')
        # Static literals must also compose with the independent ordinary-C
        # operand/occupancy checks, without instrumenting physical storage.
        from check_rewrite_slot_occupancy import check as check_slots
        from check_rewrite_loan_operands import check as check_loans
        for dense, reused in (('', '--reuse-slots'), ('--combined-drops', '--combined-reuse')):
            run_command([compiler, '--static-literals', '--slot-audit',
                         *([dense] if dense else []), fixture, generated], capture_output=True, check=True)
            reference = generated.read_text(encoding='utf-8')
            ordinary = emit(fixture, reused, audit=False)
            assert check_slots(reference, ordinary)['mapped_slots'] > 0
            assert check_loans(ordinary, emit(fixture, reused))['borrowed_reads'] > 0
        print('PASS static literals compose with independent physical occupancy and emitted loan checks', flush=True)
        code = emit(fixture, audit=False)
        # Deterministic output and matching runtime ABI required at link time.
        assert emit(fixture, audit=False) == code
        ordinary_runtime = cache.runtime()
        result = subprocess.run([cache.cc, *C_FLAGS, '-Wno-unused-function', *STATIC,
                                 '-I', str(RUNTIME), str(generated), str(ordinary_runtime),
                                 *link_flags(cache.cc), '-o', str(binary)], capture_output=True)
        assert result.returncode != 0 and b's_string_register_literals' in result.stderr, result
        result = run_command([compiler, '--static-literals', '--escape-report', fixture, generated], capture_output=True)
        assert result.returncode == 1 and b'escape report describes heap literal allocation sites' in result.stderr and not generated.exists(), result
        print('PASS exact byte emission, empty module pool, deterministic names, ABI mismatch and report rejection', flush=True)

        # Both module order and preceding unrelated literals change. Equal
        # bytes across modules still share one descriptor and one registration.
        (root / 'Lib.sirius').write_text(r'''export def value() -> string
	return "shared\0literal"
export def empty() -> string
	return ""
''', encoding='utf-8')
        (root / 'Noise.sirius').write_text(r'''export def noise() -> string
	return "noise"
export def shared() -> string
	return "shared\0literal"
''', encoding='utf-8')
        main_body = r'''def main() -> i64
	print(L.value())
	print(L.value())
	print("shared\0literal")
	print(L.empty())
	return 0
'''
        baseline = None
        baseline_order = None
        reordered = False
        static_runtime = cache.runtime(STATIC)
        for header in ('import Lib alias L\n',
                       'import Noise alias N\nimport Lib alias L\n',
                       'import Lib alias L\nimport Noise alias N\n'):
            (root / 'Main.sirius').write_text(header + main_body, encoding='utf-8')
            run_command([compiler, '--static-literals', '--compile-modules', root, 'Main', generated],
                        capture_output=True, check=True, timeout=90)
            code = generated.read_text(encoding='utf-8')
            entries = LITERAL.findall(code)
            identities = {(length, value): name for name, length, value in entries}
            assert len(identities) == len(entries), entries
            assert len(entries) == (2 if header == 'import Lib alias L\n' else 3), entries
            if baseline is None:
                baseline = identities
                baseline_order = [name for name, _, _ in entries]
            assert baseline.items() <= identities.items(), (baseline, identities)
            order = [name for name, _, _ in entries]
            if any(order.index(name) != index for index, name in enumerate(baseline_order)):
                reordered = True
            for name in identities.values():
                assert code.count('s_string_register_literals(&' + name + ', 1);') == 1
                assert code.count('&' + name) >= 2
            for extra, obj, env, stderr in ((STATIC, static_runtime, os.environ, b''),
                                             (flags, runtime, ENV, CLEAN)):
                compile_c(cache.cc, generated, binary, obj, extra_flags=extra)
                result = subprocess.run([binary], env=env, capture_output=True, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                    0, b'shared\0literal\nshared\0literal\nshared\0literal\n\n', stderr), result
        assert reordered, 'fixture did not perturb literal ordering'
        print('PASS stable literal names across module reordering, shared bytes, native and ARC', flush=True)

        # A separate C-level control tests audit registration and immortal
        # identity without relying on the compiler to emit the expected calls.
        generated.write_text(PROBE, encoding='utf-8')
        compile_c(cache.cc, generated, binary, runtime, extra_flags=flags)
        env = dict(os.environ, SIRIUS_ARC_AUDIT_REPORT='1')
        result = subprocess.run([binary, 'clean'], env=env, capture_output=True, timeout=30)
        assert result.returncode == 0 and normalize_newlines(result.stderr) == CLEAN, result
        for mode, message in [('unregistered', 'unregistered static string'),
                              ('duplicate', 'invalid allocation credit'),
                              ('corrupt', 'static string refcount changed'),
                              ('forged-root', 'untracked heap child edge'),
                              ('heap-sentinel', 'unregistered static string')]:
            result = subprocess.run([binary, mode], env=env, capture_output=True, timeout=30)
            assert result.returncode == 86 and message.encode() in result.stderr, (mode, result)
        print('PASS registered immutable identity and five independent ARC fault controls', flush=True)


if __name__ == '__main__':
    main()
