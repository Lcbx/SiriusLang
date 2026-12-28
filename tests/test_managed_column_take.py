#!/usr/bin/env python3
"""Owned managed column replacements: native ARC, CoW and transfer counters."""
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc, compile_c
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS
from test_support import ownership_policies, run_command
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from instrument_rewrite_loans import instrument

EXPECTED = b'999\n999\n999\nold\n0\nold\n'
# Existing credits can share the replaced cell's children. Live replacements
# and borrowed parameters must remain valid; nested SoA is an ordinary cell.
ALIASES = '''rec Inner(text: string)
rec Row(name: string, nested: SoA[Inner])
def replace(rows: SoA[Row], name: string) -> SoA[Row]
	var result = rows
	result.name[!-1] = name
	print(name)
	return result
def main() -> i64
	var rows = SoA[Row]().append(Row(str(12), SoA[Inner]().append(Inner(str(34)))))
	let saved = rows
	let live = rows.name[!0]
	rows.name[!0] = live
	print(live)
	rows.name[!0] = rows.name[!0]
	rows.nested[!0] = rows.nested[!0]
	rows.nested[!-1] = SoA[Inner]().append(Inner(str(56)))
	rows = replace(rows, str(78))
	print(rows.name[!0])
	print(rows.nested[!0].text[!0])
	print(saved.name[!0])
	print(saved.nested[!0].text[!0])
	return 0
'''
ALIASES_EXPECTED = b'12\n78\n78\n56\n12\n34\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    audit = ('-DSIRIUS_ARC_AUDIT',)
    env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, generated = root / 'source.sirius', root / 'program.c'
        binary = executable_path(root / 'program')
        source.write_bytes((DRIVERS / 'managed_column_take.sirius').read_bytes())

        def emit(*opts):
            run_command([str(compiler), *opts, str(source), str(generated)], capture_output=True, check=True, timeout=120)
            return generated.read_text(encoding='utf-8')

        def execute(text, flags, expected=EXPECTED, trap=False):
            generated.write_text(text, encoding='utf-8')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            r = run_command([str(binary)], env=env, capture_output=True, timeout=30)
            assert normalize_newlines(r.stdout) == expected, r
            if trap:
                assert r.returncode != 0 and b'index out of bounds' in r.stderr, r
            else:
                assert r.returncode == 0, r
            return r.stderr

        for policy in policies:
            text = emit(*policy)
            stderr = execute(text, audit)
            assert normalize_newlines(stderr) == b'Sirius ARC audit: clean exit\n', stderr
        normal = emit()
        reuse = emit('--reuse-slots')
        assert len(re.findall(r'^s_array_set_item_take\(&r\d+\[\d+\]\.f\d+', normal, re.M)) == 3
        assert not re.search(r'^s_array_set_item_take\(&r\d+\[\d+\]\.f\d+', emit('--conservative-ownership'), re.M)
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        instrumented, _ = instrument(reuse)
        assert normalize_newlines(execute(instrumented, audit + ('-I', str(Path(__file__).resolve().parents[1] / 'tools')))) == b'Sirius ARC audit: clean exit\n'
        measurements = [parse_profile(execute(text, ('-DSIRIUS_OWNERSHIP_PROFILE',))) for text in (normal, reuse)]
        assert measurements[0] == measurements[1], measurements
        counts = measurements[0]
        # Fixed fresh values must not produce per-iteration retain traffic.
        assert counts['string_retain'] < 20 and counts['i64_retain'] < 20, counts
        assert counts['array_clone'] == counts['array_copied'] == 3, counts
        assert counts['string_new'] == counts['string_free'] == 2002, counts
        assert counts['i64_new'] == counts['i64_free'] == 1001, counts
        source.write_text(ALIASES, encoding='utf-8')
        for policy in policies:
            assert normalize_newlines(execute(emit(*policy), audit, ALIASES_EXPECTED)) == b'Sirius ARC audit: clean exit\n'
        reuse = emit('--reuse-slots')
        check_slots(emit('--slot-audit'), reuse)
        check_loans(reuse, emit('--loan-audit', '--reuse-slots'))
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            execute(reuse, audit + ('-fsanitize=address,undefined', '-fno-omit-frame-pointer'), ALIASES_EXPECTED)
        # RHS evaluated before a trapping store, including the consuming path.
        source.write_text('rec Row(text: string)\ndef rhs() -> string\n\tprint(1)\n\treturn str(2)\ndef main() -> i64\n\tvar rows = SoA[Row]()\n\trows.text[!0] = rhs()\n\treturn 0\n', encoding='utf-8')
        execute(emit(), (), b'1\n', trap=True)
    print('PASS managed column takes: ARC, CoW, aliasing, traps and bounded retain traffic')


if __name__ == '__main__':
    main()
