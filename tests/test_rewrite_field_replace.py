#!/usr/bin/env python3
"""Direct checked field-array replacement, order, CoW and managed credits."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_rewrite_ownership import parse_profile
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c

EXPECTED = b'71\n72\n4\n9\nfalse\nnew\nb!\n7\nnew\n4\nb!\n12\n'
BOUNDS = '''rec Item(value: i64)
rec State(items: Array[Item])
def index() -> i64
\tprint(71)
\treturn -2
def value() -> Item
\tprint(72)
\treturn Item(2)
def main() -> i64
\tvar s = State([Item(1)])
\t%s
\treturn 0
'''


def run(*args, check=True):
    return subprocess.run([str(x) for x in args], capture_output=True,
                          check=check, timeout=120)


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        audit, profile = root / 'audit.o', root / 'profile.o'
        for obj, flag in ((audit, '-DSIRIUS_ARC_AUDIT'), (profile, '-DSIRIUS_OWNERSHIP_PROFILE')):
            execute([cc, *C_FLAGS, flag, '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(obj)])
        c, binary, source = root / 'generated.c', executable_path(root / 'program'), root / 'bounds.sirius'
        counts = []
        for flags in ([], ['--reuse-slots'], ['--conservative-ownership'], ['--scope-drops']):
            run(compiler, *flags, DRIVERS / 'field_replace.sirius', c)
            code = c.read_text()
            assert re.search(r's_array_i64_set\(&\w+\[\d+\]\.f', code), flags
            assert re.search(r's_array_set\(&\w+\[\d+\]\.f', code), flags
            if not flags or flags == ['--reuse-slots']:
                assert re.search(r's_array_set_item_take\(&\w+\[\d+\]\.f', code), flags
            compile_rewrite_c(cc, c, binary, audit)
            result = run(binary)
            assert normalize_newlines(result.stdout) == EXPECTED and not result.stderr, result
            compile_rewrite_c(cc, c, binary, profile)
            result = run(binary)
            assert normalize_newlines(result.stdout) == EXPECTED, result
            profile_counts = parse_profile(result.stderr)
            for kind in ('i64', 'array', 'dict', 'string'):
                assert profile_counts[kind + '_new'] == profile_counts[kind + '_free'], profile_counts
            counts.append(profile_counts)
            # Plain assignment checks the index after RHS evaluation. The
            # nested element-field case must check the old read before RHS.
            for assignment, expected in (
                ('s.items[!index()] = value()', b'71\n72\n'),
                ('s.items[!index()].value = value().value', b'71\n'),
            ):
                source.write_text(BOUNDS % assignment, encoding='utf-8')
                run(compiler, *flags, source, c)
                compile_rewrite_c(cc, c, binary, audit)
                result = run(binary, check=False)
                assert result.returncode != 0 and b'index out of bounds' in result.stderr, result
                assert normalize_newlines(result.stdout) == expected, (flags, assignment, result)
        default, reuse, conservative, scope = counts
        assert default == reuse, counts
        # Only the two live snapshot updates clone in the default pipeline.
        assert (default['i64_clone'], default['array_clone'], default['alloc_calls']) == (1, 1, 13), counts
        assert (default['i64_copied'], default['array_copied']) == (2, 2), counts
        assert (conservative['i64_clone'], conservative['array_clone']) == (2, 3), counts
        assert conservative == scope, counts
    print('PASS direct field replacement: both layouts, managed credits, nested updates, snapshots, bounds/evaluation order and four emission modes')


if __name__ == '__main__':
    main()
