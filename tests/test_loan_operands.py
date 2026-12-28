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
from test_support import ownership_modes, run_list
from test_loan_audit import loan_fixtures


def rejects(plain, audited, diagnostic):
    try:
        check(plain, audited)
    except ValueError as exc:
        assert diagnostic in str(exc), exc
    else:
        raise AssertionError('incorrect operand accepted')


def main():
    modes = ownership_modes()
    compiler = compiler_override() or BuildCache(require_cc()).rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-loan-operands-') as td:
        root = Path(td)
        output = root / 'generated.c'

        def emit(source, mode, audit=False):
            run_list([compiler, *(['--loan-audit'] if audit else []), *([mode] if mode else []), source, output], check=True)
            return output.read_text(encoding='utf-8')

        fixtures = (*loan_fixtures(root), (DRIVERS / 'loan_scopes.sirius', b''))
        for fixture, _ in fixtures:
            for mode in modes:
                stats = check(emit(fixture, mode), emit(fixture, mode, True))
                assert stats['instructions'] > 0
                if fixture.name == 'union_loans.sirius':
                    borrowing = mode not in ('--conservative-ownership', '--scope-drops')
                    for key in ('union_single_tag_definitions', 'union_multi_tag_definitions'):
                        assert (stats[key] > 0) == borrowing, stats
            print(f'PASS actual borrowed operands: {fixture.name}, selected modes', flush=True)

        # Grouped union fields have different physical indices per tag.
        fixture = DRIVERS / 'union_loans.sirius'
        plain = emit(fixture, '')
        audited = emit(fixture, '', True)
        grouped = re.search(r'^case (\d+):\n(borrowed\d+ = borrowed\d+\.data\.p\d+\.f[01];)\nbreak;$', plain, re.M)
        assert grouped
        wrong = grouped[2][:-2] + ('1;' if grouped[2].endswith('0;') else '0;')
        rejects(plain.replace(grouped[2], wrong, 1), audited, 'borrowed definition differs')
        rejects(plain.replace(grouped[0], grouped[0].replace('case ' + grouped[1], 'case 99'), 1),
                audited, 'borrowed definition differs from MIR projection tag')
        guard = re.search(r'^if \(borrowed\d+\.tag != UINT64_C\(\d+\)\) s_panic\("union match tag mismatch"\);$', plain, re.M)
        selector = re.search(r'^switch \(borrowed\d+\.tag\) \{$', plain, re.M)
        default = 'default: s_panic("union match tag mismatch"); }'
        assert guard and selector and default in plain
        for original, wrong in (
                (guard[0] + '\n', ''),
                (guard[0], guard[0].replace('!=', '==')),
                (selector[0], selector[0].replace('.tag)', '.tag + 1)')),
                (default, 'default: break; }'),
                (default, 'case 99: break;\n' + default)):
            rejects(plain.replace(original, wrong, 1), audited, 'borrowed definition differs from MIR projection tag or guard')
        print('PASS wrong union field, tag, selector, single guard and default trap rejected')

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
        call = re.search(r'^v\[0\] = sf1_\d+_\d+_\d+_\d+\((r\d+\[1\]), r\d+\[2\]\);$', plain, re.M)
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
