#!/usr/bin/env python3
"""Prepared declarations and semantic call requests survive concrete body checks."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, require_cc
from project_paths import ROOT, normalize_newlines
from test_support import run_command


def main(drivers=(('prepared_declarations', b'prepared declarations preserved\n'),
                  ('declaration_retirement', b'declaration environments retired\n'),
                  ('generic_reference_rollback', b'generic reference rollback preserved\n'))):
    cc = require_cc()
    cache = BuildCache(cc)
    modules = tuple(ROOT / 'src' / (name + '.sirius') for name in ('lexer', 'parser', 'semantic', 'ir', 'types', 'identity'))
    flags = ARC_FLAGS
    if os.environ.get('SIRIUS_TEST_SANITIZERS'):
        flags += ('-fsanitize=address,undefined', '-fno-omit-frame-pointer')
    for driver, expected in drivers:
        binary = cache.rewrite_driver('specialized-test', ROOT / 'tests/drivers' / (driver + '.sirius'),
                                      extra_modules=modules, runtime_flags=flags, extra_flags=flags,
                                      translation_timeout=90)
        # Exact reconciliation scans every live heap edge and active root
        # at each function boundary and MIR label; do not sample these proofs.
        print(f'Running exhaustive ARC: {driver}', flush=True)
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
            result = run_command([binary], capture_output=True, timeout=300)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result
        print(f'PASS exhaustive ARC: {driver}', flush=True)
    print('PASS prepared declaration reuse: type-table extension, private names, distinct instances, failed check, typed requests, result cache rollback, environment retirement, ARC')


if __name__ == '__main__':
    main()
