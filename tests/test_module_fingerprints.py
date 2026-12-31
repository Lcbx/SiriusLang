#!/usr/bin/env python3
"""Conservative module fingerprint inputs and collision handling."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path
from rewrite_paths import DRIVERS, MODULES
from test_support import require_assertions, run_command


def main():
    require_assertions()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-module-fingerprints-') as tmp:
        root = Path(tmp)
        for module in MODULES:
            shutil.copyfile(module, root / module.name)
        shutil.copyfile(DRIVERS / 'module_fingerprints.sirius', root / 'Main.sirius')
        generated = root / 'driver.c'
        binary = executable_path(root / 'driver')
        compiled = run_command([compiler, '--compile-modules', root, 'Main', generated], capture_output=True, timeout=180)
        assert compiled.returncode == 0, compiled.stderr.decode('utf-8', errors='replace')
        for flags in ((), ARC_FLAGS):
            compile_c(cache.cc, generated, binary, cache.runtime(flags), extra_flags=flags)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=120)
            assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
    print('PASS conservative module fingerprint inputs and collision checks; native and ARC')


if __name__ == '__main__':
    main()
