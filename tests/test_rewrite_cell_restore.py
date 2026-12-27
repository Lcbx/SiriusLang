#!/usr/bin/env python3
"""Private consuming cell extraction/restoration: MIR proofs, CoW and audits."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_indexed_field_updates import program as indexed_benchmark
from benchmark_ownership import parse_profile
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from check_rewrite_loan_operands import check as check_loans
from check_rewrite_slot_occupancy import check as check_slots
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import ownership_policies, run_command

ENV = dict(os.environ, SIRIUS_ARC_AUDIT_ROOT_INTERVAL='1',
           SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
REFERENCE = ('-DSIRIUS_CELL_RESTORE_REFERENCE',)
PROFILE = ('-DSIRIUS_OWNERSHIP_PROFILE',)
HELPER = 's_array_extract_for_update('
NESTED = '''def main() -> i64
\tvar a = [[1, 2], [3, 4]]
\tlet child = a[!0]
\tfor j in 0..33
\t\ta[!0][!-1] += 1
\tprint(child[!1])
\tprint(a[!0][!1])
\tprint(a[!1][!1])
\treturn 0
'''

# Typed zero storage must remain safe for drop/ARC scans with union and
# optional siblings, and the same child may have two independent credits.
MANAGED = """rec A(text: string)
rec B(n: i64)
let Choice = A | B
rec R(values: Array[i64], sibling: Array[i64], label: Choice, maybe: Optional[string])
def main() -> i64
	let values = [1, 2]
	var a = [R(values, values, A(str(7)), string?(str(8)))]
	for j in 0..33
		a[!0].values[!-1] += 1
	print(a[!0].values[!1])
	print(a[!0].sibling[!1])
	print(Choice.index(a[!0].label))
	print(a[!0].maybe or "missing")
	return 0
"""

# Parent aliases and call effects must remain visible on the fallback path.
FALLBACK = '''rec Item(values: Array[i64], text: string)
def rhs(a: Array[Item]) -> i64
\tprint(a[!0].values[!0])
\treturn 3
def main() -> i64
\tvar a = [Item([1, 2], str(7))]
\ta[!0].values[!0] += rhs(a)
\tprint(a[!0].values[!0])
\tprint(a[!0].text)
\treturn 0
'''


# A bounded chain of consuming restorations must preserve snapshots at
# every level, including a separately retained middle array.
DEEP = '''def main() -> i64
	var a = [[[1, 2], [3, 4]]]
	let middle = a[!0]
	let saved = a
	for j in 0..33
		a[!0][!0][!-1] += 1
	print(a[!0][!0][!1])
	print(middle[!0][!1])
	print(saved[!0][!0][!1])
	print(a[!0][!1][!1])
	return 0
'''

STRINGS = '''rec Item(names: Array[string])
def main() -> i64
	var a = [Item([str(7), str(8)])]
	let saved = a
	for j in 0..33
		a[!0].names[!-1] += "x"
	print(a[!0].names[!1])
	print(a[!0].names[!0])
	print(saved[!0].names[!1])
	return 0
'''


# Field loans between indexed levels are local to the extracted parent.
MIXED = '''rec Child(values: Array[i64], label: string)
rec Part(children: Array[Child])
rec Group(part: Part, label: string)
rec State(groups: Array[Group])
def main() -> i64
	var s = State([Group(Part([Child([1, 2], str(7))]), str(8))])
	let saved = s
	for k in 0..33
		s.groups[!0].part.children[!0].values[!-1] += 1
	print(s.groups[!0].part.children[!0].values[!1])
	print(s.groups[!0].part.children[!0].label)
	print(s.groups[!0].label)
	print(saved.groups[!0].part.children[!0].values[!1])
	return 0
'''


# Stable indexed self-growth collapses the duplicate RHS extraction while
# keeping the original checked target and its exact writeback.
GROWTH = '''rec Part(values: Array[i64], mapping: Dict[i64, i64])
rec Item(part: Part, label: string)
def main() -> i64
	var a = [Item(Part([1, 2], Dict[i64, i64]().insert(0, 8)), str(7))]
	let saved = a
	let index = 0
	for k in 1..34
		a[!index].part.values = a[!index].part.values.append(k)
		a[!0].part.mapping = a[!0].part.mapping.insert(k, k+1)
	print(len(a[!0].part.values))
	print(len(a[!0].part.mapping))
	print(a[!0].part.mapping[!33])
	print(a[!0].label)
	print(len(saved[!0].part.values))
	print(len(saved[!0].part.mapping))
	return 0
'''

# Mixed record/index paths and a negative index carried by a binding.
MIXED_GROWTH = '''rec Item(values: Array[i64], mapping: Dict[i64, i64])
rec Group(items: Array[Item])
rec State(groups: Array[Group])
def main() -> i64
	var a = State([Group([Item([1, 2], Dict[i64, i64]().insert(0, 8))])])
	let saved = a
	let index = -1
	for k in 1..34
		a.groups[!index].items[!0].values = a.groups[!index].items[!0].values.append(k)
		a.groups[!index].items[!0].mapping = a.groups[!index].items[!0].mapping.insert(k, k+1)
	print(len(a.groups[!0].items[!0].values))
	print(len(a.groups[!0].items[!0].mapping))
	print(a.groups[!0].items[!0].mapping[!33])
	print(len(saved.groups[!0].items[!0].values))
	print(len(saved.groups[!0].items[!0].mapping))
	return 0
'''

# Managed append and replacement of an existing managed dictionary value.
MANAGED_GROWTH = '''rec Item(names: Array[string], mapping: Dict[string, string])
def main() -> i64
	var a = [Item([str(7)], Dict[string, string]().insert("key", str(8)))]
	let saved = a
	let index = -1
	for k in 0..33
		a[!index].names = a[!index].names.append("new")
		a[!index].mapping = a[!index].mapping.insert("key", "changed")
	print(len(a[!0].names))
	print(a[!0].names[!-1])
	print(a[!0].mapping[!"key"])
	print(len(saved[!0].names))
	print(saved[!0].mapping[!"key"])
	return 0
'''

# Distinct indices and calls must retain independent read/evaluation order.
GROWTH_FALLBACK = '''rec Item(values: Array[i64])
def index() -> i64
	print(7)
	return 0
def rhs(a: Array[Item]) -> i64
	print(len(a[!0].values))
	return 3
def main() -> i64
	var a = [Item([1, 2]), Item([4])]
	a[!0].values = a[!1].values.append(5)
	print(a[!0].values[!0])
	a[!index()].values = a[!index()].values.append(6)
	print(len(a[!0].values))
	a[!0].values = a[!0].values.append(rhs(a))
	print(a[!0].values[!-1])
	return 0
'''


DIRECT_GROWTH = """def main() -> i64
	var a = [[1, 2]]
	var d = [Dict[string, string]().insert("key", str(8))]
	let index = -1
	let saved = a
	let old = d
	for k in 0..33
		a[!index] = a[!index].append(k)
		d[!0] = d[!0].insert("key", "changed")
	print(len(a[!0]))
	print(a[!0][!-1])
	print(d[!0][!"key"])
	print(len(saved[!0]))
	print(old[!0][!"key"])
	return 0
