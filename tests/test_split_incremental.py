#!/usr/bin/env python3
"""Compare controlled split-module object reuse with a clean native build."""
import os
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, C_FLAGS, BuildCache, compiler_override, link_flags, require_cc
from build_modules import main as build_modules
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
def mapped(values: Array[i64]) -> Array[i64]
\treturn map_intrinsic(twice, values)
def even(n: i64) -> i64
\tif n == 0
\t\treturn 1
\treturn odd(n - 1)
def odd(n: i64) -> i64
\tif n == 0
\t\treturn 0
\treturn even(n - 1)
export def value() -> i64
\tlet original = [10, 20]
\tlet first = map_intrinsic(twice, original)
\tlet second = mapped(original)
\tlet third = map_intrinsic({target}, original)
\tprint(first[!0])
\tprint(second[!1])
\tprint(original[!1])
\treturn third[!0] + twice(0) + even(2) - 1
'''


def floating_right(use_fma):
    expression = 'fma(values, 2.0, 1.0)' if use_fma else 'values'
    return f'''export def value() -> i64
\tlet values = [1.0, 2.0]
\tlet result = {expression}
\tprint(result[!1])
\treturn 20
'''


def rewrap_right(convert, native=False):
    value = 'raw' if convert else '[[U.Word(Word("alpha"))]]'
    native_block = ('''inline C """/* graph-wide native visibility */
static inline int64_t native_visible(S_String **dst, S_String *value,
                                     S_Dict **dict, S_Array_i64 **integers,
                                     S_Array **generic) {
    store_string(dst, value);
    store_dict(dict, NULL);
    store_array(integers, NULL);
    store_managed_array(generic, NULL);
    return signed_value(0);
}
"""\n''' if native else '')
    return f'''{native_block}rec N(value: i64)
rec Word(value: string)
let U = N | Word
export def value() -> i64
\tvar raw = [[Word("alpha")]]
\tlet snapshot = raw
\tlet wrapped: Array[Array[U]] = {value}
\traw[!0][!0] = Word("changed")
\tprint(U.index(wrapped[!0][!0]))
\tprint(snapshot[!0][!0].value)
\treturn 20
'''


def private_record_right(extra):
    field = ', flag: bool' if extra else ''
    argument = ', true' if extra else ''
    return f'''rec Private(value: i64{field})
export def value() -> i64
\tlet item = Private(20{argument})
\treturn item.value
'''


def callback_right(target):
    return f'''def twice(x: i64) -> i64
