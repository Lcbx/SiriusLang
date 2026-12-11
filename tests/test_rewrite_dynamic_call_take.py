#!/usr/bin/env python3
"""Dynamic last-use ownership transfer: profiles, snapshots, MIR and loan tokens."""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_dynamic_fold import fixture, expected
from benchmark_rewrite_ownership import parse_profile
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from check_rewrite_loan_operands import check as check_loans
from check_rewrite_slot_occupancy import check as check_slots
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, SOURCE
from test_rewrite_array_layout import POLICIES
from test_support import run_command

PARTIAL = '''rec Pair(left: Array[i64], right: Array[i64])

def grow(a: Array[i64], b: Array[i64], c: Array[i64], d: Array[i64]) -> Pair
	return Pair(a.append(len(c)), b.append(len(d)))

def shifted(a: Array[i64], b: Array[i64], c: Array[i64], d: Array[i64]) -> Pair
	return Pair(a.append(len(c) + 1), b.append(len(d) + 1))

def choose(flag: bool) -> Fn[Array[i64], Array[i64], Array[i64], Array[i64], Pair]
	if flag
		return grow
	return shifted

def main() -> i64
	let c = [10, 20, 30]
	let d = [40, 50]
	let f = choose(len(c) == 3)
	let p = f([1], [2], c, d)
	print(p.left[!1])
	print(p.right[!1])
	let a = [7]
	let q = f(a, a, c, d)
	print(q.left[!0])
	print(q.right[!1])
	let b = [8]
	let saved = [b]
	let h = choose(false)
	let r = h(b, [9], c, d)
	print(r.left[!1])
	print(r.right[!1])
	print(len(saved[!0]))
	print(saved[!0][!0])
	return 0
'''
PARTIAL_EXPECTED = b'3\n2\n7\n2\n4\n3\n1\n8\n'


