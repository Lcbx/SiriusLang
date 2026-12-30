#!/usr/bin/env python3
"""Separately compiled native dispatch for scalar and managed function values."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, C_FLAGS, BuildCache, compiler_override, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import RUNTIME
from test_support import run_command
from test_managed_function_values import FUNCTIONS as MANAGED_FUNCTIONS, BODY as MANAGED_BODY, EXPECTED as MANAGED_EXPECTED
from test_aggregate_rewrap import VALID as REWRAP_CASES, sirius as rewrap_source
from check_rewrite_loan_operands import check as check_loans

LIBRARY = '''export rec Box(text: string, values: Array[i64])
inline C """static void s_register_link_literals(void) { }
static int64_t native_identity(int64_t x) { s_register_link_literals(); return x; }"""
extern C def native_identity(x: i64) -> i64
export def keep(box: Box) -> Box
\treturn box
export def change(box: Box) -> Box
\tvar result = box
\tresult.text = box.text + "!"
\tresult.values = box.values.append(native_identity(7))
\treturn result
export def choose(flag: bool) -> Fn[Box, Box]
\tif flag
\t\treturn keep
\treturn change
export def apply(f: Fn[Box, Box], value: Box) -> Box
\treturn f(value)
'''
BODY = '''def main() -> i64
\tlet original = L.Box("saved", [1, 2])
\tlet f = L.choose(false)
\tlet changed = L.apply(f, original)
\tlet g = L.choose(true)
\tlet kept = g(original)
\tprint(changed.text)
\tprint(len(changed.values))
\tprint(kept.text)
\tprint(len(original.values))
\treturn 0
'''


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-split-dispatch-') as td:
        root = Path(td) / 'directory with spaces'
        root.mkdir()
        generated = root / 'generated.c'
        shared = root / 'generated.c.shared.h'
        dispatcher = root / 'generated.c.dispatch.c'
        literals = root / 'generated.c.literals.c'
        body_obj, dispatch_obj = root / 'body.o', root / 'dispatch.o'
        binary = executable_path(root / 'program')
        (root / 'Lib.sirius').write_text(LIBRARY, encoding='utf-8')
        (root / 'Noise.sirius').write_text('export def extra(x: i64) -> i64\n\treturn x + 1\n', encoding='utf-8')
        def build_and_run(flags, expected, options=()):
            common = [cc, *C_FLAGS, *flags, *options, '-I', str(RUNTIME), '-I', str(ROOT / 'tools')]
            for source_file, target in ((generated, body_obj), (dispatcher, dispatch_obj)):
                run_command([*common, '-c', source_file, '-o', target], capture_output=True, check=True, timeout=90)
            run_command([cc, *options, body_obj, dispatch_obj, cache.runtime(flags), *link_flags(cc), '-o', binary],
                        capture_output=True, check=True, timeout=90)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result

        baseline = None
        missing_dispatch_checked = False
        for header in ('import Lib alias L\n', 'import Noise alias N\nimport Lib alias L\n'):
            (root / 'Main.sirius').write_text(header + BODY, encoding='utf-8')
            for mode in ('--compile-modules', '--compile-modules-reuse-slots'):
                for audit in (False, True):
                    args = [compiler, '--split-dispatch', '--static-literals',
                            *(['--loan-audit'] if audit else []), mode, root, 'Main', generated]
                    run_command(args, capture_output=True, check=True, timeout=90)
                    code = dispatcher.read_text(encoding='utf-8')
                    dispatch = dict(re.findall(r'case UINT64_C\((\d+)\):.*?\b(sf1_\d+_\d+_\d+_\d+)\(', code))
                    assert len(dispatch) >= 2, dispatch
                    if baseline is None:
                        baseline = dispatch
                    assert baseline.items() <= dispatch.items(), (baseline, dispatch)
                    flags = ('-DSIRIUS_STATIC_STRINGS', *ARC_FLAGS) if audit else ('-DSIRIUS_STATIC_STRINGS',)
                    build_and_run(flags, b'saved!\n3\nsaved\n2\n')
                    if not missing_dispatch_checked:
                        missing = run_command([cc, body_obj, cache.runtime(flags), *link_flags(cc), '-o', binary],
                                              capture_output=True, timeout=90)
                        assert missing.returncode != 0 and b's_invoke_' in missing.stderr, missing
                        missing_dispatch_checked = True
        # A missing switch case can still link; it must trap at invocation.
        source = root / 'missing-case.sirius'
        source.write_text('''def twice(x: i64) -> i64
\treturn x * 2
def plus(x: i64) -> i64
\treturn x + 1
def choose(flag: bool) -> Fn[i64, i64]
\tif flag
\t\treturn twice
\treturn plus
def main() -> i64
\tlet f = choose(false)
\tprint(f(7))
\treturn 0
''', encoding='utf-8')
        run_command([compiler, '--split-dispatch', source, generated], capture_output=True, check=True, timeout=90)
        build_and_run((), b'8\n')
        code = dispatcher.read_text(encoding='utf-8')
        damaged, removed = re.subn(r'^case UINT64_C\(\d+\): return sf1_\d+_\d+_\d+_\d+\([^\n]*\);\n',
                                   '', code, flags=re.MULTILINE)
        assert removed == 2, code
        dispatcher.write_text(damaged, encoding='utf-8')
        run_command([cc, *C_FLAGS, '-I', str(RUNTIME), '-I', str(ROOT / 'tools'), '-c', dispatcher, '-o', dispatch_obj],
                    capture_output=True, check=True, timeout=90)
        run_command([cc, body_obj, dispatch_obj, cache.runtime(()), *link_flags(cc), '-o', binary],
                    capture_output=True, check=True, timeout=90)
        result = run_command([binary], capture_output=True, timeout=30)
        assert result.returncode != 0 and b'invalid function value' in result.stderr, result
        source = root / 'single.sirius'
        source.write_text(MANAGED_FUNCTIONS + MANAGED_BODY, encoding='utf-8')
        plain = ''
        for audit in (False, True):
            run_command([compiler, '--split-dispatch', *(['--loan-audit'] if audit else []), source, generated],
                        capture_output=True, check=True, timeout=90)
            code = shared.read_text(encoding='utf-8') + generated.read_text(encoding='utf-8')
            if audit:
                assert check_loans(plain, code)['borrowed_reads'] > 0
            else:
                plain = code
            build_and_run(ARC_FLAGS, MANAGED_EXPECTED)
        source.write_text('def main() -> i64\n\tprint(42)\n\treturn 0\n', encoding='utf-8')
        run_command([compiler, '--split-dispatch', source, generated], capture_output=True, check=True, timeout=90)
        build_and_run((), b'42\n')
        relocated = root / 'relocated files'
        relocated.mkdir()
        old_generated, old_dispatcher = generated, dispatcher
        for path in (generated, dispatcher, shared):
            shutil.copyfile(path, relocated / path.name)
        generated, dispatcher = relocated / generated.name, relocated / dispatcher.name
        build_and_run((), b'42\n')
        generated, dispatcher = old_generated, old_dispatcher
        bad_source = root / 'invalid.sirius'
        bad_source.write_text('def main() -> i64\n\treturn missing_name\n', encoding='utf-8')
        bad_output = root / 'invalid.c'
        result = subprocess.run([compiler, '--split-dispatch', bad_source, bad_output], capture_output=True, timeout=90)
        assert result.returncode != 0, result
        assert all(not p.exists() for p in (bad_output, Path(str(bad_output) + '.shared.h'),
                                            Path(str(bad_output) + '.dispatch.c')))
        invalid_name = root / 'invalid?.c'
        result = subprocess.run([compiler, '--split-dispatch', source, invalid_name], capture_output=True, timeout=90)
        assert result.returncode == 2 and b'invalid split output path' in result.stderr, result
        if os.name != 'nt':
            invalid_name = root / 'invalid\\name.c'
            result = subprocess.run([compiler, '--split-dispatch', source, invalid_name], capture_output=True, timeout=90)
            assert result.returncode == 2 and b'invalid split output path' in result.stderr, result
        source.write_text('''def add(x: f64) -> f64
\treturn x + 1.0
def twice(x: f64) -> f64
\treturn x * 2.0
def choose(flag: bool) -> Fn[f64, f64]
\tif flag
\t\treturn twice
\treturn add
def main() -> i64
\tlet f = choose(false)
\tprint(f(2.5))
\tlet values = fma([2.0], 3.0, 1.0)
\tprint(values[!0])
\treturn 0
''', encoding='utf-8')
        run_command([compiler, '--split-dispatch', source, generated], capture_output=True, check=True, timeout=90)
        build_and_run((), b'3.5\n7\n')
        # A native pragma used to pack only the body unit's generated types,
        # including loan-audit structs. Compare the actual layouts across
        # units and exercise an aggregate passed through dynamic dispatch.
        source.write_text('''inline C """
