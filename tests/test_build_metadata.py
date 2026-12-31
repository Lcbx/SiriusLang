#!/usr/bin/env python3
"""Split build-option records agree with the requested build and each unit."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compiler_override, require_cc
from test_link_metadata import write_path_list
from test_split_dispatch import LIBRARY, BODY
from test_support import run_command


def main():
    compiler = compiler_override() or BuildCache(require_cc()).rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-build-metadata-') as td:
        root = Path(td)
        (root / 'Main.sirius').write_text('import Lib alias L\n' + BODY, encoding='utf-8')
        (root / 'Lib.sirius').write_text(LIBRARY, encoding='utf-8')
        generated = root / 'generated.c'
        paths = root / 'paths'
        for static in (False, True):
            for audit in (False, True):
                flags = (['--static-literals'] if static else []) + (['--loan-audit'] if audit else [])
                run_command([compiler, '--split-modules', *flags, '--compile-modules', root, 'Main', generated],
                            capture_output=True, check=True, timeout=180)
                manifest = Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()
                units = [generated, *(Path(str(generated) + suffix) for suffix in
                                     ('.shared.h', '.dispatch.c', '.literals.c')),
                         *(Path(str(generated) + row.split('\t')[1]) for row in manifest)]
                sidecars = [Path(str(unit) + '.build-meta') for unit in units]
                write_path_list(paths, sidecars)
                command = [compiler, *flags, '--check-build-metadata', paths]
                result = run_command(command, capture_output=True, timeout=90)
                assert result.returncode == 0, result
                for other_static, other_audit in ((not static, audit), (static, not audit)):
                    other_flags = (['--static-literals'] if other_static else []) + (['--loan-audit'] if other_audit else [])
                    result = run_command([compiler, *other_flags, '--check-build-metadata', paths], capture_output=True, timeout=90)
                    assert result.returncode != 0 and b'incompatible or invalid build metadata' in result.stderr, result
                for path in sidecars:
                    original = path.read_bytes()
                    for invalid in (b'', original[:-1], original + b'x', original.replace(b'v1', b'v2')):
                        path.write_bytes(invalid)
                        result = run_command(command, capture_output=True, timeout=90)
                        assert result.returncode != 0 and b'incompatible or invalid build metadata' in result.stderr, result
                    path.unlink()
                    result = run_command(command, capture_output=True, timeout=90)
                    assert result.returncode != 0 and b'cannot read build metadata' in result.stderr, result
                    path.write_bytes(original)
                result = run_command(command, capture_output=True, timeout=90)
                assert result.returncode == 0, result
        write_path_list(paths, [])
        result = run_command([compiler, '--check-build-metadata', paths], capture_output=True, timeout=90)
        assert result.returncode != 0, result
    print('PASS split build-option agreement and invalid metadata')


if __name__ == '__main__':
    main()
