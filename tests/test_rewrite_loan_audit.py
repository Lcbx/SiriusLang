#!/usr/bin/env python3
"""Independent native loan probe, including balanced-ARC fault injection."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from instrument_rewrite_loans import instrument
from test_support import ownership_modes, run_list
from test_rewrite_arc_mir import COMBINED, MIXED_FIELDS

# Manual deterministic probes exercise address reuse without relying on the
# platform allocator or dereferencing a freed native object.
PROBE = r'''#include "sirius_rewrite_runtime.h"
#include "loan_probe.h"
static void scan(const void *cell, S_ArcAuditVisit visit, void *ctx) {
    visit(*(size_t *const *)cell, ctx);
}
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    loan_at("fault probe");
    size_t object = 1, other = 1;
    s_arc_audit_new(&object, 0);
    s_arc_audit_new(&other, 0);
    size_t *owner = &object, *alias = &other, *borrow = owner, *child = borrow;
    size_t *grandchild = child, *leaf = grandchild;
    uint64_t epoch = 0, nested_scope = 0;
    LoanProbe loan = {0}, nested = {0}, third = {0}, fourth = {0};
    const char *mode = argv[1];
    if (!strcmp(mode, "undefined")) loan_check(&loan);
    if (!strcmp(mode, "wrong-copy")) borrow = alias;
    loan_capture(&loan, &borrow, &owner, scan, NULL, &epoch);
    loan_capture_logical(&nested, &child, &borrow, scan, &loan, NULL,
                         NULL, &nested_scope, NULL);
    loan_capture(&third, &grandchild, &child, scan, &nested, NULL);
    loan_capture(&fourth, &leaf, &grandchild, scan, &third, NULL);
    if (!strcmp(mode, "wrong-live")) borrow = alias;
    if (!strcmp(mode, "changed-source")) {
        /* Transfer the root to another cell, no ARC transition. */
        size_t *tmp = owner; owner = alias; alias = tmp;
    }
    if (!strcmp(mode, "owner-reused")) loan_write(&epoch);
    if (!strcmp(mode, "parent-reused")) loan_capture(&loan, &borrow, &owner, scan, NULL, &epoch);
    if (!strcmp(mode, "dead")) {
        s_arc_audit_release(&object, --object);
        owner = NULL;
    }
    if (!strcmp(mode, "aba")) {
        s_arc_audit_release(&object, --object);
        object = 1;
        s_arc_audit_new(&object, 0);
    }
    /* Restore the root pointer for ARC reconciliation without changing the
       epoch, so only the operation under test can invalidate the loan. */
    if (!strncmp(mode, "branch-", 7) && argc > 2 && !strcmp(argv[2], "taken")) {
        if (!strcmp(mode, "branch-overwrite")) {
            owner = alias; loan_write(&epoch);
            owner = &object;
        }
        if (!strcmp(mode, "branch-consume")) {
            size_t *moved = owner; owner = NULL; loan_write(&epoch);
            owner = moved;
        }
        if (!strcmp(mode, "branch-parent-scope")) loan_write(&nested_scope);
        if (!strcmp(mode, "branch-parent-reuse"))
            loan_capture_logical(&nested, &child, &borrow, scan, &loan, NULL,
                                 NULL, &nested_scope, NULL);
    }
    const void *roots[] = {owner, alias};
    s_arc_audit_check_roots(roots, 2);
    if (!strcmp(mode, "dead")) {
        /* Check the actual stale borrowed cell without reading freed memory. */
        loan_scan(&loan, &borrow, false);
    }
    loan_check(&fourth);
    loan_finish(&fourth);
    loan_finish(&third);
    loan_finish(&nested);
    loan_finish(&loan);
    s_arc_audit_release(&object, --object);
    s_arc_audit_release(&other, --other);
    return 0;
}
'''


def loan_fixtures(root):
    combined, mixed = root / 'combined.sirius', root / 'mixed.sirius'
    combined.write_text(COMBINED, encoding='utf-8')
    mixed.write_text(MIXED_FIELDS, encoding='utf-8')
    return ((DRIVERS / 'borrows.sirius', b'320\n5\n2\n3\n3\n4\n'),
            (DRIVERS / 'borrows_cfg.sirius', b'5120\n2\n3\n23\n22\n22\n86\n'),
            (DRIVERS / 'borrowed_slots.sirius', b'24\n72\n126\n23\n'),
            (combined, b'1\n2\n2\n3\n1\n3\n3\n4\n4\n5\n5\n3\n3\n6\n'),
            (mixed, b'old\n1\n1\n1\nold\nold\n9\nnew\n2\n2\n2\n'),
            (DRIVERS / 'union_loans.sirius', b'512\n4\nfirst\n9\n3\n'),
            (DRIVERS / 'call_take.sirius', b'129\n129\n130\n260\n134\n'))


def main():
    modes = ownership_modes()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    flags = (*ARC_FLAGS, '-I', str(ROOT / 'tools'))
    with tempfile.TemporaryDirectory(prefix='sirius-loan-') as td:
        root = Path(td)
        generated, modified, binary = root / 'generated.c', root / 'probe.c', executable_path(root / 'program')
        fixtures = loan_fixtures(root)
        env = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')
        for fixture, expected in fixtures:
            for mode in modes:
                run_list([compiler, *([mode] if mode else []), fixture, generated], check=True)
                code, stats = instrument(generated.read_text(encoding='utf-8'))
                if mode == '--conservative-ownership':
                    assert stats['definitions'] == 0, stats
                modified.write_text(code, encoding='utf-8')
                compile_c(cache.cc, modified, binary, runtime, extra_flags=flags)
                result = subprocess.run([binary], capture_output=True, env=env, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, expected, b'Sirius ARC audit: clean exit\n'), (fixture, mode, result)
            print(f'PASS loan audit: {fixture.name}, selected modes', flush=True)
        # Fault in actual emitted C: change a borrowed parameter copy to a
        # different, equally live parameter. Exact roots cannot detect it.
        run_list([compiler, '--reuse-slots', DRIVERS / 'borrowed_slots.sirius', generated], check=True)
        original = generated.read_text(encoding='utf-8')
        assignment = 'borrowed0 = p0;'
        wrong = '(void)p0; borrowed0 = p1;'
        assert assignment in original and 'borrowed1 = p1;' in original
        modified.write_text(original.replace(assignment, wrong, 1), encoding='utf-8')
        compile_c(cache.cc, modified, binary, runtime, extra_flags=flags)
        result = subprocess.run([binary], capture_output=True, env=env, timeout=30)
        assert result.returncode == 0 and b'clean exit' in result.stderr, result
        audited, _ = instrument(original)
        modified.write_text(audited.replace(assignment, wrong, 1), encoding='utf-8')
        compile_c(cache.cc, modified, binary, runtime, extra_flags=flags)
        result = subprocess.run([binary], capture_output=True, env=env, timeout=30)
        assert result.returncode == 87 and b'provenance changed' in result.stderr, result
        print('PASS wrong generated borrowed copy escapes exact ARC but fails loan audit')
        modified.write_text(PROBE, encoding='utf-8')
        compile_c(cache.cc, modified, binary, runtime, extra_flags=flags)
        cases = {'undefined': 'used before definition', 'wrong-copy': 'provenance changed',
                 'wrong-live': 'provenance changed', 'changed-source': 'provenance changed',
                 'owner-reused': 'owning source cell overwritten', 'parent-reused': 'borrowed source cell reused',
                 'dead': 'unregistered borrowed reference', 'aba': 'provenance changed'}
        for mode, message in cases.items():
            result = subprocess.run([binary, mode], capture_output=True, timeout=30)
            assert result.returncode == 87 and message.encode() in result.stderr, (mode, result)
        assert subprocess.run([binary, 'clean'], capture_output=True, timeout=30).returncode == 0
        print('PASS eight independent loan fault probes; exact ARC reconciliation accepts the balanced faults')
        branches = {'branch-overwrite': 'owning source cell overwritten or consumed',
                    'branch-consume': 'owning source cell overwritten or consumed',
                    'branch-parent-scope': 'borrowed logical lifetime ended',
                    'branch-parent-reuse': 'borrowed source cell reused'}
        for mode, message in branches.items():
            clean = subprocess.run([binary, mode, 'skipped'], capture_output=True, timeout=30)
            assert clean.returncode == 0, (mode, clean)
            fault = subprocess.run([binary, mode, 'taken'], capture_output=True, timeout=30)
            assert fault.returncode == 87 and message.encode() in fault.stderr, (mode, fault)
        print('PASS four transitive owner and parent faults only on the executed branch')


if __name__ == '__main__':
    main()
