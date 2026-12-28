#!/usr/bin/env python3
"""Direct checked storage-path reads from ordinary records and explicit SoA."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from benchmark_indexed_field_updates import program as indexed_benchmark
from benchmark_ownership import parse_profile

PROGRAM = '''rec Part(numbers: Array[i64], texts: Array[string])
rec Row(label: string, mass: i64)
rec Box(part: Part, rows: SoA[Row])
def index() -> i64
	print(71)
	return -1
def rhs() -> i64
	print(72)
	return 5
def change(p: Box) -> Box
	var b = p
	b.part.numbers[!index()] += rhs()
	b.part.numbers[!0] -= 2
	b.part.numbers[!0] *= 3
	b.part.numbers[!0] /= 5
	b.part.texts[!0] += str(3)
	return b
def number(p: Box) -> i64
	return p.part.numbers[!index()]
def label(p: Box) -> string
	return p.part.texts[!-1]
def mass(p: Box) -> i64
	return p.rows.mass[!0]
def row(p: Box) -> Row
	return p.rows[!0]
def main() -> i64
	var b = Box(Part([7, 9], [str(10)]), SoA[Row]().append(Row(str(12), 13)))
	let saved = b
	let text = label(b)
	b = change(b)
	print(b.part.numbers[!0])
	print(b.part.texts[!0])
	b.part.texts[!0] = str(11)
	b.rows.mass[!0] = 14
	print(number(b))
	print(number(saved))
	print(label(b))
	print(text)
	print(mass(b))
	print(mass(saved))
	print(row(b).label)
	print(row(b).mass)
	print(b.part.numbers[?99] or -1)
	return 0
'''
EXPECTED = b'71\n72\n3\n103\n71\n14\n71\n9\n11\n10\n14\n13\n12\n14\n-1\n'



INDEXED = """rec Part(numbers: Array[i64], texts: Array[string])
rec Group(part: Part, tag: string)
rec State(groups: Array[Group])
def outer() -> i64
	print(71)
	return -1
def inner() -> i64
	print(72)
	return -1
def rhs() -> i64
	print(73)
	return 5
def change(p: State) -> State
	var s = p
	s.groups[!outer()].part.numbers[!inner()] += rhs()
	s.groups[!0].part.numbers[!0] -= 2
	s.groups[!0].part.numbers[!0] *= 3
	s.groups[!0].part.numbers[!0] /= 5
	s.groups[!0].part.texts[!0] += str(3)
	s.groups[!0].part.numbers[!1] = s.groups[!0].part.numbers[!0] + 1
	return s
def main() -> i64
	let numbers = [7, 9]
	let p = Part(numbers, [str(10)])
	let s = State([Group(p, str(12)), Group(p, str(13))])
	let updated = change(s)
	print(updated.groups[!0].part.numbers[!0])
	print(updated.groups[!0].part.numbers[!1])
	print(updated.groups[!0].part.texts[!0])
	print(updated.groups[!0].tag)
	print(updated.groups[!1].part.numbers[!1])
	print(updated.groups[!1].part.texts[!0])
	print(updated.groups[!1].tag)
	print(s.groups[!0].part.numbers[!0])
	print(s.groups[!1].part.numbers[!1])
	print(s.groups[!0].part.texts[!0])
	print(numbers[!0])
	return 0