"""

DIRECT_DEEP = """def main() -> i64
	var a = [[[1, 2]]]
	let saved = a
	for k in 0..33
		a[!0][!0] = a[!0][!0].append(k)
	print(len(a[!0][!0]))
	print(len(saved[!0][!0]))
	return 0
"""

DIRECT_FALLBACK = """def index() -> i64
	print(7)
	return 0
def rhs(a: Array[Array[i64]]) -> i64
	print(a[!0][!0])
	return 9
def main() -> i64
	var a = [[1], [2]]
	a[!0] = a[!1].append(5)
	print(a[!0][!0])
	a[!index()] = a[!index()].append(6)
	print(len(a[!0]))
	a[!0] = a[!0].append(rhs(a))
	print(a[!0][!-1])
	return 0
"""


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-cell-restore-') as td:
        root = Path(td)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'cell_restore_ir.sirius', root / 'Main.sirius')
        generated, binary = root / 'out.c', executable_path(root / 'out')
        run_command([compiler, '--compile-modules', root, 'Main', generated], check=True,
                    capture_output=True, timeout=180)
        compile_c(cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        # Exhaustive root reconciliation scans the compiler proof driver
        # at every MIR label; allow for its much larger audit workload.
        r = run_command([binary], env=ENV, capture_output=True, timeout=300)
        assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
            0, b'PASS cell restoration MIR proofs\n', b'Sirius ARC audit: clean exit\n'), r
        print('PASS direct MIR: same index/path, control-flow, parent observations, consuming restore and nested arrays', flush=True)
        source = root / 'source.sirius'

        def emit(text, *opts):
            source.write_text(text, encoding='utf-8')
            run_command([compiler, *opts, source, generated], check=True, capture_output=True, timeout=90)
            return generated.read_text(encoding='utf-8')

        def execute(code, expected, flags=ARC_FLAGS, args=(), trap=False):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            r = run_command([binary, *args], env=ENV, capture_output=True, timeout=30)
            if trap:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                    1, expected, b'Sirius panic: index out of bounds\n'), r
            elif PROFILE[0] in flags:
                assert r.returncode == 0 and normalize_newlines(r.stdout) == expected, r
                return parse_profile(r.stderr)
            else:
                assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
                    0, expected, b'Sirius ARC audit: clean exit\n'), r

        n = 33
        for shared in (False, True):
            text = indexed_benchmark(n, shared)
            expected = b'35\n7\n8\n' + (b'2\n' if shared else b'')
            for policy in policies:
                code = emit(text, *policy)
                execute(code, expected)
                execute(code, expected, ARC_FLAGS + REFERENCE)
            code = emit(text)
            assert code.count(HELPER) == 1, code
            current = execute(code, expected, PROFILE)
            reference = execute(code, expected, PROFILE + REFERENCE)
            assert current['i64_clone'] == int(shared) and current['i64_copied'] == 4*int(shared), current
            assert current['array_clone'] == reference['array_clone'] == int(shared), (current, reference)
            assert reference['i64_clone'] == n and reference['i64_copied'] == 4*n, reference
            assert reference['i64_retain'] - current['i64_retain'] == n-int(shared), (current, reference)
            assert reference['array_retain'] - current['array_retain'] == n-int(shared), (current, reference)
            assert reference['alloc_calls'] - current['alloc_calls'] == n-int(shared), (current, reference)
            reused = emit(text, '--reuse-slots')
            check_slots(emit(text, '--slot-audit'), reused)
            loan = emit(text, '--loan-audit', '--reuse-slots')
            check_loans(reused, loan)
            execute(loan, expected)
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        print('PASS indexed record: unique/shared parent, exact clone and ARC counts, selected modes, reference and loan/slot audits', flush=True)

        expected = b'2\n35\n4\n'
        code = emit(NESTED)
        assert code.count(HELPER) == 1, code
        current = execute(code, expected, PROFILE)
        reference = execute(code, expected, PROFILE + REFERENCE)
        assert (current['i64_clone'], current['i64_copied'], current['array_clone']) == (1, 2, 0), current
        assert (reference['i64_clone'], reference['i64_copied'], reference['array_clone']) == (33, 66, 0), reference
        for policy in policies:
            execute(emit(NESTED, *policy), expected)
        reused = emit(NESTED, '--reuse-slots')
        check_slots(emit(NESTED, '--slot-audit'), reused)
        loan = emit(NESTED, '--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, expected)
        expected = b'35\n2\n0\n8\n'
        code = emit(MANAGED)
        assert code.count(HELPER) == 1, code
        current = execute(code, expected, PROFILE)
        assert (current['i64_clone'], current['i64_copied'], current['array_clone']) == (1, 2, 0), current
        for policy in policies:
            execute(emit(MANAGED, *policy), expected)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(code, expected, ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        for text, expected, groups, old_clones, new_clones in (
                (DEEP, b'35\n2\n2\n4\n', 2, 67, 3),
                (STRINGS, b'8' + b'x'*33 + b'\n7\n8\n', 1, 34, 2),
                (MIXED, b'35\n7\n8\n2\n', 2, 67, 3),
                (MIXED.replace('\tlet saved = s\n', '').replace('\tprint(saved.groups[!0].part.children[!0].values[!1])\n', ''),
                 b'35\n7\n8\n', 2, 66, 0),
                (DEEP.replace('\tlet middle = a[!0]\n\tlet saved = a\n', '').replace('\tprint(middle[!0][!1])\n\tprint(saved[!0][!0][!1])\n', ''),
                 b'35\n4\n', 2, 66, 0),
                (STRINGS.replace('\tlet saved = a\n', '').replace('\tprint(saved[!0].names[!1])\n', ''),
                 b'8' + b'x'*33 + b'\n7\n', 1, 33, 0)):
            code = emit(text)
            assert code.count(HELPER) == groups, code
            current = execute(code, expected, PROFILE)
            reference = execute(code, expected, PROFILE + REFERENCE)
            # Count both generic and specialized integer array clones.
            assert current['array_clone'] + current['i64_clone'] == new_clones, current
            assert reference['array_clone'] + reference['i64_clone'] == old_clones, reference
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
        print('PASS managed string replacement and balanced deep restoration', flush=True)
        for shared in (False, True):
            text = GROWTH if shared else GROWTH.replace('\tlet saved = a\n', '').replace('\tprint(len(saved[!0].part.values))\n\tprint(len(saved[!0].part.mapping))\n', '')
            expected = b'35\n34\n34\n7\n' + (b'2\n1\n' if shared else b'')
            code = emit(text)
            assert code.count(HELPER) == 2, code
            current = execute(code, expected, PROFILE)
            reference = execute(code, expected, PROFILE + REFERENCE)
            assert (current['array_clone'], current['i64_clone'], current['dict_clone']) == (int(shared), int(shared), int(shared)), current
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
        for text, expected, groups, current_clones, old_clones in (
                (MIXED_GROWTH, b'35\n34\n34\n2\n1\n', 4, (2, 1, 1), (67, 33, 33)),
                (MANAGED_GROWTH, b'34\nnew\nchanged\n1\n8\n', 2, (2, 0, 1), (34, 0, 33))):
            code = emit(text)
            assert code.count(HELPER) == groups, code
            current = execute(code, expected, PROFILE)
            reference = execute(code, expected, PROFILE + REFERENCE)
            def clones(profile):
                return profile['array_clone'], profile['i64_clone'], profile['dict_clone']
            assert clones(current) == current_clones, current
            # The copying reference still detaches the children every time.
            assert clones(reference)[1:] == old_clones[1:], reference
            assert clones(reference)[0] >= current_clones[0], reference
            if groups == 2:
                assert clones(reference)[0] == old_clones[0], reference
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
        code = emit(GROWTH_FALLBACK)
        assert HELPER not in code, code
        execute(code, b'4\n7\n7\n3\n3\n3\n')
        text = GROWTH.replace('let index = 0', 'let index = 1')
        code = emit(text)
        execute(code, b'', trap=True)
        execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        print('PASS nested growth: unique/shared append and insert, stable indices, call fallback, bounds and audits', flush=True)
        for shared in (False, True):
            text = DIRECT_GROWTH if shared else DIRECT_GROWTH.replace('\tlet saved = a\n\tlet old = d\n', '').replace('\tprint(len(saved[!0]))\n\tprint(old[!0][!"key"])\n', '')
            expected = b'35\n32\nchanged\n' + (b'2\n8\n' if shared else b'')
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
        code = emit(DIRECT_DEEP)
        assert code.count(HELPER) == 2, code
        execute(code, b'35\n2\n')
        mixed = 'rec State(arrays: Array[Array[Array[i64]]])\n' + DIRECT_DEEP.replace('var a = [[[1, 2]]]', 'var s = State([[[1, 2]]])').replace('let saved = a', 'let saved = s').replace('a[!0]', 's.arrays[!0]').replace('saved[!0]', 'saved.arrays[!0]')
        code = emit(mixed)
        assert code.count(HELPER) == 2, code
        execute(code, b'35\n2\n')
        managed = DIRECT_DEEP.replace('[[[1, 2]]]', '[[[str(1), str(2)]]]').replace('.append(k)', '.append("new")')
        code = emit(managed)
        assert code.count(HELPER) == 2, code
        execute(code, b'35\n2\n')
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(code, b'35\n2\n', ARC_FLAGS + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        code = emit(DIRECT_FALLBACK)
        assert HELPER not in code, code
        execute(code, b'2\n7\n7\n3\n2\n9\n')
        code = emit(DIRECT_GROWTH.replace('let index = -1', 'let index = -2'))
        execute(code, b'', trap=True)
        execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        print('PASS direct indexed collection growth: append/insert, snapshots, managed operands, deep growth, fallback and audits', flush=True)
        code = emit(FALLBACK)
        assert HELPER not in code, code
        execute(code, b'1\n4\n7\n')
        for outer, inner in ((1, 0), (0, 1), (-2, 0), (0, -2)):
            text = f'def main() -> i64\n\tvar a = [[1]]\n\ta[!{outer}][!{inner}] += 1\n\treturn 0\n'
            code = emit(text)
            assert code.count(HELPER) == 1, code
            execute(code, b'', trap=True)
            execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        for outer, middle, inner in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, -2, 0)):
            text = f'def main() -> i64\n\tvar a = [[[1]]]\n\ta[!{outer}][!{middle}][!{inner}] += 1\n\treturn 0\n'
            code = emit(text)
            assert code.count(HELPER) == 2, code
            execute(code, b'', trap=True)
            execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        for outer, middle, inner in ((1, 0, 0), (0, 1, 0), (0, 0, 2), (0, -2, 0)):
            text = MIXED.replace('s.groups[!0].part.children[!0].values[!-1] += 1',
                                 f's.groups[!{outer}].part.children[!{middle}].values[!{inner}] += 1')
            code = emit(text)
            assert code.count(HELPER) == 2, code
            execute(code, b'', trap=True)
            execute(code, b'', ARC_FLAGS + REFERENCE, trap=True)
        print('PASS nested arrays and managed siblings: aliased child, union/optional drop state, checked call fallback and bounds traps', flush=True)


if __name__ == '__main__':
    main()
