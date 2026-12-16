#!/usr/bin/env python3
"""Prepared declarations and semantic call requests survive concrete body checks."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command


def main(drivers=(('prepared_declarations', b'prepared declarations preserved\n'),
                  ('declaration_retirement', b'declaration environments retired\n'),
                  ('generic_reference_rollback', b'generic reference rollback preserved\n'))):
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='prepared-declarations-') as td:
        root = Path(td)
        for name in ('lexer', 'parser', 'semantic', 'ir', 'types'):
            shutil.copyfile(ROOT / 'src' / (name + '.sirius'), root / (name + '.sirius'))
        for driver, expected in drivers:
            shutil.copyfile(ROOT / 'tests/drivers' / (driver + '.sirius'), root / 'Main.sirius')
            generated, binary = root / 'driver.c', executable_path(root / 'driver')
            result = run_command([compiler, '--compile-modules', root, 'Main', generated], capture_output=True, timeout=90)
            assert result.returncode == 0, result
            flags = ARC_FLAGS
            if os.environ.get('SIRIUS_TEST_SANITIZERS'):
                flags += ('-fsanitize=address,undefined', '-fno-omit-frame-pointer')
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags)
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
