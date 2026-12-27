#!/usr/bin/env python3
"""Stable declaration, specialization, callback and outlined-helper symbols."""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from emitted_c_patterns import FUNCTION, FUNCTION_SYMBOL, MAIN, check_function_ids
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS, MODULES
from test_support import run_command

LIBRARY = '''export rec Row(mass: Array[i64], label: string)
inline C """static int64_t native_bump(int64_t x) { return x + 1; }"""
extern C def native_bump(x: i64) -> i64
export def id(x)
	return x
export def first(a, b)
	return a
export def typed[T](x: i64) -> i64
	return len(Array[T]()) + x
export def bump(x: i64) -> i64
	return native_bump(x)
export def double(x: i64) -> i64
	return x * 2
export def choose(flag: bool) -> Fn[i64, i64]
	if flag
		return bump
	return double
export def apply(f: Fn[i64, i64], x: i64) -> i64
	return f(x)
export def compose(f: Fn[i64, i64], g: Fn[i64, i64], x: i64) -> i64
	return f(g(x))
export def work(p: Row) -> Row
	var q = p
	q.mass = q.mass * 2 + 1
	return q
export def again(p: Row) -> Row
	var q = p
	q.mass = q.mass * 3 + 2
	return q
export def exercise() -> i64
	let before = Row([1, 2], "saved")
	let after = work(id(before))
	if after.mass != [3, 5] or before.mass != [1, 2] or after.label != id("saved")
		return 1
	if again(before).mass != [5, 8] or before.mass != [1, 2]
		return 2
	if first(10, "x") != 10 or first("x", 10) != "x"
		return 3
	if typed[i64](10) != 10 or typed[string](10) != 10
		return 7
	if apply(bump, 10) != 11 or apply(double, 10) != 20
		return 4
	if compose(bump, double, 10) != 21 or compose(double, bump, 10) != 22
		return 5
	if map_intrinsic(bump, [1, 2]) != [2, 3]
		return 6
	let dynamic = choose(false)
	let dynamic2 = choose(true)
	if dynamic(7) != 14 or dynamic2(7) != 8
		return 8
	print("stable")
	return 0
'''
NOISE = '''import Lib alias L
export rec Extra(flag: Optional[bool], counts: Array[i64])
export def bump(x: i64) -> i64
	return x + 3
export def unrelated() -> i64
	let value = L.id(Extra(bool?(true), [1]))
	return L.compose(bump, L.bump, L.typed[Extra](len(value.counts)))
'''
MAIN_SOURCE = '''def main() -> i64
	return L.exercise()
'''
HELPER = re.compile(r'\b(?:s_map_' + FUNCTION_SYMBOL + r'|s_ffi_' + FUNCTION_SYMBOL + r'_\d+)\b')
DISPATCH = re.compile(r'case UINT64_C\((\d+)\): return (' + FUNCTION_SYMBOL + r')\(')


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtimes = {flags: cache.runtime(flags) for flags in ((), ARC_FLAGS)}
    with tempfile.TemporaryDirectory(prefix='sirius-function-symbols-') as td:
        root = Path(td)
        generated = root / 'generated.c'
        binary = executable_path(root / 'native')

        def native(expected):
            for flags, runtime in runtimes.items():
                compile_c(cache.cc, generated, binary, runtime, extra_flags=flags)
                with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                    result = run_command([binary], capture_output=True, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (flags, result)

        for module in MODULES:
            shutil.copyfile(module, root / module.name)
        shutil.copyfile(DRIVERS / 'function_symbols.sirius', root / 'Main.sirius')
        run_command([compiler, '--compile-modules', root, 'Main', generated], capture_output=True, check=True, timeout=180)
        native(b'')
        (root / 'Lib.sirius').write_text(LIBRARY, encoding='utf-8')
        (root / 'Noise.sirius').write_text(NOISE, encoding='utf-8')
        (root / 'Other.sirius').write_text('export rec Extra(count: Optional[i64])\nexport def bump(x: i64) -> i64\n\treturn x + 4\n', encoding='utf-8')
        # Noise schedules new generic/callback instances before Main; Other
        # also changes ordinary function IDs and exercises defining ownership.
        imports = ('import Lib alias L\n',
                   'import Other alias O\nimport Noise alias N\nimport Lib alias L\n',
                   'import Lib alias L\nimport Noise alias N\nimport Other alias O\n')
        baseline = None
        baseline_dispatch = None
        for policy in ('--compile-modules', '--compile-modules-reuse-slots', '--compile-modules-conservative-ownership'):
            previous = None
            for header in imports:
                (root / 'Main.sirius').write_text(header + MAIN_SOURCE, encoding='utf-8')
                result = run_command([compiler, policy, root, 'Main', generated], capture_output=True, timeout=90)
                assert result.returncode == 0, (policy, header, result)
                code = generated.read_text(encoding='utf-8')
                definitions = list(FUNCTION.finditer(code))
                check_function_ids(code, definitions, MAIN.search(code))
                names = {m[1] for m in definitions} | set(HELPER.findall(code))
                dispatch = {symbol: handle for handle, symbol in DISPATCH.findall(code)}
                assert len(dispatch) >= 2, dispatch
                for handle in dispatch.values():
                    assert re.search(r'= UINT64_C\(' + handle + r'\);', code), handle
                assert not re.search(r'\b(?:f\d+|s_map_\d+|s_ffi_\d+_\d+)\(', code)
                assert any(n.startswith('s_map_') for n in names)
                assert any(n.startswith('s_ffi_') for n in names)
                # Six generic instances, four callback clones and two pairs
                # of outlined helpers must supplement the source declarations.
                assert len(definitions) >= 23, len(definitions)
                if baseline is None:
                    assert len(definitions) == 24, len(definitions)
                    baseline = names
                    baseline_dispatch = dispatch
                assert baseline <= names, (policy, header, baseline - names)
                assert baseline_dispatch.items() <= dispatch.items(), (policy, header, baseline_dispatch, dispatch)
                if previous is not None:
                    assert previous != code, 'fixture did not perturb numbering'
                previous = code
                native(b'stable\n')
    print('PASS stable function symbols: declarations, generics, callbacks, regions, map/FFI, invalid identities; native and ARC')


if __name__ == '__main__':
    main()