#pragma pack(1)
extern size_t split_body_layout_size(void);
extern size_t split_dispatch_layout_size(void);
static int64_t layouts_match(void) {
    return split_body_layout_size() == split_dispatch_layout_size();
}
"""
extern C def layouts_match() -> i64
rec Packet(flag: bool, value: i64)
def identity(p: Packet) -> Packet
\treturn p
def change(p: Packet) -> Packet
\treturn Packet(p.flag, p.value + 1)
def choose(flag: bool) -> Fn[Packet, Packet]
\tif flag
\t\treturn identity
\treturn change
def main() -> i64
\tif layouts_match() != 1
\t\treturn 1
\tlet f = choose(false)
\tlet result = f(Packet(true, 41))
\tprint(result.value)
\treturn 0
''', encoding='utf-8')
        for audit in (False, True):
            run_command([compiler, '--split-dispatch', *(['--loan-audit'] if audit else []), source, generated],
                        capture_output=True, check=True, timeout=90)
            code = shared.read_text(encoding='utf-8')
            record = re.search(r'typedef struct \{\nbool f0;\nuint64_t f1;\n\} (Rst1_\d+_\d+_\d+_\d+);', code)
            assert record, 'missing packet layout'
            with generated.open('a', encoding='utf-8') as output:
                output.write(f'\nsize_t split_body_layout_size(void) {{ return sizeof({record[1]}); }}\n')
            with dispatcher.open('a', encoding='utf-8') as output:
                output.write(f'\nsize_t split_dispatch_layout_size(void) {{ return sizeof({record[1]}); }}\n')
            flags = ARC_FLAGS if audit else ()
            build_and_run(flags, b'42\n')
            if 'gcc' in Path(cc).name.lower():
                build_and_run(flags, b'42\n', ('-flto', '-Werror=lto-type-mismatch'))
        source.write_text('inline C """#pragma pack(1)"""\n' + MANAGED_FUNCTIONS + MANAGED_BODY, encoding='utf-8')
        run_command([compiler, '--split-dispatch', '--loan-audit', source, generated],
                    capture_output=True, check=True, timeout=90)
        build_and_run(ARC_FLAGS, MANAGED_EXPECTED)
        # Split the same graph by owner. Its native block and foreign wrapper
        # remain together, while managed functions cross module boundaries.
        (root / 'Math.sirius').write_text('''export def plus(x: f64) -> f64
\treturn x + 1.0
export def calculate() -> f64
\tlet mapped = map_intrinsic(plus, [1.0, 2.0])
\tlet fused = fma(mapped, 2.0, 1.0) + 1.0
\treturn fused[!1]
export def extra_float() -> f64
\tlet result = fma([1.0], 1.0, 0.0)
\treturn result[!0]
def even(n: i64) -> i64
\tif n == 0
\t\treturn 1
\treturn odd(n - 1)
def odd(n: i64) -> i64
\tif n == 0
\t\treturn 0
\treturn even(n - 1)
export def parity(n: i64) -> i64
\treturn even(n)
''', encoding='utf-8')
        (root / 'NativeDecl.sirius').write_text(
            'import Lib alias L\ninline C """/* second native block */\n'
            'static int64_t chain_native(int64_t x) { return native_identity(x) + 1; }"""\n'
            'export extern C def native_identity(x: i64) -> i64\n'
            'export extern C def chain_native(x: i64) -> i64\n', encoding='utf-8')
        native_helper = ('static int64_t native_identity(int64_t x) { (void)&s_array_f64_fma; '
                         '(void)&store_dict; (void)&store_array; (void)&array_index; '
                         '(void)&store_managed_array; (void)&managed_array_index; (void)&store_string; '
                         's_register_link_literals(); return x; }')
        split_library = LIBRARY.replace('static int64_t native_identity(int64_t x) { s_register_link_literals(); return x; }',
                                        '/* first native block */\n' + native_helper)
        (root / 'Lib.sirius').write_text(split_library + '\nexport def saved() -> string\n\treturn "saved"\n', encoding='utf-8')
        body = BODY.replace('\treturn 0\n', '\tprint(M.calculate())\n\tprint(M.parity(5))\n\tlet mapped = map_intrinsic(M.plus, [5.0])\n\tprint(mapped[!0])\n\tprint(N.native_identity(4))\n\tprint(N.chain_native(4))\n\tprint(L.saved())\n\treturn 0\n')
        (root / 'Main.sirius').write_text(
            'import Lib alias L\nimport Math alias M\nimport NativeDecl alias N\nimport Noise alias Q\n' + body,
            encoding='utf-8')
        for static, audit, mode, reference in ((False, False, '--compile-modules', False),
                                               (False, False, '--compile-modules', True),
                                               (True, False, '--compile-modules-reuse-slots', False),
                                               (True, True, '--compile-modules', False)):
            run_command([compiler, '--split-modules', *(['--static-literals'] if static else []),
                         *(['--loan-audit'] if audit else []), mode, root, 'Main', generated],
                        capture_output=True, check=True, timeout=90)
            manifest = Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()
            entries = [line.split('\t') for line in manifest]
            assert {owner for owner, _ in entries} == {'Lib', 'Main', 'Math', 'NativeDecl', 'Noise'}, entries
            module_sources = [Path(str(generated) + suffix) for _, suffix in entries]
            assert not re.search(r'\b(sf1_\d+_\d+_\d+_\d+)\(', shared.read_text(encoding='utf-8'))
            entry_code = generated.read_text(encoding='utf-8')
            for helper in ('store_dict', 'store_array', 'array_index', 'store_managed_array',
                           'managed_array_index', 'store_string'):
                assert entry_code.index(' ' + helper + '(') < entry_code.index('/* first native block */')
                assert not re.search(r'^static inline [^\n]*\b' + helper + r'\(',
                                     shared.read_text(encoding='utf-8'), re.MULTILINE)
            assert entry_code.count('/* first native block */') == 1
            assert entry_code.count('/* second native block */') == 1
            assert entry_code.index('/* first native block */') < entry_code.index('/* second native block */')
            for unit in (dispatcher, literals, *module_sources):
                assert '/* first native block */' not in unit.read_text(encoding='utf-8')
                assert '/* second native block */' not in unit.read_text(encoding='utf-8')
            dispatch_code = dispatcher.read_text(encoding='utf-8')
            prototype_pattern = r'^(?!return\b)[A-Za-z_]\w*\s+\*?\s*(sf1_\d+_\d+_\d+_\d+)\([^;\n]*\);$'
            prototypes = re.findall(prototype_pattern, dispatch_code, re.MULTILINE)
            dispatch_bodies = re.sub(prototype_pattern, '', dispatch_code, flags=re.MULTILINE)
            calls = re.findall(r'\b(sf1_\d+_\d+_\d+_\d+)\(', dispatch_bodies)
            assert len(prototypes) == len(set(prototypes)) and set(prototypes) == set(calls), (prototypes, calls)
            for owner, unit in zip((owner for owner, _ in entries), module_sources):
                code = unit.read_text(encoding='utf-8')
                definitions = re.findall(r'^static inline [^\n]*\bs_map_(sf1_\d+_\d+_\d+_\d+)\(', code, re.MULTILINE)
                references = re.findall(r'\bs_map_(sf1_\d+_\d+_\d+_\d+)\(', code)
                assert len(definitions) == len(set(definitions)), (owner, definitions)
                assert set(definitions) == set(references), (owner, definitions, references)
                assert len(definitions) == (1 if owner in ('Math', 'Main') else 0), (owner, definitions)
                assert code.count('static inline S_Array *s_array_f64_fma(') == int(owner == 'Math'), owner
                if owner == 'Math' and not audit:
                    assert 'S_ARRAY_FUSION_KERNEL' in code and 'SIRIUS_ARRAY_UNFUSED_REFERENCE' in code
            assert generated.read_text(encoding='utf-8').count('static inline S_Array *s_array_f64_fma(') == 1
            assert 's_array_f64_fma(' not in dispatcher.read_text(encoding='utf-8')
            literal_code = literals.read_text(encoding='utf-8')
            if static:
                names = re.findall(r'^S_String (sl1_\w+) = ', literal_code, re.MULTILINE)
                assert len(names) == len(set(names)) == 2, names
                assert literal_code.count('s_string_register_literals(') == len(names)
                assert not re.search(r'^S_String sl1_\w+ = ', generated.read_text(encoding='utf-8'), re.MULTILINE)
                assert not re.search(r'extern S_String sl1_\w+', shared.read_text(encoding='utf-8'))
                for unit in (generated, dispatcher, *module_sources):
                    code = unit.read_text(encoding='utf-8')
                    declarations = re.findall(r'^extern S_String (sl1_\w+);$', code, re.MULTILINE)
                    references = re.findall(r'&(sl1_\w+)', code)
                    assert len(declarations) == len(set(declarations)), (unit, declarations)
                    assert set(declarations) == set(references), (unit, declarations, references)
            else:
                assert 's_string_register_literals(' not in literal_code
            common = [cc, *C_FLAGS, *(['-DSIRIUS_STATIC_STRINGS'] if static else []),
                      *(ARC_FLAGS if audit else ()), *(['-DSIRIUS_ARRAY_UNFUSED_REFERENCE'] if reference else []),
                      '-I', str(RUNTIME), '-I', str(ROOT / 'tools')]
            objects = []
            for index, unit in enumerate((generated, dispatcher, literals, *module_sources)):
                obj = root / f'module-test-{index}.o'
                run_command([*common, '-c', unit, '-o', obj], capture_output=True, check=True, timeout=90)
                objects.append(obj)
            runtime_flags = (*(['-DSIRIUS_STATIC_STRINGS'] if static else []), *(ARC_FLAGS if audit else ()))
            run_command([cc, *objects, cache.runtime(runtime_flags),
                         *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (
                0, b'saved!\n3\nsaved\n2\n8\n0\n6\n4\n5\nsaved\n', b''), result
            missing_literal = run_command([cc, *objects[:2], *objects[3:], cache.runtime(runtime_flags),
                                           *link_flags(cc), '-o', binary], capture_output=True, timeout=90)
            assert missing_literal.returncode != 0 and b's_ffi_register_link_literals' in missing_literal.stderr, missing_literal
            missing_index = 3 + [owner for owner, _ in entries].index('Main')
            missing_objects = objects[:missing_index] + objects[missing_index + 1:]
            missing = run_command([cc, *missing_objects, cache.runtime(()), *link_flags(cc), '-o', binary],
                                  capture_output=True, timeout=90)
            assert missing.returncode != 0, missing
        (root / 'Empty.sirius').write_text('def main() -> i64\n\treturn 0\n', encoding='utf-8')
        run_command([compiler, '--split-modules', '--static-literals', '--compile-modules', root, 'Empty', generated],
                    capture_output=True, check=True, timeout=90)
        literal_code = literals.read_text(encoding='utf-8')
        assert 's_string_register_literals(' not in literal_code
        entries = [line.split('\t') for line in Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()]
        units = [generated, dispatcher, literals, *(Path(str(generated) + suffix) for _, suffix in entries)]
        flags = ('-DSIRIUS_STATIC_STRINGS', *ARC_FLAGS)
        run_command([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-I', str(ROOT / 'tools'), *units,
                     cache.runtime(flags), *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
        result = run_command([binary], capture_output=True, timeout=30)
        assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), result
        # Exercise the per-unit type closure with nested managed layouts,
        # collection callbacks and transitive rewrap helpers.
        for name, program, expected in REWRAP_CASES:
            (root / 'Empty.sirius').write_text(rewrap_source(program), encoding='utf-8')
            run_command([compiler, '--split-modules', '--static-literals', '--compile-modules', root, 'Empty', generated],
                        capture_output=True, check=True, timeout=90)
            entries = [line.split('\t') for line in Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()]
            units = [generated, dispatcher, literals, *(Path(str(generated) + suffix) for _, suffix in entries)]
            assert not re.search(r'^typedef struct \{', shared.read_text(encoding='utf-8'), re.MULTILINE), name
            run_command([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-I', str(ROOT / 'tools'), *units,
                         cache.runtime(flags), *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
            result = run_command([binary], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (name, result)
        # Dynamic dispatch has per-unit declarations and can involve managed
        # parameters, transfer variants, aggregate returns and loan auditing.
        (root / 'Empty.sirius').write_text(MANAGED_FUNCTIONS + MANAGED_BODY, encoding='utf-8')
        run_command([compiler, '--split-modules', '--static-literals', '--loan-audit',
                     '--compile-modules', root, 'Empty', generated], capture_output=True, check=True, timeout=90)
        entries = [line.split('\t') for line in Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()]
        units = [generated, dispatcher, literals, *(Path(str(generated) + suffix) for _, suffix in entries)]
        assert 's_invoke_' not in shared.read_text(encoding='utf-8')
        run_command([cc, *C_FLAGS, *flags, '-I', str(RUNTIME), '-I', str(ROOT / 'tools'), *units,
                     cache.runtime(flags), *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
            result = run_command([binary], capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, MANAGED_EXPECTED, b''), result
        # A split-unit checkpoint identifies its stable function symbol even
        # when an ARC fault occurs between two prepared MIR instructions.
        (root / 'Empty.sirius').write_text(
            'def main() -> i64\n\tlet text = "audit"\n\tprint(text)\n\treturn 0\n', encoding='utf-8')
        run_command([compiler, '--split-modules', '--compile-modules-conservative-ownership',
                     root, 'Empty', generated], capture_output=True, check=True, timeout=90)
        entries = [line.split('\t') for line in Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()]
        units = [generated, dispatcher, literals, *(Path(str(generated) + suffix) for _, suffix in entries)]
        body = units[-1]
        code = body.read_text(encoding='utf-8')
        match = re.search(r'store_string\(&([a-zA-Z_]+\[\d+\]), s_string_from_bytes\([^\n]+\);\ngoto L(\d+);\n(S_MIR_LABEL\(\2\);)', code)
        assert match, code
        cell, label, _ = match.groups()
        function = re.findall(r'S_MIR_FUNCTION\("(sf1_\d+_\d+_\d+_\d+)"\)', code[:match.start()])[-1]
        bad = code[:match.start(3)] + (f'L{label}:;\ns_string_retain({cell});\n'
                f's_arc_audit_mir_named_checkpoint(s_mir_function_name, {label});\n'
                f's_string_release({cell});') + code[match.end(3):]
        body.write_text(bad, encoding='utf-8')
        run_command([cc, *C_FLAGS, *ARC_FLAGS, '-I', str(RUNTIME), '-I', str(ROOT / 'tools'), *units,
                     cache.runtime(ARC_FLAGS), *link_flags(cc), '-o', binary], capture_output=True, check=True, timeout=90)
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
            result = run_command([binary], capture_output=True, timeout=30)
        assert result.returncode == 86 and f'at {function} L{label} (prepared MIR)'.encode() in result.stderr, result
        invalid = run_command([compiler, '--split-modules', source, generated], capture_output=True, timeout=90)
        assert invalid.returncode == 2 and b'requires a module compilation mode' in invalid.stderr, invalid
        invalid = run_command([compiler, '--split-modules', '--escape-report', '--compile-modules',
                               root, 'Main', generated], capture_output=True, timeout=90)
        assert invalid.returncode != 0 and b'module splitting requires native split emission' in invalid.stderr, invalid
    print('PASS separately compiled dispatch, reordered modules, managed snapshots, static strings and loan audit')


if __name__ == '__main__':
    main()
