#!/usr/bin/env python3
"""Managed Fn signatures, dynamic ownership adaptation and library mapping."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_command
from test_rewrite_array_layout import POLICIES
from check_rewrite_slot_occupancy import check as check_slots
from check_rewrite_loan_operands import check as check_loans
from benchmark_rewrite_escape import parse_report, BORROWED_CALL, OWNED_CALL

FUNCTIONS = '''rec Box(items: Array[i64], label: string)
rec Wide(a: string, b: string, c: string, d: string, e: string)
rec Word(text: string)
rec Missing()
let Choice = Word | Missing

def size(a: Array[i64], b: i64, c: Array[i64]) -> Array[i64]
	return [len(a) + b + len(c)]

def grow(a: Array[i64], b: i64, c: Array[i64]) -> Array[i64]
	return a.append(b + len(c))

def choose(flag: bool) -> Fn[Array[i64], i64, Array[i64], Array[i64]]
	if flag
		return size
	return grow

def forward(f: Fn[Array[i64], i64, Array[i64], Array[i64]], a: Array[i64]) -> Array[i64]
	return f(a, 9, a)

def identity(s: string) -> string
	return s

def longer(s: string) -> string
	return s + "!"

def newbox() -> Box
	return Box([1], "new")

def label(b: Box) -> string
	return b.label

def wide(w: Wide) -> string
	return w.a + w.e

def maybe(s: string) -> Optional[string]
	return string?(s)

def dict(s: string) -> Dict[string, string]
	return Dict[string, string]().insert("key", s)

def wrap(s: string) -> Choice
	return Choice.Word(Word(s))

def rows(b: Box) -> SoA[Box]
	return SoA[Box]().append(b)

def pick(flag: bool) -> Fn[string, string]
	if flag
		return longer
	return identity

def recursive(f: Fn[string, string], s: string, n: i64) -> string
	if n == 0
		return s
	return recursive(f, f(s), n - 1)

def impure(s: string) -> string
	print(s)
	return s

def effect(s: string) -> string
	return impure(s)
'''
BODY = '''def main() -> i64
	let a = [1,2]
	let f = choose(false)
	let b = forward(f, a)
	print(len(b))
	print(b[!2])
	print(len(a))
	let g = choose(true)
	print(forward(g, a)[!0])
	let fs = [identity, longer]
	var s = "x"
	for i in 0..3
		let h = fs[!i % 2]
		s = h(s)
	print(s)
	let boxes = [newbox]
	let build = boxes[!0]
	let k = build()
	let ks = [label]
	let read = ks[!0]
	print(read(k))
	let ws = [wide]
	let w = ws[!0]
	print(w(Wide("a", "b", "c", "d", "e")))
	let opts = [maybe]
	let opt = opts[!0]
	print(opt("yes") or "no")
	let ds = [dict]
	let d = ds[!0]
	print(d("value")[!"key"])
	let us = [wrap]
	let u = us[!0]
	print(Choice.index(u("word")))
	let ss = [rows]
	let soa = ss[!0]
	print(soa(k)[!0].label)
	let ps = [pick]
	let p = ps[!0]
	let h = p(true)
	print(recursive(h, "r", 3))
	return 0
'''
EXPECTED = b'3\n11\n2\n13\nx!\nnew\nae\nyes\nvalue\n0\nnew\nr!!!\n'

LIBRARY = '''export rec Item(text: string, count: i64)
export def create(s: string) -> Item
	return Item(s, len(s))
export def text(item: Item) -> string
	return item.text
export def decorated(item: Item) -> string
	return item.text + "!"
export def choose(flag: bool) -> Fn[Item, string]
	if flag
		return decorated
	return text
export def infer(s: string)
	return s + "?"
'''
MODULE = '''import Std.Functional alias F
import Callbacks alias C

def forward[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]
	return F.map(values, callback)

def main() -> i64
	let source = ["a", "bb"]
	let items = forward(source, C.create)
	let f = C.choose(true)
	let changed = forward(items, f)
	print(changed[!1])
	print(items[!1].text)
	print(items[!1].count)
	print(F.map(source, C.infer)[!0])
	print(len(F.map(Array[string](), C.create)))
	print(source[!0])
	return 0
'''
MODULE_EXPECTED = b'bb!\nbb\n2\na?\n0\na\n'


def main():
    cc = require_cc()
    cache = BuildCache(cc)
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-managed-fn-') as td:
        root = Path(td)
        source, generated, binary = root/'Single.sirius', root/'generated.c', executable_path(root/'native')

        def emit(*args, modules=False):
            generated.unlink(missing_ok=True)
            if modules:
                policy = next((arg for arg in args if arg in {p[0] for p in POLICIES if p}), '')
                options = [arg for arg in args if arg != policy]
                command = [compiler, *options, '--compile-modules' + (policy[1:] if policy else ''), root, 'Main', generated]
            else:
                command = [compiler, *args, source, generated]
            return run_command(command, capture_output=True, timeout=90)

        def native(expected=EXPECTED, extra=(), error=None):
            flags = ARC_FLAGS + tuple(extra)
            compile_c(cc, generated, binary, cache.runtime(flags), extra_flags=flags + ('-I', str(ROOT/'tools')))
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary], capture_output=True, timeout=30)
            if error is not None:
                assert result.returncode == 87 and error in result.stderr, result
            else:
                assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), result

        source.write_text(FUNCTIONS + BODY)
        # Both inferred and all-owned conventions, dense and reused slots.
        for policy in POLICIES:
            for audit in ([], ['--loan-audit']):
                result = emit(*audit, *policy)
                assert result.returncode == 0, (policy, audit, result)
                native()
        assert emit('--reuse-slots').returncode == 0
        plain = generated.read_text()
        # The same signature has an all-borrowing and a partially consuming
        # target; the dynamic boundary must not impose either convention.
        assert 'case 0: return f0(a0, a1, a2);' in plain
        assert 'case 1: return f1(s_array_i64_retain(a0), a1, a2);' in plain
        assert emit('--loan-audit', '--reuse-slots').returncode == 0
        audited = generated.read_text()
        check_loans(plain, audited)
        assert 'caller->tokens[0], caller->tokens[1]' in audited
        assert 'forwarded[] = {caller->tokens[1]}' in audited
        if os.environ.get('SIRIUS_TEST_SANITIZERS'):
            native(extra=('-fsanitize=address,undefined', '-fno-omit-frame-pointer'))
        assert emit('--slot-audit').returncode == 0
        native()
        check_slots(generated.read_text(), plain)

        # Independent audit fault: keep both arrays live after the call so
        # neither transfers; the borrowed parameter must receive its caller token.
        # The escape report deliberately excludes SoA descriptors. This
        # smaller fixture uses only the two ordinary array targets.
        source.write_text(FUNCTIONS.split('\ndef choose', 1)[0] + '''def main() -> i64
	let fs = [size, grow]
	let f = fs[!0]
	let a = [1]
	let c = [2,3]
	print(f(a, 9, c)[!0])
	if len(a) != 1 or len(c) != 2
		return 1
	return 0
''')
        assert emit('--escape-report').returncode == 0
        _, sites = parse_report(generated.read_text())
        inputs = [site for site in sites if site.name == 'main' and site.kind == 'array-i64']
        call_flags = BORROWED_CALL | OWNED_CALL
        assert len(inputs) == 2 and all((site.flags & call_flags) == call_flags for site in inputs), inputs
        assert emit('--loan-audit').returncode == 0
        native(b'12\n')
        audited = generated.read_text()
        assert 'caller->tokens[0], caller->tokens[1]' in audited
        generated.write_text(audited.replace('caller->tokens[0], caller->tokens[1]', 'caller->tokens[1], caller->tokens[0]', 1))
        native(error=b'borrowed reference provenance changed')

        # A managed input/output can be inferred through named generic Fn
        # patterns and passed across a module boundary without an intrinsic.
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/Functional.sirius', root/'Std/Functional.sirius')
        (root/'Callbacks.sirius').write_text(LIBRARY)
        (root/'Main.sirius').write_text(MODULE)
        for policy in POLICIES:
            result = emit(*policy, '--loan-audit', modules=True)
            assert result.returncode == 0, (policy, result)
            assert 's_map_' not in generated.read_text()
            native(MODULE_EXPECTED)

        for body in ('let f = effect', 'let f: Fn[string, string] = newbox',
                     'let f = identity\n\tlet x = f(1)', 'let f = identity\n\tlet x = f()',
                     'let f = identity\n\tlet x: i64 = f("x")',
                     'let f = identity\n\tlet x = f == f',
                     'let x = map_intrinsic(["x"], identity)'):
            source.write_text(FUNCTIONS + 'def main() -> i64\n\t' + body + '\n\treturn 0\n')
            result = emit()
            assert result.returncode == 1 and not generated.exists(), (body, result)
        print('PASS managed Fn values, all six ownership policies, dynamic loan auditing and ordinary generic mapping')


if __name__ == '__main__':
    main()