\treturn x * 2
def increment(x: i64) -> i64
\treturn x + 1
export def value() -> i64
\tlet callbacks = [{target}]
\tlet callback = callbacks[!0]
\treturn callback(10)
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

        # The pre-render resource scan is checked against the renderer for
        # every function. Exercise each resource family with and without
        # static literals and loan instrumentation, including native blocks.
        resource_cases = (
            (mapped_right('twice'), b's_map_'),
            (callback_right('increment'), b's_invoke_'),
            (rewrap_right(True), b'rewrap_'),
            (rewrap_right(True, native=True), b'graph-wide native visibility'),
            (floating_right(True), b's_array_f64_fma'),
        )
        for source, marker in resource_cases:
            (sources / 'Right.sirius').write_text(source, encoding='utf-8')
            for static in (False, True):
                for audit in (False, True):
                    generated = incremental / 'resource-plan.c'
                    options = (['--static-literals'] if static else []) + (['--loan-audit'] if audit else [])
                    run_command([compiler, '--split-modules', *options, '--compile-modules',
                                 sources, 'Main', generated], capture_output=True, check=True, timeout=90)
                    manifest = Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()
                    body = b''.join(Path(str(generated) + line.split('\t')[1]).read_bytes() for line in manifest)
                    assert marker in body or marker in generated.read_bytes(), (marker, options)
        print('PASS pre-render resources across literal and loan-audit modes')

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
                # Repeated uses across functions in one unit share a single
                # declaration, while each unit may declare the same literal.
                declarations = re.findall(rb'^extern S_String (sl1_\w+);$', inputs[2], re.MULTILINE)
                assert len(declarations) == len(set(declarations)), (name, declarations)
                assert set(declarations) <= {literal.encode() for literal in literal_names}, name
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
                 b'saved!\nsaved\nsaved\nnew literal\n20\n', 3, False)):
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
                if 'f64' in addition:
                    assert {'Left', 'Main'} <= reused, reused
                    for name in ('Left', 'Main'):
                        assert b'Sirius f64 requires strict floating-point semantics' not in current[name][2]
                    assert b'Sirius f64 requires strict floating-point semantics' in current['Right'][2]
                    unsafe = run_command([*common, '-ffast-math', '-c', incremental / current['Right'][1],
                                          '-o', incremental / 'unsafe.o'], capture_output=True, timeout=90)
                    assert unsafe.returncode != 0 and b'Sirius f64 requires strict floating-point semantics' in unsafe.stderr
                    run_command([*common, '-ffast-math', '-c', incremental / current['Left'][1],
                                 '-o', incremental / 'integer.o'], capture_output=True, check=True, timeout=90)
                print(f'PASS edit {value}, header changed={header != previous_header}, reused={sorted(reused)}')
            previous, previous_header, previous_literal_count = current, header, literal_count

        # A private layout is local to Right. Its declaration and helpers must
        # not make the header or other module inputs change across the edit.
        previous = {}
        for extra in (False, True):
            (sources / 'Right.sirius').write_text(private_record_right(extra), encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            assert header == clean_header
            assert result == clean_result == (0, b'saved!\nsaved\nsaved\n20\n',
                                               b'Sirius ARC audit: clean exit\n')
            if previous:
                assert header == previous_header
                assert {'Left', 'Main'} <= reused and 'Right' not in reused, reused
                print(f'PASS private layout edit, reused={sorted(reused)}')
            previous, previous_header = current, header

        # A signature edit changes the defining unit and the actual caller.
        previous = {}
        for with_argument in (False, True):
            source_text = MAIN.replace('R.value()', 'R.value(5)') if with_argument else MAIN
            module_text = ('export def value(x: i64) -> i64\n\treturn x + 15\n'
                           if with_argument else right(20))
            (sources / 'Main.sirius').write_text(source_text, encoding='utf-8')
            (sources / 'Right.sirius').write_text(module_text, encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            assert header == clean_header
            assert result == clean_result == (0, b'saved!\nsaved\nsaved\n20\n',
                                               b'Sirius ARC audit: clean exit\n')
            if previous:
                assert header == previous_header
                assert {'entry', 'dispatch', 'literals', 'Left'} <= reused, reused
                assert not {'Main', 'Right'} & reused, reused
                print(f'PASS signature edit, reused={sorted(reused)}')
            previous, previous_header = current, header
        (sources / 'Main.sirius').write_text(MAIN, encoding='utf-8')

        # A private first use of each storage family belongs to Right's unit.
        # Snapshot reads check that helper placement preserves owned values.
        previous = {}
        for managed in (False, True):
            module = right(20)
            if managed:
                module = '''export def value() -> i64
\tvar words = ["saved"]
\tlet snapshot = words
\twords[!0] = "saved" + "!"
\tvar values = [10, 20]
\tlet old = values
\tvalues[!0] = 20
\tvar lookup = Dict[i64, Array[string]]().insert(1, snapshot)
\tlookup = lookup.insert(2, words)
\tprint(snapshot[!0])
\treturn old[!1]
'''
            (sources / 'Right.sirius').write_text(module, encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            expected = b'saved!\nsaved\nsaved\nsaved\n20\n' if managed else b'saved!\nsaved\nsaved\n20\n'
            assert header == clean_header
            assert result == clean_result == (0, expected, b'Sirius ARC audit: clean exit\n')
            helpers = ('store_dict', 'store_array', 'array_index', 'store_managed_array',
                       'managed_array_index', 'store_string')
            for helper in helpers:
                pattern = rb'^static inline (?:void|int64_t) ' + helper.encode() + rb'\('
                assert not re.search(pattern, header, re.MULTILINE), helper
                for name in ('entry', 'dispatch', 'literals', 'Left', 'Main', 'Right'):
                    count = len(re.findall(pattern, current[name][2], re.MULTILINE))
                    if name == 'Right':
                        assert count == int(managed), (name, helper, count)
                    elif helper != 'store_string':
                        assert count == 0, (name, helper, count)
            if previous:
                assert header == previous_header
                assert reused == {'entry', 'dispatch', 'literals', 'Left', 'Main'}, reused
                print(f'PASS storage helper edit, reused={sorted(reused)}')
            previous, previous_header = current, header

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
                prototypes = re.findall(r'^uint64_t (sf1_\d+_\d+_\d+_\d+)\([^;\n]*\);$', code, re.MULTILINE)
                assert len(prototypes) == len(set(prototypes)), (name, prototypes)
                if name == 'Right':
                    for target_name in definitions:
                        assert prototypes.count(target_name) == 1, (target_name, prototypes)
                        assert code.index(target_name + '(') < code.index('s_map_' + target_name + '(')
            if previous:
                assert header == previous_header
                assert 'Left' in reused and 'Right' not in reused, reused
                print(f'PASS map target edit, reused={sorted(reused)}')
            previous, previous_header = current, header

        # A changed function-value target invalidates its dispatcher, while
        # independent modules and the entry point remain reusable.
        previous = {}
        for target, result_value in (('twice', 20), ('increment', 11)):
            (sources / 'Right.sirius').write_text(callback_right(target), encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 2)
            _, _, clean_result, clean_header = build(clean, {}, 2)
            assert header == clean_header
            assert result == clean_result == (0, f'saved!\nsaved\nsaved\n{result_value}\n'.encode(),
                                               b'Sirius ARC audit: clean exit\n')
            if previous:
                assert header == previous_header
                assert reused == {'entry', 'literals', 'Left', 'Main'}, reused
                print(f'PASS callback target edit, reused={sorted(reused)}')
            previous, previous_header = current, header

        swapped = MAIN.replace('import Left alias L\nimport Right alias R\n',
                               'import Right alias R\nimport Left alias L\n')
        (sources / 'Main.sirius').write_text(swapped, encoding='utf-8')
        current, reused, result, header = build(incremental, previous, 2)
        assert header == previous_header
        assert result == (0, b'saved!\nsaved\nsaved\n11\n', b'Sirius ARC audit: clean exit\n')
        assert reused == {'entry', 'dispatch', 'literals', 'Left', 'Main', 'Right'}, reused
        (sources / 'Main.sirius').write_text(MAIN, encoding='utf-8')
        print('PASS dispatcher reuse across import reorder')

        # Native C retains the previous graph-wide visibility of these helpers.
        (sources / 'Right.sirius').write_text(rewrap_right(True, native=True), encoding='utf-8')
        current, _, result, header = build(incremental, {}, 4)
        _, _, clean_result, clean_header = build(clean, {}, 4)
        assert header == clean_header
        assert result == clean_result == (0, b'saved!\nsaved\nsaved\n1\nalpha\n20\n',
                                           b'Sirius ARC audit: clean exit\n')
        assert not re.search(rb'^static inline [^\n]*\brewrap_\w+\(', header, re.MULTILINE)
        for name in ('entry', 'Right'):
            assert len(re.findall(rb'^static inline [^\n]*\brewrap_\w+\(', current[name][2], re.MULTILINE)) == 3, name
        for name in ('dispatch', 'literals', 'Left', 'Main'):
            assert not re.search(rb'^static inline [^\n]*\brewrap_\w+\(', current[name][2], re.MULTILINE), name
        assert current['entry'][2].index(b'rewrap_') < current['entry'][2].index(b'graph-wide native visibility')
        native_entry = current['entry'][2]
        native_offset = native_entry.index(b'graph-wide native visibility')
        for helper in (b'store_dict', b'store_array', b'store_managed_array', b'store_string',
                       b'array_index', b'managed_array_index'):
            definitions = list(re.finditer(rb'^static inline (?:void|int64_t) ' + helper + rb'\(',
                                           native_entry, re.MULTILINE))
            assert len(definitions) == 1 and definitions[0].start() < native_offset, helper
        assert native_entry.index(b'store_string(') < native_offset
        assert b'signed_value(' in header
        helpers = re.findall(rb'^static inline [^\n]*\b(rewrap_\w+)\(', native_entry, re.MULTILINE)
        assert len(helpers) == len(set(helpers)) == 3

        # The nested conversion introduces three dependent rewrap helpers.
        # Its layouts already exist in both builds, so it only changes Right.
        previous = {}
        for convert in (False, True):
            (sources / 'Right.sirius').write_text(rewrap_right(convert), encoding='utf-8')
            current, reused, result, header = build(incremental, previous, 4)
            _, _, clean_result, clean_header = build(clean, {}, 4)
            assert header == clean_header
            assert result == clean_result == (0, b'saved!\nsaved\nsaved\n1\nalpha\n20\n',
                                               b'Sirius ARC audit: clean exit\n')
            for name in ('entry', 'dispatch', 'literals', 'Left', 'Main', 'Right'):
                code = current[name][2].decode()
                definitions = re.findall(r'^static inline [^\n]*\b(rewrap_\w+)\(', code, re.MULTILINE)
                assert len(definitions) == len(set(definitions)), (name, definitions)
                assert len(definitions) == (3 if convert and name == 'Right' else 0), (name, definitions)
            assert b'static inline' not in b'\n'.join(
                line for line in header.splitlines() if b' rewrap_' in line)
            if previous:
                assert header == previous_header
                assert reused == {'entry', 'dispatch', 'literals', 'Left', 'Main'}, reused
                print(f'PASS nested rewrap edit, reused={sorted(reused)}')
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

        # Source filenames are derived from owners, not graph load order.
        (sources / 'Left.sirius').write_text('''rec Label(text: string)
export def label() -> string
\tlet item = Label("saved")
\treturn item.text
''', encoding='utf-8')
        (sources / 'Right.sirius').write_text(
            'rec Private(value: i64, flag: bool)\n' + floating_right(True).replace(
                '\treturn 20\n', '\tlet item = Private(20, true)\n\treturn item.value\n'), encoding='utf-8')
        main_with_layout = MAIN.replace('def main() -> i64\n',
                                        'rec Entry(flag: bool, value: i64)\ndef main() -> i64\n\tlet entry = Entry(true, 0)\n')
        swapped = main_with_layout.replace('import Left alias L\nimport Right alias R\n',
                               'import Right alias R\nimport Left alias L\n')
        names = None
        previous = {}
        for source_text in (main_with_layout, swapped):
            (sources / 'Main.sirius').write_text(source_text, encoding='utf-8')
            current, reused, result, _ = build(incremental, previous, 2)
            assert result == (0, b'saved!\nsaved\nsaved\n5\n20\n', b'Sirius ARC audit: clean exit\n')
            actual = {name: current[name][1] for name in ('Left', 'Main', 'Right')}
            if names is not None:
                assert actual == names, (actual, names)
                assert {'Left', 'Main', 'Right'} <= reused, reused
            names = actual
            previous = current
        print('PASS stable module filenames across import reorder')

        # Exercise the persistent native object cache and its published input
        # manifest, rather than only the controlled in-process comparison.
        (sources / 'Main.sirius').write_text(MAIN, encoding='utf-8')
        (sources / 'Left.sirius').write_text(LEFT, encoding='utf-8')
        generated = incremental / 'generated.c'
        for value in (20, 21):
            (sources / 'Right.sirius').write_text(right(value), encoding='utf-8')
            run_command([compiler, '--split-modules', '--static-literals', '--loan-audit',
                         '--compile-modules', sources, 'Main', generated], capture_output=True, check=True, timeout=90)
            objects, reused = cache.split_module_objects(generated, extra_flags=flags)
            record = json.loads(Path(str(generated) + '.objects.json').read_text(encoding='utf-8'))
            assert record['version'] == 1 and {unit['name'] for unit in record['units']} == set(objects)
            assert all(unit['files'] and unit['preprocessed_sha256'] for unit in record['units'])
            if value == 20:
                assert not reused, reused
            else:
                assert {'entry', 'dispatch', 'literals', 'module:Left', 'module:Main'} <= reused, reused
                assert 'module:Right' not in reused
            binary = executable_path(incremental / 'cached-program')
            run_command([cc, *objects.values(), runtime, *link_flags(cc), '-o', binary],
                        capture_output=True, check=True, timeout=90)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1',
                                         'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1',
                                         'SIRIUS_ARC_AUDIT_REPORT': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                0, f'saved!\nsaved\nsaved\n{value}\n'.encode(), b'Sirius ARC audit: clean exit\n')
        print('PASS persistent split object cache and manifest')

        # A native include belongs to the entry unit. Even a byte-only header
        # edit invalidates its object while unrelated module objects stay hot.
        (sources / 'Right.sirius').write_text('''inline C """#include "cache_config.h"
static int64_t cached_value(void) { return CACHE_VALUE; }"""
extern C def cached_value() -> i64
export def value() -> i64
\treturn cached_value()
''', encoding='utf-8')
        config = incremental / 'cache_config.h'
        config.write_text('#define CACHE_VALUE 20\n/* first */\n', encoding='utf-8')
        run_command([compiler, '--split-modules', '--static-literals', '--loan-audit',
                     '--compile-modules', sources, 'Main', generated], capture_output=True, check=True, timeout=90)
        _, _ = cache.split_module_objects(generated, extra_flags=flags)
        config.write_text('#define CACHE_VALUE 20\n/* second */\n', encoding='utf-8')
        objects, reused = cache.split_module_objects(generated, extra_flags=flags)
        assert 'entry' not in reused and set(objects) - {'entry'} <= reused, reused
        record = json.loads(Path(str(generated) + '.objects.json').read_text(encoding='utf-8'))
        entry = next(unit for unit in record['units'] if unit['name'] == 'entry')
        assert str(config.resolve()) in {path for path, _ in entry['files']}, entry
        print('PASS included-header cache invalidation')

        (sources / 'Right.sirius').write_text(right(20), encoding='utf-8')
        cli_binary = executable_path(root / 'cli-program')
        cli = [sys.executable, ROOT / 'tools/build_modules.py', '--compiler', compiler,
               '--compiler-inputs-complete',
               '--work-dir', root / 'cli-work', '--static-literals', '--loan-audit',
               sources, 'Main', cli_binary]
        untrusted_cli = [arg for arg in cli if arg != '--compiler-inputs-complete']
        for _ in range(2):
            assert b'generated whole-graph C' in run_command(untrusted_cli, capture_output=True, check=True, timeout=600).stdout
        first = run_command(cli, capture_output=True, check=True, timeout=600)
        second = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused 6 of 6 native objects; generated whole-graph C' in first.stdout, first.stdout
        assert b'reused 6 of 6 native objects; reused whole-graph C' in second.stdout, second.stdout
        assert b'generated whole-graph C' in run_command(untrusted_cli, capture_output=True, check=True, timeout=600).stdout
        assert b'generated whole-graph C' in run_command(cli, capture_output=True, check=True, timeout=600).stdout
        assert b'reused whole-graph C' in run_command(cli, capture_output=True, check=True, timeout=600).stdout

        compiler_input = root / 'compiler-input'
        compiler_input.write_bytes(b'first')
        tracked_cli = [*cli[:2], '--compiler-input', compiler_input, *cli[2:]]
        alias_cli = [*cli[:2], '--compiler-input', cli_binary, *cli[2:]]
        assert b'compiler input aliases a build output' in run_command(alias_cli, capture_output=True, timeout=600).stderr
        assert b'generated whole-graph C' in run_command(tracked_cli, capture_output=True, check=True, timeout=600).stdout
        assert b'reused whole-graph C' in run_command(tracked_cli, capture_output=True, check=True, timeout=600).stdout
        compiler_input.write_bytes(b'second')
        assert b'generated whole-graph C' in run_command(tracked_cli, capture_output=True, check=True, timeout=600).stdout
        assert b'reused whole-graph C' in run_command(tracked_cli, capture_output=True, check=True, timeout=600).stdout
        assert b'generated whole-graph C' in run_command([*tracked_cli, '--no-emission-cache'], capture_output=True, check=True, timeout=600).stdout
        assert b'generated whole-graph C' in run_command([*tracked_cli, '--no-emission-cache'], capture_output=True, check=True, timeout=600).stdout
        saved = {path: path.read_bytes() for path in [cli_binary, *(root / 'cli-work').glob('generated.c*')]}
        execute = subprocess.run

        def change_compiler_input(command, **kwargs):
            result = execute(command, **kwargs)
            if '--record-module-sources' in command:
                compiler_input.write_bytes(b'changed during emission')
            return result

        with patch.object(sys, 'argv', list(map(str, [*tracked_cli[1:], '--no-emission-cache']))), patch('build_support.subprocess.run', change_compiler_input):
            try:
                build_modules()
            except RuntimeError as error:
                assert 'Compiler or compiler input changed during split emission' in str(error), error
            else:
                raise AssertionError('Changed compiler input unexpectedly published')
        assert all(path.read_bytes() == prior for path, prior in saved.items())
        assert b'generated whole-graph C' in run_command(tracked_cli, capture_output=True, check=True, timeout=600).stdout
        compiler_input.unlink()
        assert run_command(tracked_cli, capture_output=True, timeout=600).returncode != 0
        run_command(cli, capture_output=True, check=True, timeout=600)
        print('PASS declared compiler inputs invalidate emission and cache bypass regenerates')

        # Edit a dependency after the compiler has read it but before the
        # builder publishes anything. Use the actual compiler and no timing
        # assumptions. The old cache used to record the newer source bytes.
        cli_work = root / 'cli-work'
        cli_generated = cli_work / 'generated.c'
        saved = {path: path.read_bytes() for path in [cli_binary, *cli_work.glob('generated.c*')]}
        right_file = sources / 'Right.sirius'
        right_file.write_bytes(right(30).encode())
        execute = subprocess.run

        def edit_after_compile(command, **kwargs):
            result = execute(command, **kwargs)
            if '--record-module-sources' in command:
                right_file.write_bytes(('# éditée\n' + right(31)).replace('\n', '\r\n').encode())
            return result

        with patch.object(sys, 'argv', list(map(str, cli[1:]))), patch('build_support.subprocess.run', edit_after_compile):
            try:
                build_modules()
            except RuntimeError as error:
                assert 'Source changed during split emission:' in str(error), error
                assert str(right_file) in str(error), error
            else:
                raise AssertionError('Changed source unexpectedly published')
        assert all(path.read_bytes() == prior for path, prior in saved.items())
        assert not list(cli_work.glob('.sirius-emission-*'))
        assert not Path(str(cli_generated) + '.module-sources').exists()
        retry = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'generated whole-graph C' in retry.stdout, retry.stdout
        result = run_command([cli_binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, b'saved!\nsaved\nsaved\n31\n', b'')
        repeat = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused whole-graph C' in repeat.stdout, repeat.stdout
        right_file.write_bytes(right(20).encode())
        print('PASS source edit during split emission preserves previous outputs and rebuilds on retry')

        # The complete environment and working directory affect emission reuse,
        # including variables that previously were intentionally excluded.
        alternate_env = dict(os.environ, CODEX_TOOL_CALL_ID='sirius-context-test')
        env_build = run_command(cli, env=alternate_env, capture_output=True, check=True, timeout=600)
        assert b'generated whole-graph C' in env_build.stdout, env_build.stdout
        env_repeat = run_command(cli, env=alternate_env, capture_output=True, check=True, timeout=600)
        assert b'reused whole-graph C' in env_repeat.stdout, env_repeat.stdout
        cwd_build = run_command(cli, env=alternate_env, cwd=root, capture_output=True, check=True, timeout=600)
        assert b'generated whole-graph C' in cwd_build.stdout, cwd_build.stdout
        cwd_repeat = run_command(cli, env=alternate_env, cwd=root, capture_output=True, check=True, timeout=600)
        assert b'reused whole-graph C' in cwd_repeat.stdout, cwd_repeat.stdout
        run_command(cli, capture_output=True, check=True, timeout=600)
        plan = json.loads((root / 'cli-work/generated.c.objects.json').read_text(encoding='utf-8'))
        right_source = Path(next(unit['source'] for unit in plan['units'] if unit['name'] == 'module:Right'))
        metadata_paths = [Path(str(path) + '.literal-meta') for path in
                          (cli_generated, Path(str(cli_generated) + '.literals.c'), right_source)]
        for metadata in metadata_paths:
            expected_metadata = metadata.read_bytes()
            for missing in (False, True):
                if missing:
                    metadata.unlink()
                else:
                    metadata.write_bytes(expected_metadata + b'corrupt')
                rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
                assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
                assert metadata.read_bytes() == expected_metadata
            alias = run_command([*cli[:-1], metadata], capture_output=True, timeout=600)
            assert alias.returncode != 0 and b'output aliases' in alias.stderr, alias.stderr
            assert metadata.read_bytes() == expected_metadata
        function_paths = [Path(str(path) + '.function-meta') for path in (cli_generated, right_source)]
        for metadata in function_paths:
            expected_metadata = metadata.read_bytes()
            for missing in (False, True):
                if missing:
                    metadata.unlink()
                else:
                    metadata.write_bytes(expected_metadata + b'corrupt')
                rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
                assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
                assert metadata.read_bytes() == expected_metadata
            alias = run_command([*cli[:-1], metadata], capture_output=True, timeout=600)
            assert alias.returncode != 0 and b'output aliases' in alias.stderr, alias.stderr
            assert metadata.read_bytes() == expected_metadata
        dispatch_paths = [Path(str(path) + '.dispatch-meta') for path in
                          (cli_generated, Path(str(cli_generated) + '.dispatch.c'), right_source)]
        for metadata in dispatch_paths:
            expected_metadata = metadata.read_bytes()
            for missing in (False, True):
                if missing:
                    metadata.unlink()
                else:
                    metadata.write_bytes(expected_metadata + b'corrupt')
                rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
                assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
                assert metadata.read_bytes() == expected_metadata
            alias = run_command([*cli[:-1], metadata], capture_output=True, timeout=600)
            assert alias.returncode != 0 and b'output aliases' in alias.stderr, alias.stderr
        build_paths = [Path(str(path) + '.build-meta') for path in
                       (cli_generated, Path(str(cli_generated) + '.shared.h'),
                        Path(str(cli_generated) + '.dispatch.c'), Path(str(cli_generated) + '.literals.c'), right_source)]
        for metadata in build_paths:
            expected_metadata = metadata.read_bytes()
            for missing in (False, True):
                if missing:
                    metadata.unlink()
                else:
                    metadata.write_bytes(expected_metadata + b'corrupt')
                rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
                assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
                assert metadata.read_bytes() == expected_metadata
            alias = run_command([*cli[:-1], metadata], capture_output=True, timeout=600)
            assert alias.returncode != 0 and b'output aliases' in alias.stderr, alias.stderr
        # A corrupt sidecar with a matching cache record reaches the link gate;
        # the previous executable and object plan must survive every rejection.
        emission_record = Path(str(cli_generated) + '.emission.json')
        saved_record = emission_record.read_bytes()
        saved_binary = cli_binary.read_bytes()
        object_plan = Path(str(cli_generated) + '.objects.json')
        saved_plan = object_plan.read_bytes()
        for metadata in build_paths:
            original = metadata.read_bytes()
            for content in (b'invalid', original.replace(b'static=1', b'static=0'),
                            original.replace(b'loan=1', b'loan=0')):
                assert content != original
                metadata.write_bytes(content)
                record = json.loads(saved_record)
                record['units'][str(metadata)] = hashlib.sha256(content).hexdigest()
                emission_record.write_text(json.dumps(record), encoding='utf-8')
                rejected = run_command(cli, capture_output=True, timeout=600)
                assert rejected.returncode != 0 and b'incompatible or invalid build metadata' in rejected.stderr, rejected.stderr
                assert cli_binary.read_bytes() == saved_binary and object_plan.read_bytes() == saved_plan
            metadata.write_bytes(original)
            emission_record.write_bytes(saved_record)
        for metadata, content, diagnostic in (
                (dispatch_paths[0], b'invalid', b'invalid dispatch or function metadata'),
                (dispatch_paths[1], b'sirius-dispatch-unit-v1\n1:01:01:01:0!', b'invalid dispatcher metadata')):
            original = metadata.read_bytes()
            metadata.write_bytes(content)
            record = json.loads(saved_record)
            record['units'][str(metadata)] = hashlib.sha256(content).hexdigest()
            emission_record.write_text(json.dumps(record), encoding='utf-8')
            rejected = run_command(cli, capture_output=True, timeout=600)
            assert rejected.returncode != 0 and diagnostic in rejected.stderr, rejected.stderr
            assert cli_binary.read_bytes() == saved_binary and object_plan.read_bytes() == saved_plan
            metadata.write_bytes(original)
            emission_record.write_bytes(saved_record)
        # A matching cache digest must not let invalid or conflicting function
        # facts reach the native linker or replace the previous executable.
        entry_facts = function_paths[0].read_bytes()
        right_facts = function_paths[1].read_bytes()
        for metadata, content, diagnostic in (
                (function_paths[0], b'invalid', b'unsupported function metadata version'),
                (function_paths[0], right_facts, b'duplicate function definition'),
                (function_paths[1], entry_facts, b'missing function definition')):
            original = metadata.read_bytes()
            metadata.write_bytes(content)
            record = json.loads(saved_record)
            record['units'][str(metadata)] = hashlib.sha256(content).hexdigest()
            emission_record.write_text(json.dumps(record), encoding='utf-8')
            rejected = run_command(cli, capture_output=True, timeout=600)
            assert rejected.returncode != 0 and diagnostic in rejected.stderr, rejected.stderr
            assert cli_binary.read_bytes() == saved_binary and object_plan.read_bytes() == saved_plan
            metadata.write_bytes(original)
            emission_record.write_bytes(saved_record)
        assert function_paths[0].read_bytes() == entry_facts
        pool_data = metadata_paths[1].read_bytes()
        invalid_identity = pool_data.replace(b'saved', b'savex')
        assert invalid_identity != pool_data
        for metadata, content, diagnostic in (
                (metadata_paths[0], b'invalid', b'unsupported literal metadata version'),
                (metadata_paths[1], b'sirius-literal-unit-v1\n!', b'missing static literal definition'),
                (metadata_paths[0], pool_data, b'duplicate static literal definition'),
                (metadata_paths[1], invalid_identity, b'invalid static literal identity')):
            original = metadata.read_bytes()
            metadata.write_bytes(content)
            record = json.loads(saved_record)
            record['units'][str(metadata)] = hashlib.sha256(content).hexdigest()
            emission_record.write_text(json.dumps(record), encoding='utf-8')
            rejected = run_command(cli, capture_output=True, timeout=600)
            assert rejected.returncode != 0 and diagnostic in rejected.stderr, rejected.stderr
            assert cli_binary.read_bytes() == saved_binary and object_plan.read_bytes() == saved_plan
            metadata.write_bytes(original)
            emission_record.write_bytes(saved_record)
        # Older emission records have no metadata entries and must be refreshed.
        old_record = json.loads(emission_record.read_text(encoding='utf-8'))
        old_record['units'] = {name: value for name, value in old_record['units'].items()
                               if not name.endswith('.literal-meta')}
        emission_record.write_text(json.dumps(old_record), encoding='utf-8')
        rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
        # Empty literal units are also required when static literals are disabled.
        dynamic_cli = [arg for arg in cli if arg != '--static-literals']
        run_command(dynamic_cli, capture_output=True, check=True, timeout=600)
        empty_metadata = metadata_paths[0].read_bytes()
        metadata_paths[0].unlink()
        rebuilt = run_command(dynamic_cli, capture_output=True, check=True, timeout=600)
        assert b'generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
        assert metadata_paths[0].read_bytes() == empty_metadata
        run_command(cli, capture_output=True, check=True, timeout=600)
        right_object = Path(next(unit['object'] for unit in plan['units'] if unit['name'] == 'module:Right'))
        right_object.write_bytes(b'corrupted cached object')
        repaired = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused 5 of 6 native objects; reused whole-graph C' in repaired.stdout, repaired.stdout
        assert right_object.read_bytes() != b'corrupted cached object'
        Path(str(right_object) + '.sha256').unlink()
        repaired = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused 5 of 6 native objects; reused whole-graph C' in repaired.stdout, repaired.stdout
        result = run_command([cli_binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, b'saved!\nsaved\nsaved\n20\n', b'')
        altered = Path(next(unit['source'] for unit in plan['units'] if unit['name'] == 'module:Right'))
        altered.write_bytes(altered.read_bytes() + b'\n/* changed output */\n')
        rebuilt = run_command(cli, capture_output=True, check=True, timeout=600)
        assert b'reused 6 of 6 native objects; generated whole-graph C' in rebuilt.stdout, rebuilt.stdout
        result = run_command([cli_binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, b'saved!\nsaved\nsaved\n20\n', b'')
        (sources / 'Main.sirius').write_text(
            MAIN.replace('import Right alias R\n', '').replace('print(R.value())', 'print(20)'), encoding='utf-8')
        run_command(cli, capture_output=True, check=True, timeout=600)
        record_path = root / 'cli-work/generated.c.objects.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert 'module:Right' not in {unit['name'] for unit in record['units']}
        result = run_command([cli_binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
            0, b'saved!\nsaved\nsaved\n20\n', b'')
        old_binary, old_record = cli_binary.read_bytes(), record_path.read_bytes()
        (sources / 'Main.sirius').write_text('invalid source\n', encoding='utf-8')
        failed = run_command(cli, capture_output=True, timeout=600)
        assert failed.returncode != 0 and cli_binary.read_bytes() == old_binary and record_path.read_bytes() == old_record
        print('PASS cached module build command')


if __name__ == '__main__':
    main()