"""
INDEXED_EXPECTED = b'71\n72\n73\n3\n4\n103\n12\n14\n10\n13\n7\n9\n10\n7\n'

def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'reads.sirius', root / 'reads.c'
        binary = executable_path(root / 'reads')
        source.write_text(PROGRAM, encoding='utf-8')
        audit = ('-DSIRIUS_ARC_AUDIT',)
        env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')

        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)],
                        capture_output=True, check=True, timeout=120)
            return generated.read_text(encoding='utf-8')

        def execute(code, flags, expected=EXPECTED):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, expected, b'Sirius ARC audit: clean exit\n'), result

        for policy in policies:
            code = emit(*policy)
            assert re.search(r's_array_i64_read_cell\([^\n]*\.f\d+\.f\d+,', code), policy
            assert re.search(r'array_get_st1_\d+_\d+_\d+_\d+\([^\n]*\.f\d+\.f\d+,', code), policy
            assert 'array_column_' not in code
            # Four numeric old-value reads and one managed old-value read
            # in change() must address the root, not projected arrays.
            assert len(re.findall(r's_array_i64_read_cell\([^\n]*\.f\d+\.f\d+,', code)) >= 5, policy
            assert len(re.findall(r'array_get_st1_\d+_\d+_\d+_\d+\([^\n]*\.f\d+\.f\d+,', code)) >= 2, policy
            execute(code, audit)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        source.write_text(INDEXED, encoding='utf-8')
        for policy in policies:
            code = emit(*policy)
            # The extracted parent owns the selected inline record. Its old
            # value read and update address that record's field directly.
            assert len(re.findall(r's_array_i64_read_cell\([^\n]*\.f\d+\.f\d+,', code)) >= 4, policy
            assert len(re.findall(r's_array_i64_write_cell\(&[^\n]*\.f\d+\.f\d+,', code)) >= 5, policy
            assert re.search(r'array_get_st1_\d+_\d+_\d+_\d+\([^\n]*\.f\d+\.f\d+,', code), policy
            execute(code, audit, INDEXED_EXPECTED)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')), INDEXED_EXPECTED)
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'), INDEXED_EXPECTED)
        # Both mixed collection layouts use the same physical suffix.
        source.write_text("""rec Part(numbers: Array[i64], texts: Array[string])
rec Group(part: Part, tag: string)
def main() -> i64
	let p = Part([7, 9], [str(10)])
	var s = SoA[Group]().append(Group(p, str(12)))
	let saved = s
	s[!0].part.numbers[!-1] += 5
	print(s[!0].part.numbers[!-1])
	print(saved[!0].part.numbers[!-1])
	var xs = [s, s]
	xs[!0].tag[!0] += str(3)
	print(xs[!0].tag[!0])
	print(xs[!1].tag[!0])
	return 0
""", encoding='utf-8')
        for policy in policies:
            execute(emit(*policy), audit, b'14\n9\n123\n12\n')
        # Bound the redundant ARC traffic without requiring today's residual
        # CoW clones: subsequent improvements may reduce these counts further.
        n = 33
        source.write_text(indexed_benchmark(n, False), encoding='utf-8')
        emit()
        profile = ('-DSIRIUS_OWNERSHIP_PROFILE',)
        compile_c(cc, generated, binary, cache.runtime(profile), extra_flags=profile)
        result = run_command([str(binary)], capture_output=True, timeout=30, check=True)
        assert normalize_newlines(result.stdout) == b'35\n7\n8\n', result
        counts = parse_profile(result.stderr)
        assert counts['i64_retain'] <= n + 3 and counts['array_retain'] <= n + 3, counts
        # Parent and inner indices are evaluated in order. A bad parent
        # must trap before the inner index; a bad inner index before the RHS.
        for parent, inner, op, output in ((2, 0, '+=', b'71\n'),
                                          (0, -2, '+=', b'71\n72\n'),
                                          (2, 0, '=', b'71\n'),
                                          (0, -2, '=', b'71\n72\n73\n')):
            source.write_text(f"""rec Group(values: Array[i64])
rec State(groups: Array[Group])
def parent() -> i64
	print(71)
	return {parent}
def inner() -> i64
	print(72)
	return {inner}
def rhs() -> i64
	print(73)
	return 1
def main() -> i64
	var s = State([Group([1])])
	s.groups[!parent()].values[!inner()] {op} rhs()
	return 0
""", encoding='utf-8')
            for policy in policies:
                emit(*policy)
                compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
                result = run_command([str(binary)], capture_output=True, timeout=30)
                assert result.returncode != 0 and normalize_newlines(result.stdout) == output and b'index out of bounds' in result.stderr, (policy, result)
        source.write_text('rec Part(numbers: Array[i64])\nrec Box(part: Part)\n'
                          'def index() -> i64\n\tprint(71)\n\treturn -2\n'
                          'def rhs() -> i64\n\tprint(72)\n\treturn 3\n'
                          'def main() -> i64\n\tvar p = Box(Part([1]))\n'
                          '\tp.part.numbers[!index()] += rhs()\n\treturn 0\n', encoding='utf-8')
        emit()
        compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
        result = run_command([str(binary)], capture_output=True, timeout=30)
        assert result.returncode != 0 and normalize_newlines(result.stdout) == b'71\n' and b'index out of bounds' in result.stderr, result
    print('PASS direct storage-path reads: ordinary and SoA, indexed parents, selected modes, snapshots, index evaluation, bounds, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
