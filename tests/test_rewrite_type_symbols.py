#!/usr/bin/env python3
"""Keep emitted structural names stable across unrelated modules and graph order."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from test_support import run_command

KEY = r'st1_\d+_\d+_\d+_\d+'
PREFIX = r'(?:[ROU]|(?:retain|release|store|equal)_[ROUAD]|(?:scan_item|copy_item|drop_item|array_get|dict_copy_key|dict_drop_key|dict_copy_value|dict_drop_value|s_invoke)_)'
SYMBOL = re.compile(r'\b(?:' + PREFIX + KEY + r'(?:_take\d+)*|rewrap_' + KEY + '_' + KEY + r')\b')
OLD_SYMBOL = re.compile(r'\b(?:' + PREFIX + r'\d+(?:_take\d+)*|rewrap_\d+_\d+)\b')
NOISE = '''export rec Unused(flag: Optional[bool], counts: Array[i64])
export def unrelated(x: Unused) -> Unused
	return x
'''
MAIN = '''def main() -> i64
	return Lib.exercise()
'''


def symbols(code):
    assert not OLD_SYMBOL.search(code), OLD_SYMBOL.search(code)
    names = set(SYMBOL.findall(code))
    # Each type-dependent naming path must actually be covered by the fixture.
    for prefix in ('R', 'O', 'U', 'retain_R', 'release_U', 'store_O',
                   'equal_R', 'equal_O', 'equal_U', 'equal_A', 'equal_D',
                   'scan_item_', 'copy_item_', 'drop_item_', 'array_get_',
                   'dict_copy_key_', 'dict_drop_key_', 'dict_copy_value_',
                   'dict_drop_value_', 'rewrap_', 's_invoke_'):
        assert any(name.startswith(prefix + 'st1_') for name in names), prefix
    # A SoA and an ordinary record with the same physical columns remain
    # distinct logical types, each with its own structural C name.
    columns = re.findall(r'typedef struct \{\nS_Array \*f0;\n\} (R' + KEY + r');', code)
    assert len(set(columns)) >= 2, columns
    return names


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtimes = {flags: cache.runtime(flags) for flags in ((), ARC_FLAGS)}
    with tempfile.TemporaryDirectory(prefix='sirius-type-symbols-') as td:
        root = Path(td)
        (root / 'Lib.sirius').write_text((DRIVERS / 'type_symbols.sirius').read_text(encoding='utf-8'), encoding='utf-8')
        (root / 'Noise.sirius').write_text(NOISE, encoding='utf-8')
        generated = root / 'generated.c'
        binary = executable_path(root / 'native')
        baseline = None
        for policy in ('--compile-modules', '--compile-modules-reuse-slots'):
            previous = None
            for imports in ('import Lib alias Lib\n', 'import Noise alias Noise\nimport Lib alias Lib\n', 'import Lib alias Lib\nimport Noise alias Noise\n'):
                (root / 'Main.sirius').write_text(imports + MAIN, encoding='utf-8')
                result = run_command([compiler, policy, root, 'Main', generated], capture_output=True, timeout=90)
                assert result.returncode == 0, (policy, imports, result)
                code = generated.read_text(encoding='utf-8')
                names = symbols(code)
                if baseline is None:
                    baseline = names
                assert baseline <= names, (policy, imports, baseline - names)
                if previous is not None:
                    assert previous != code, 'fixture did not perturb linked output'
                previous = code
                for flags, runtime in runtimes.items():
                    compile_c(cache.cc, generated, binary, runtime, extra_flags=flags)
                    with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                        result = run_command([binary], capture_output=True, timeout=30)
                    assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, b'stable\n', b''), (policy, imports, flags, result)
    print('PASS structural C names: unrelated modules, graph order, collections, rewraps, dispatch, CoW; native and ARC')


if __name__ == '__main__':
    main()