MIXED = '''rec Box(a: Array[i64], b: Array[i64], c: Array[i64], d: Array[i64], e: Array[i64])

rec Pair(left: Array[i64], right: Array[i64])

def grow(box: Box, keep: Array[i64]) -> Pair
	return Pair(box.a.append(len(keep)), box.b)

def inspect(box: Box, keep: Array[i64]) -> Pair
	return Pair([len(box.a) + len(box.b) + len(box.c) + len(box.d) + len(box.e)], [len(keep)])

def choose(flag: bool) -> Fn[Box, Array[i64], Pair]
	if flag
		return grow
	return inspect

def main() -> i64
	let keep = [10, 20]
	let f = choose(len(keep) == 2)
	let a = f(Box([1], [2], [3], [4], [5]), keep)
	print(a.left[!1])
	print(a.right[!0])
	let g = choose(len(keep) == 3)
	let b = g(Box([1], [2], [3], [4], [5]), keep)
	print(b.left[!0])
	print(b.right[!0])
	print(len(keep))
	let c = g(Box([1], [2], [3], [4], [5]), [9])
	print(c.left[!0])
	print(c.right[!0])
	return 0
'''
MIXED_EXPECTED = b'2\n2\n5\n2\n2\n5\n1\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-dynamic-take-') as td:
        root = Path(td)
        source, generated, binary = root/'Main.sirius', root/'generated.c', executable_path(root/'native')
        (root/'Std').mkdir()
        shutil.copyfile(ROOT/'stdlib/Std/Functional.sirius', root/'Std/Functional.sirius')

        def emit(*flags, modules=False):
            if modules:
                policy = next((f for f in flags if f in {p[0] for p in POLICIES if p}), '')
                options = [f for f in flags if f != policy]
                command = [compiler, *options, '--compile-modules' + (policy[1:] if policy else ''), root, 'Main', generated]
            else:
                command = [compiler, *flags, source, generated]
            result = run_command(command, capture_output=True, timeout=90)
            assert result.returncode == 0, result
            return generated.read_text()

        def native(output, flags=ARC_FLAGS, error=None, error_code=87):
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            if error is not None:
                assert result.returncode == error_code and error in result.stderr, result
                return
            assert result.returncode == 0 and normalize_newlines(result.stdout) == output, result
            return result.stderr

        size = 128
        counts = {}
        for mode, dynamic in (('direct', False), ('dynamic', True)):
            source.write_text(fixture(size, dynamic))
            text = emit(modules=True)
            if dynamic:
                assert re.search(r'= s_invoke_\d+_take1\(', text), text[-10000:]
            counts[mode] = parse_profile(native(expected(size), ('-DSIRIUS_OWNERSHIP_PROFILE',)))
        assert counts['dynamic'] == counts['direct'], counts
        assert counts['dynamic']['i64_clone'] == counts['dynamic']['i64_copied'] == 0, counts
        source.write_text(fixture(size, True))
        text = emit('--conservative-ownership', modules=True)
        assert '_take1(' not in text
        before = parse_profile(native(expected(size), ('-DSIRIUS_OWNERSHIP_PROFILE',)))
        assert before['i64_clone'] >= size and before['i64_copied'] >= size*(size-1)//2, before
        for policy in POLICIES:
            emit('--loan-audit', *policy, modules=True)
            assert not native(expected(size))

        # A borrowing alternate target must not prevent the consuming fold
        # from receiving the unique accumulator credit.
        source.write_text(fixture(size, True, mixed=True))
        text = emit(modules=True)
        assert re.search(r'= s_invoke_\d+_take1\(', text)
        mixed_counts = parse_profile(native(expected(size), ('-DSIRIUS_OWNERSHIP_PROFILE',)))
        assert mixed_counts == counts['direct'], mixed_counts

        source.write_text(MIXED)
        for policy in POLICIES:
            for audit in ([], ['--loan-audit']):
                emit(*audit, *policy)
                assert not native(MIXED_EXPECTED)
        plain = emit('--reuse-slots')
        assert 'dispatch_roots[]' in plain
        audited = emit('--loan-audit', '--reuse-slots')
        assert 'LoanProbe owned0' in audited
        assert 'forwarded[] = {owned0, caller->tokens[0]}' in audited
        assert 'forwarded[] = {owned0, owned1}' in audited
        check_loans(plain, audited)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            assert not native(MIXED_EXPECTED, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        generated.write_text(audited.replace('forwarded[] = {owned0, caller->tokens[0]}', 'forwarded[] = {caller->tokens[0], owned0}', 1))
        native(MIXED_EXPECTED, error=b'borrowed reference provenance changed')

        # If dispatcher-owned roots are omitted, the borrowing target's
        # first MIR checkpoint must detect the missing credits.
        faulty = re.sub(r'if \(s_arc_audit_roots_enabled\(\)\) s_arc_audit_frame_enter\(&dispatch_frame, dispatch_roots, \d+\);', '(void)dispatch_roots; (void)dispatch_frame;', plain)
        faulty = faulty.replace('if (s_arc_audit_roots_enabled()) s_arc_audit_frame_leave(&dispatch_frame);', '')
        assert faulty != plain
        generated.write_text(faulty)
        native(MIXED_EXPECTED, error=b'heap root/child credit mismatch', error_code=86)
        slot = emit('--slot-audit')
        assert not native(MIXED_EXPECTED)
        check_slots(slot, plain)

        source.write_text(PARTIAL)
        for policy in POLICIES:
            for audit in ([], ['--loan-audit']):
                emit(*audit, *policy)
                assert not native(PARTIAL_EXPECTED)
        plain = emit('--reuse-slots')
        assert re.search(r'= s_invoke_\d+_take1_take2\(', plain)
        assert re.search(r'= s_invoke_\d+\(', plain)  # repeated argument remains borrowed
        audited = emit('--loan-audit', '--reuse-slots')
        check_loans(plain, audited)
        token_order = 'caller->tokens[0], caller->tokens[1]'
        assert token_order in audited
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            assert not native(PARTIAL_EXPECTED, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        generated.write_text(audited.replace(token_order, 'caller->tokens[1], caller->tokens[0]', 1))
        native(PARTIAL_EXPECTED, error=b'borrowed reference provenance changed')
        # Slot audit may not be combined with loan audit; check independently.
        slot = emit('--slot-audit')
        assert not native(PARTIAL_EXPECTED)
        check_slots(slot, plain)

    driver = cache.rewrite_driver('invoke-take-ir', DRIVERS/'invoke_take_ir.sirius', extra_modules=(SOURCE/'ir.sirius',))
    result = run_command([driver], capture_output=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    print('PASS dynamic fold CoW, mixed targets, dispatcher roots and loans, partial transfers, snapshots and malformed MIR')


if __name__ == '__main__':
    main()
