#!/usr/bin/env python3
"""Direct checked storage-path reads from ordinary records and explicit SoA."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans

PROGRAM = '''rec Part(numbers: Array[i64], texts: Array[string])
rec Row(label: string, mass: i64)
rec Box(part: Part, rows: SoA[Row])
def index() -> i64
	print(71)
	return -1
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
	b.part.numbers[!-1] += 5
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
EXPECTED = b'71\n14\n71\n9\n11\n10\n14\n13\n12\n14\n-1\n'


def main():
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

        def execute(code, flags):
            generated.write_text(code, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            result = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, EXPECTED, b'Sirius ARC audit: clean exit\n'), result

        for policy in POLICIES:
            code = emit(*policy)
            assert re.search(r's_array_i64_read_cell\([^\n]*\.f\d+\.f\d+,', code), policy
            assert re.search(r'array_get_\d+\([^\n]*\.f\d+\.f\d+,', code), policy
            assert 'array_column_' not in code
            execute(code, audit)
        reused = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reused)
        loan = emit('--loan-audit', '--reuse-slots')
        check_loans(reused, loan)
        execute(loan, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(emit(), audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        source.write_text('rec Part(numbers: Array[i64])\nrec Box(part: Part)\n'
                          'def index() -> i64\n\tprint(71)\n\treturn -2\n'
                          'def main() -> i64\n\tlet p = Box(Part([1]))\n'
                          '\tprint(p.part.numbers[!index()])\n\treturn 0\n', encoding='utf-8')
        emit()
        compile_c(cc, generated, binary, cache.runtime(audit), extra_flags=audit)
        result = run_command([str(binary)], capture_output=True, timeout=30)
        assert result.returncode != 0 and normalize_newlines(result.stdout) == b'71\n' and b'index out of bounds' in result.stderr, result
    print('PASS direct storage-path reads: ordinary and SoA, six policies, snapshots, index evaluation, bounds, ARC/loan/slot checks')


if __name__ == '__main__':
    main()
