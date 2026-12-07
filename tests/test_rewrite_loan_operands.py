#!/usr/bin/env python3
"""Static check of actual ordinary C against independent MIR loan annotations."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compiler_override, require_cc
from check_rewrite_loan_operands import check
from rewrite_paths import DRIVERS
from test_support import run_list
from test_rewrite_loan_audit import loan_fixtures
from test_rewrite_loan_mir import MODES


def rejects(plain, audited, diagnostic):
    try:
        check(plain, audited)
    except ValueError as exc:
        assert diagnostic in str(exc), exc
    else:
        raise AssertionError('incorrect operand accepted')


def main():
    compiler = compiler_override() or BuildCache(require_cc()).rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-loan-operands-') as td:
        root = Path(td)
        output = root / 'generated.c'

        def emit(source, mode, audit=False):
            run_list([compiler, *(['--loan-audit'] if audit else []), *([mode] if mode else []), source, output], check=True)
            return output.read_text(encoding='utf-8')

        fixtures = (*loan_fixtures(root), (DRIVERS / 'loan_scopes.sirius', b''))
        for fixture, _ in fixtures:
            for mode in MODES:
                stats = check(emit(fixture, mode), emit(fixture, mode, True))
                assert stats['instructions'] > 0
            print(f'PASS actual borrowed operands: {fixture.name}, all six modes', flush=True)

        fixture = DRIVERS / 'borrowed_slots.sirius'
        plain = emit(fixture, '--combined-reuse')
        audited = emit(fixture, '--combined-reuse', True)
        # Two live strings in the overlap function. This changes neither
        # reference counts nor the lifetime of the expected loan.
        original = 'v[6] = s_string_length(borrowed3);'
        wrong = original.replace('borrowed3', 'borrowed4')
        assert original in plain
        rejects(plain.replace(original, wrong, 1), audited, 'borrowed operands differ')
        rejects(plain.replace(original, 'v[6] = UINT64_C(0);', 1), audited, 'borrowed operands differ')
        rejects(plain.replace(original, original + '\nborrowed3 = borrowed3;', 1), audited, 'unexpected borrowed-cell write')
        rejects(plain.replace(original, original + '\n(void)borrowed4;', 1), audited, 'borrowed operands differ')
        # A caller-owned cell can be overwritten without changing its
        # managed references; a runtime loan scan alone would not notice.
        call = re.search(r'^v\[0\] = f0\((r\d+\[1\]), r\d+\[2\]\);$', plain, re.M)
        assert call
        owner = call[1]
        rejects(plain.replace(call[0], f'{owner} = {owner};\n' + call[0], 1), audited, 'unexpected tracked owner write')
        # Ignore comments and literals rather than treating textual names as
        # actual storage references.
        check(plain.replace(original, original + '\n/* borrowed999 */ (void)"borrowed998";', 1), audited)
        projection = re.search(r'^borrowed\d+ = borrowed\d+\.f0\.f0;$', plain, re.M)
        assert projection
        rejects(plain.replace(projection[0], projection[0].replace('.f0.f0', '.f1.f0'), 1), audited, 'borrowed definition differs')
        assignment = 'borrowed0 = p0;'
        assert assignment in plain
        rejects(plain.replace(assignment, 'borrowed0 = p1;', 1), audited, 'borrowed parameter assignment differs')
        print('PASS wrong/missing/extra borrowed read, write, owner epoch, projection and parameter faults')


if __name__ == '__main__':
    main()
