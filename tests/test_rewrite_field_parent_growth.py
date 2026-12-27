#!/usr/bin/env python3
"""Direct indexed growth through inline fields and indexed parent records."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_rewrite_cell_restore import ENV, HELPER, PROFILE, REFERENCE
from benchmark_ownership import parse_profile
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from check_rewrite_loan_operands import check as check_loans
from check_rewrite_slot_occupancy import check as check_slots
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import ownership_policies, run_command

PROGRAM = '''rec Part(arrays: Array[Array[i64]], mappings: Array[Dict[string, string]])
rec State(part: Part)
def main() -> i64
	var s = State(Part([[1, 2]], [Dict[string, string]().insert("key", "old")]))
	let saved = s
	let index = -1
	for k in 0..33
		s.part.arrays[!index] = s.part.arrays[!index].append(k)
		s.part.mappings[!0] = s.part.mappings[!0].insert("key", "new")
	print(len(s.part.arrays[!0]))
	print(s.part.arrays[!0][!-1])
	print(s.part.mappings[!0][!"key"])
	print(len(saved.part.arrays[!0]))
	print(saved.part.mappings[!0][!"key"])
	return 0
'''
FALLBACK = '''rec State(arrays: Array[Array[i64]])
def index() -> i64
	print(7)
	return 0
def rhs(s: State) -> i64
	print(len(s.arrays[!0]))
	return 9
def main() -> i64
	var s = State([[1], [2]])
	s.arrays[!0] = s.arrays[!1].append(5)
	print(s.arrays[!0][!0])
	s.arrays[!index()] = s.arrays[!index()].append(6)
	print(len(s.arrays[!0]))
	s.arrays[!0] = s.arrays[!0].append(rhs(s))
	print(s.arrays[!0][!-1])
	return 0
'''


# Identical index values and physical types are not enough: both the root
# binding and the field selectors must agree before the RHS read is reused.
DISTINCT_PATHS = '''rec Part(arrays: Array[Array[i64]], other: Array[Array[i64]])
rec State(part: Part)
def main() -> i64
	var s = State(Part([[1]], [[2]]))
	let t = State(Part([[3]], [[4]]))
	s.part.arrays[!0] = t.part.arrays[!0].append(5)
	print(s.part.arrays[!0][!0])
	print(t.part.arrays[!0][!0])
	s.part.arrays[!0] = s.part.other[!0].append(6)
	print(s.part.arrays[!0][!0])
	print(len(s.part.other[!0]))
	return 0
'''


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='field-parent-growth-') as td:
        root = Path(td)
        source, generated = root/'source.sirius', root/'out.c'
        binary = executable_path(root/'out')

        def emit(text, *opts):
            source.write_text(text, encoding='utf-8')
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text(encoding='utf-8')

        def execute(code, expected, flags=ARC_FLAGS, trap=False):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary], env=ENV, capture_output=True, timeout=30)
            if trap:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (1, expected, b'Sirius panic: index out of bounds\n'), r
            elif PROFILE[0] in flags:
                assert r.returncode == 0 and normalize_newlines(r.stdout) == expected, r
                return parse_profile(r.stderr)
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n'), r

        for shared in (False, True):
            text = PROGRAM if shared else PROGRAM.replace('\tlet saved = s\n', '').replace('\tprint(len(saved.part.arrays[!0]))\n\tprint(saved.part.mappings[!0][!"key"])\n', '')
            expected = b'35\n32\nnew\n' + (b'2\nold\n' if shared else b'')
            code = emit(text)
            assert code.count(HELPER) == 2, code
            current = execute(code, expected, PROFILE)
            reference = execute(code, expected, PROFILE + REFERENCE)
            assert (current['array_clone'], current['i64_clone'], current['dict_clone']) == (2*int(shared), int(shared), int(shared)), current
            assert (reference['i64_clone'], reference['dict_clone']) == (33, 33), reference
            for policy in policies:
                execute(emit(text, *policy), expected)
            execute(code, expected, ARC_FLAGS + REFERENCE)
            reused = emit(text, '--reuse-slots')
            check_slots(emit(text, '--slot-audit'), reused)
            loan = emit(text, '--loan-audit', '--reuse-slots')
            check_loans(reused, loan)
            execute(loan, expected)
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        print('PASS field parent growth: unique/shared, selected modes, exact clone counts and audits', flush=True)
        # An enclosing indexed record must also restore its extracted cell.
        text = PROGRAM.replace('var s = State(Part([[1, 2]], [Dict[string, string]().insert("key", "old")]))', 'var s = [State(Part([[1, 2]], [Dict[string, string]().insert("key", "old")]))]').replace('s.part.', 's[!0].part.').replace('saved.part.', 'saved[!0].part.')
        code = emit(text)
        assert code.count(HELPER) == 4, code
        expected = b'35\n32\nnew\n2\nold\n'
        current = execute(code, expected, PROFILE)
        assert (current['array_clone'], current['i64_clone'], current['dict_clone']) == (3, 1, 1), current
        execute(code, expected)
        reused = emit(text, '--reuse-slots')
        check_slots(emit(text, '--slot-audit'), reused)
        loan = emit(text, '--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, expected)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        print('PASS enclosing indexed parent restoration', flush=True)
        # A child alias alone must not force a parent clone, but the child
        # must detach once. The second fixture exercises managed array cells.
        text = PROGRAM.replace('let saved = s', 'let child = s.part.arrays[!0]').replace('print(len(saved.part.arrays[!0]))', 'print(len(child))').replace('print(saved.part.mappings[!0][!"key"])', 'print(child[!0])')
        code = emit(text)
        assert code.count(HELPER) == 2, code
        current = execute(code, b'35\n32\nnew\n2\n1\n', PROFILE)
        assert (current['array_clone'], current['i64_clone'], current['dict_clone']) == (0, 1, 0), current
        text = PROGRAM.replace('Array[Array[i64]]', 'Array[Array[string]]').replace('[[1, 2]]', '[[str(1), str(2)]]').replace('.append(k)', '.append("more")')
        code = emit(text)
        assert code.count(HELPER) == 2, code
        expected = b'35\nmore\nnew\n2\nold\n'
        current = execute(code, expected, PROFILE)
        assert (current['array_clone'], current['dict_clone']) == (3, 1), current
        execute(code, expected)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        print('PASS aliased child and managed append elements', flush=True)
        code = emit(FALLBACK)
        assert HELPER not in code, code
        execute(code, b'2\n7\n7\n3\n3\n9\n')
        for policy in policies:
            code = emit(DISTINCT_PATHS, *policy)
            assert HELPER not in code, code
            execute(code, b'3\n3\n2\n1\n')
        print('PASS distinct roots and sibling field selectors remain independent', flush=True)
        code = emit(PROGRAM.replace('let index = -1', 'let index = -2'))
        execute(code, b'', trap=True)
        execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        print('PASS effectful and unequal indices, parent observation and bounds fallback', flush=True)


if __name__ == '__main__':
    main()
