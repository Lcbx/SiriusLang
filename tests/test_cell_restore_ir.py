#!/usr/bin/env python3
"""Exhaustively audit the MIR proof driver for consuming cell restoration."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_cell_restore import ENV
from test_support import run_command


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-cell-restore-ir-') as td:
        root = Path(td)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'cell_restore_ir.sirius', root / 'Main.sirius')
        generated, binary = root / 'out.c', executable_path(root / 'out')
        run_command([compiler, '--compile-modules', root, 'Main', generated], check=True,
                    capture_output=True, timeout=180)
        compile_c(cache.cc, generated, binary, cache.runtime(ARC_FLAGS), extra_flags=ARC_FLAGS)
        # Exhaustive root reconciliation scans the proof driver at every MIR label.
        r = run_command([binary], env=ENV, capture_output=True, timeout=300)
        assert (r.returncode, normalize_newlines(r.stdout), normalize_newlines(r.stderr)) == (
            0, b'PASS cell restoration MIR proofs\n', b'Sirius ARC audit: clean exit\n'), r
        print('PASS direct MIR: same index/path, control-flow, parent observations, consuming restore and nested arrays', flush=True)


if __name__ == '__main__':
    main()
