#!/usr/bin/env python3
"""Compare controlled split-module object reuse with a clean native build."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, C_FLAGS, BuildCache, compiler_override, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import RUNTIME
from test_support import require_assertions, run_command

require_assertions()

MAIN = '''import Left alias L
import Right alias R
def main() -> i64
\tlet original = L.label()
\tlet changed = original + "!"
\tprint(changed)
\tprint(original)
\tprint("saved")
\tprint(R.value())
\treturn 0
'''
LEFT = '''export def label() -> string
\treturn "saved"
'''


def right(value, extra=''):
    return f'export def value() -> i64\n{extra}\treturn {value}\n'


def mapped_right(target):
    return f'''def twice(x: i64) -> i64
\treturn x * 2
def increment(x: i64) -> i64
\treturn x + 1
export def value() -> i64
\tlet original = [10, 20]
\tlet first = map_intrinsic(twice, original)
\tlet second = map_intrinsic(twice, original)
\tlet third = map_intrinsic({target}, original)
\tprint(first[!0])
\tprint(second[!1])
\tprint(original[!1])
\treturn third[!0]
'''


def floating_right(use_fma):
    expression = 'fma(values, 2.0, 1.0)' if use_fma else 'values'
    return f'''export def value() -> i64
\tlet values = [1.0, 2.0]
\tlet result = {expression}
\tprint(result[!1])
\treturn 20
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    flags = ('-DSIRIUS_STATIC_STRINGS', *ARC_FLAGS)
    common = [cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-I', str(ROOT / 'tools')]
    runtime = cache.runtime(flags)

    # This is a conservative, in-process comparison of the inputs used by this
    # fixture, not a persistent cache key or an independently compiled ABI.
    headers = tuple((str(path), path.read_bytes())
                    for directory in (RUNTIME, ROOT / 'tools')
                    for path in sorted(directory.glob('*.h')))
    fixed_inputs = (cache.toolchain, tuple(common), headers)

    with tempfile.TemporaryDirectory(prefix='sirius-split-incremental-') as td:
        root = Path(td)
        sources = root / 'sources'
        sources.mkdir()
        (sources / 'Main.sirius').write_text(MAIN, encoding='utf-8')
        (sources / 'Left.sirius').write_text(LEFT, encoding='utf-8')
        incremental, clean = root / 'incremental', root / 'clean'
        incremental.mkdir()
        clean.mkdir()
        previous = {}

        def build(directory, old, expected_literals):
            generated = directory / 'generated.c'
            run_command([compiler, '--split-modules', '--static-literals', '--loan-audit',
                         '--compile-modules', sources, 'Main', generated],
                        capture_output=True, check=True, timeout=90)
            header = Path(str(generated) + '.shared.h').read_bytes()
            manifest = Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()
            entries = [line.split('\t') for line in manifest]
            assert {owner for owner, _ in entries} == {'Main', 'Left', 'Right'}, entries
            units = [('entry', generated),
                     ('dispatch', Path(str(generated) + '.dispatch.c')),
                     ('literals', Path(str(generated) + '.literals.c')),
                     *((owner, Path(str(generated) + suffix)) for owner, suffix in entries)]
            literal_code = units[2][1].read_text(encoding='utf-8')
            literal_names = re.findall(r'^S_String (sl1_\w+) = ', literal_code, re.MULTILINE)
            assert len(literal_names) == len(set(literal_names)) == expected_literals, literal_names
            assert literal_code.count('s_string_register_literals(') == expected_literals
            current, reused = {}, set()
            for name, source in units:
                obj = directory / f'{name}.o'
                inputs = (fixed_inputs, source.name, source.read_bytes(), header)
                current[name] = inputs
                if old.get(name) == inputs and obj.is_file():
                    reused.add(name)
                else:
                    run_command([*common, '-c', source, '-o', obj], capture_output=True, check=True, timeout=90)
            binary = executable_path(directory / 'program')
            run_command([cc, *(directory / f'{name}.o' for name, _ in units), runtime,
                         *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1',
                                         'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1',
                                         'SIRIUS_ARC_AUDIT_REPORT': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            return current, reused, (result.returncode, normalize_newlines(result.stdout),
                                     normalize_newlines(result.stderr)), header

        for value, extra, addition, expected, literal_count, header_changed in (
                (10, '', '', b'saved!\nsaved\nsaved\n10\n', 2, False),
                (20, '', '', b'saved!\nsaved\nsaved\n20\n', 2, False),
                (20, '\tprint("new literal")\n', '', b'saved!\nsaved\nsaved\nnew literal\n20\n', 3, False),
                (20, '\tprint("new literal")\n', '\nexport def extra(x: i64) -> i64\n\treturn x + 1\n',
                 b'saved!\nsaved\nsaved\nnew literal\n20\n', 3, False),
                (20, '\tprint("new literal")\n', '\nexport def extra(x: f64) -> f64\n\treturn x + 1.0\n',
                 b'saved!\nsaved\nsaved\nnew literal\n20\n', 3, True)):
            (sources / 'Right.sirius').write_text(right(value, extra) + addition, encoding='utf-8')
            current, reused, result, header = build(incremental, previous, literal_count)
            _, clean_reused, clean_result, clean_header = build(clean, {}, literal_count)
            assert not clean_reused
            assert header == clean_header
            assert result == clean_result == (0, expected, b'Sirius ARC audit: clean exit\n'), (result, clean_result)
            if previous:
                assert 'Right' not in reused, reused
                if header_changed:
                    assert header != previous_header
                    assert not reused, reused
                else:
                    assert header == previous_header
                    assert 'Left' in reused, reused
                    if literal_count != previous_literal_count:
                        assert 'literals' not in reused
                print(f'PASS edit {value}, header changed={header != previous_header}, reused={sorted(reused)}')
            previous, previous_header, previous_literal_count = current, header, literal_count

        # Both scalar functions and the array type exist before the edit.
        # Only the map target in Right changes, so Left must remain reusable.
        previous = {}
        for target, result_value in (('twice', 20), ('increment', 11)):
            (sources / 'Right.sirius').write_text(mapped_right(target), encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            expected = f'saved!\nsaved\nsaved\n20\n40\n20\n{result_value}\n'.encode()
            assert header == clean_header
            assert result == clean_result == (0, expected, b'Sirius ARC audit: clean exit\n')
            for name in ('entry', 'Left', 'Main', 'Right'):
                code = current[name][2].decode()
                definitions = re.findall(r'^static inline [^\n]*\bs_map_(sf1_\d+_\d+_\d+_\d+)\(', code, re.MULTILINE)
                references = re.findall(r'\bs_map_(sf1_\d+_\d+_\d+_\d+)\(', code)
                assert len(definitions) == len(set(definitions)), (name, definitions)
                assert set(definitions) == set(references), (name, definitions, references)
                assert len(definitions) == ((1 if target == 'twice' else 2) if name == 'Right' else 0), (name, definitions)
            if previous:
                assert header == previous_header
                assert 'Left' in reused and 'Right' not in reused, reused
                print(f'PASS map target edit, reused={sorted(reused)}')
            previous, previous_header = current, header

        # Float types are already present when Right introduces its first
        # intrinsic. Other module sources and the shared header stay stable.
        previous = {}
        for use_fma in (False, True):
            (sources / 'Right.sirius').write_text(floating_right(use_fma), encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            assert header == clean_header
            expected = b'saved!\nsaved\nsaved\n5\n20\n' if use_fma else b'saved!\nsaved\nsaved\n2\n20\n'
            assert result == clean_result == (0, expected, b'Sirius ARC audit: clean exit\n')
            for name in ('entry', 'dispatch', 'literals', 'Left', 'Main', 'Right'):
                code = current[name][2].decode()
                count = code.count('static inline S_Array *s_array_f64_fma(')
                assert count == int(use_fma and name == 'Right'), (name, count)
            if previous:
                assert header == previous_header
                assert reused == {'entry', 'dispatch', 'literals', 'Left', 'Main'}, reused
                print(f'PASS intrinsic edit, reused={sorted(reused)}')
            previous, previous_header = current, header


if __name__ == '__main__':
    main()
