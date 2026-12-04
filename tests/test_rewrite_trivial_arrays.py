#!/usr/bin/env python3
"""Trivial generic array callbacks, CoW snapshots and recursive managed values."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, RUNTIME, RUNTIME_C, compile_rewrite_c


CASES = [
    ('''rec P(x: i64, flag: bool)
rec Outer(p: P)
def main() -> i64
	var a = [Outer(P(1, true)), Outer(P(2, false))]
	let old = a
	a[!0] = a[!1]
	a = a.append(Outer(P(3, true)))
	print(old[!0].p.x)
	print(a[!0].p.x)
	print(a[!-1].p.flag)
	return 0
''', b'1\n2\ntrue\n', False, None),
    ('''rec P(x: i64)
rec Q(flag: bool)
let U = P | Q
def main() -> i64
	let a = [P(7)]
	var b: Array[U] = a
	let old = b
	b[!0] = U.Q(Q(true))
	print(U.index(old[!0]))
	print(U.index(b[!0]))
	print(a[!0].x)
	return 0
''', b'0\n1\n7\n', False, False),
    ('''def main() -> i64
	var a = Array[Optional[i64]]()
	a = a.append(i64?(7))
	let old = a
	a[!0] = i64?()
	print(old[!0]!)
	print(a[!0] or 0)
	return 0
''', b'7\n0\n', False, None),
    ('''enum Color
	Red
	Blue
def main() -> i64
	var a = [Color.Red()]
	let old = a
	a[!0] = Color.Blue()
	print(Color.index(old[!0]))
	print(Color.index(a[!0]))
	return 0
''', b'0\n1\n', False, None),
    ('''rec Leaf(text: string)
rec Outer(leaf: Optional[Leaf])
def main() -> i64
	var a = [Outer(Leaf?(Leaf("old")))]
	let old = a
	a[!0] = Outer(Leaf?(Leaf("new")))
	print((old[!0].leaf!).text)
	print((a[!0].leaf!).text)
	return 0
''', b'old\nnew\n', True, None),
    ('''rec P(x: i64)
rec Q(text: string)
let U = P | Q
def main() -> i64
	let a = [P(7)]
	var b: Array[U] = a
	b[!0] = U.Q(Q("old"))
	let old = b
	b[!0] = U.Q(Q("new"))
	match old[!0]
		P(n)
			print(n)
		Q(s)
			print(s)
	print(U.index(b[!0]))
	return 0
''', b'old\n1\n', False, True),
]


def main():
    cc = require_cc()
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        audit = root / 'audit.o'
        execute([cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME),
                 '-c', str(RUNTIME_C), '-o', str(audit)])
        source, generated = root / 'test.sirius', root / 'test.c'
        binary = executable_path(root / 'test')
        for i, (program, expected, managed, rewrap_managed) in enumerate(CASES):
            source.write_text(program, encoding='utf-8')
            for flags in (['--conservative-ownership'], [], ['--scope-drops']):
                execute([str(compiler), *flags, str(source), str(generated)])
                c = generated.read_text(encoding='utf-8')
                # Both ordinary and consuming construction must use the correct callbacks.
                makes = [line for line in c.splitlines()
                         if 's_array_make(' in line or 's_array_make_take(' in line]
                assert makes, (i, flags)
                for line in makes:
                    assert ('copy_item_' in line) == managed, (i, line)
                    assert ('NULL, NULL)' in line) != managed, (i, line)
                if rewrap_managed is not None:
                    news = [line for line in c.splitlines() if 's_array_new(' in line]
                    assert len(news) == 1, (i, news)
                    assert ('copy_item_' in news[0]) == rewrap_managed, (i, news)
                    assert ('NULL, NULL)' in news[0]) != rewrap_managed, (i, news)
                compile_rewrite_c(cc, generated, binary, audit)
                result = subprocess.run([str(binary)], capture_output=True, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (i, flags, result)
        print(f'PASS {len(CASES)} trivial/managed array cases in all three modes (ARC audited)')


if __name__ == '__main__':
    main()
