#!/usr/bin/env python3
"""Round-trip versioned literal link metadata through Sirius and the filesystem."""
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
from test_support import run_command


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-link-metadata-') as td:
        root = Path(td)
        for module in MODULES:
            shutil.copyfile(module, root / module.name)
        shutil.copyfile(DRIVERS / 'link_metadata.sirius', root / 'Main.sirius')
        source = root / 'generated.c'
        binary = executable_path(root / 'native')
        compiled = run_command([compiler, '--compile-modules', root, 'Main', source], capture_output=True, timeout=180)
        assert compiled.returncode == 0, compiled
        for flags in ((), ARC_FLAGS):
            compile_c(cache.cc, source, binary, cache.runtime(flags), extra_flags=flags)
            saved = root / 'literals.metadata'
            arbitrary = root / 'arbitrary.bin'
            arbitrary.write_bytes(b'\x80invalid')
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary, saved, arbitrary], capture_output=True, timeout=90)
            assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), (flags, result)
            assert b'line\n:a\0\xc3\xa9' in saved.read_bytes()
    print('PASS literal metadata round-trip, malformed input, reconciliation, native and ARC')


if __name__ == '__main__':
    main()
