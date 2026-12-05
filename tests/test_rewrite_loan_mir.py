#!/usr/bin/env python3
"""MIR-driven native provenance, lexical edges, and direct-call token audit."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from test_support import run_list
from test_rewrite_loan_audit import loan_fixtures
from instrument_rewrite_loans import instrument

MODES = ('', '--conservative-ownership', '--scope-drops', '--reuse-slots',
         '--combined-drops', '--combined-reuse')
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
CLEAN = b'Sirius ARC audit: clean exit\n'


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    flags = (*ARC_FLAGS, '-I', str(ROOT / 'tools'))
    with tempfile.TemporaryDirectory(prefix='sirius-mir-loan-') as td:
        root = Path(td)
        generated, modified = root / 'generated.c', root / 'modified.c'
        binary = executable_path(root / 'program')

        def emit(fixture, mode='', audit=True):
            args = [compiler, *(['--loan-audit'] if audit else []), *([mode] if mode else []), fixture, generated]
            run_list(args, check=True)
            code = generated.read_text(encoding='utf-8')
            assert ('#include "loan_probe.h"' in code) == audit
            return code

        def native(code):
            modified.write_text(code, encoding='utf-8')
            compile_c(cache.cc, modified, binary, runtime, extra_flags=flags)
            return subprocess.run([binary], capture_output=True, env=ENV, timeout=30)

        def clean(code, expected=None):
            result = native(code)
            assert result.returncode == 0 and normalize_newlines(result.stderr) == CLEAN, result
            if expected is not None:
                assert normalize_newlines(result.stdout) == expected, result

        def fails(code, message):
            result = native(code)
            assert result.returncode == 87 and message.encode() in result.stderr, result

        scope_fixture = DRIVERS / 'loan_scopes.sirius'
        fixtures = (*loan_fixtures(root), (scope_fixture, b'7\n99\n9\n'))
        for fixture, expected in fixtures:
            for mode in MODES:
                code = emit(fixture, mode)
                if mode in ('--conservative-ownership', '--scope-drops'):
                    assert 'loan_capture_logical(' not in code and 'loan_call_begin(' not in code
                clean(code, expected)
            print(f'PASS MIR loan audit: {fixture.name}, all six ownership modes', flush=True)

        # All faults below preserve the owned roots. The wrong projection and
        # call argument also evade the old C-derived provenance observer when
        # it instruments the already-incorrect native program.
        fixture = DRIVERS / 'borrowed_slots.sirius'
        plain = emit(fixture, '--reuse-slots', False)
        audited = emit(fixture, '--reuse-slots')
        projection = re.search(r'^borrowed\d+ = (borrowed\d+)\.f0\.f0;$', plain, re.M)
        assert projection, 'expected a nested string projection'
        correct = projection[0]
        wrong = correct.replace('.f0.f0', '.f1.f0')
        assert correct in audited
        clean(plain.replace(correct, wrong, 1))
        old_probe, _ = instrument(plain.replace(correct, wrong, 1))
        clean(old_probe)
        fails(audited.replace(correct, wrong, 1), 'borrowed reference provenance changed')
        print('PASS wrong emitted projection escapes ARC and C-derived probe, fails MIR audit')

        call = re.search(r'\bf0\((r\d+\[\d+\]), (r\d+\[\d+\])\);', plain)
        assert call and call[1] != call[2]
        correct = call[0]
        wrong = f'f0({call[2]}, {call[1]});'
        assert correct in audited
        clean(plain.replace(correct, wrong, 1))
        old_probe, _ = instrument(plain.replace(correct, wrong, 1))
        clean(old_probe)
        fails(audited.replace(correct, wrong, 1), 'borrowed reference provenance changed')
        print('PASS wrong live caller arguments escape ARC and C-derived probe, fail caller token check')

        # The intended loan is still valid, but the actual ordinary C use
        # names a different live loan. Native provenance checks alone do not
        # observe which expression was evaluated.
        from check_rewrite_loan_operands import check
        reuse_plain = emit(fixture, '--combined-reuse', False)
        reuse_audit = emit(fixture, '--combined-reuse')
        correct = 'v[6] = s_string_length(borrowed3);'
        wrong = correct.replace('borrowed3', 'borrowed4')
        assert correct in reuse_plain and correct in reuse_audit
        result = native(reuse_audit.replace(correct, wrong, 1))
        assert result.returncode == 0 and normalize_newlines(result.stderr) == CLEAN, result
        assert normalize_newlines(result.stdout) != b'24\n72\n126\n23\n', result
        try:
            check(reuse_plain.replace(correct, wrong, 1), reuse_audit)
        except ValueError as exc:
            assert 'borrowed operands differ' in str(exc), exc
        else:
            raise AssertionError('wrong actual borrowed operand accepted')
        print('PASS wrong live ordinary operand escapes exact ARC and MIR runtime audit, fails static check')

        # Find two logical loan definitions assigned to the same physical cell.
        definitions = list(re.finditer(r'^loan_capture_logical\(&loan_(\d+), &(borrowed\d+), [^\n]+?;\n', audited, re.M))
        reused = next((a, b) for i, a in enumerate(definitions) for b in definitions[i+1:]
                      if a[2] == b[2] and a[1] != b[1])
        a, b = reused
        fails(audited[:b.end()] + f'loan_check(&loan_{a[1]});\n' + audited[b.end():],
              'borrowed physical cell reused')
        print('PASS stale logical ID rejected after physical borrowed-cell reuse')

        # An actually executed lexical edge invalidates a loan without any
        # physical write at that edge. Inject a read immediately afterwards.
        scoped = emit(scope_fixture, '--combined-reuse')
        edge = re.search(r'^if \(loan_previous == (\d+)\) loan_write\(&loan_scope_(\d+)\);\n', scoped, re.M)
        assert edge and f'LoanProbe loan_{edge[2]} = {{0}};' in scoped
        read = f'if (loan_previous == {edge[1]}) loan_check(&loan_{edge[2]});\n'
        fails(scoped[:edge.end()] + read + scoped[edge.end():], 'borrowed logical lifetime ended')
        print('PASS use after actual lexical exit rejected without physical overwrite')

        # Skip a no-op label while keeping its C label syntactically used.
        # The actual transition is outside the MIR's declared successor set.
        correct = 'goto L1;\nS_MIR_LABEL(1);'
        wrong = 'if (0) goto L1;\ngoto L2;\nS_MIR_LABEL(1);'
        assert correct in plain and correct in audited
        clean(plain.replace(correct, wrong, 1))
        fails(audited.replace(correct, wrong, 1), 'unexpected control-flow edge')
        print('PASS incorrect actual CFG edge rejected')

        # The module CLI must use exactly the same policy and audit path.
        run_list([compiler, '--loan-audit', '--compile-modules-combined-reuse',
                  DRIVERS, 'loan_scopes', generated], check=True)
        clean(generated.read_text(encoding='utf-8'), b'7\n99\n9\n')
        print('PASS module CLI with MIR loan audit')


if __name__ == '__main__':
    main()
