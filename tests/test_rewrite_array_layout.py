#!/usr/bin/env python3
"""Mixed array ABIs, callbacks and CoW across all native ownership policies."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c
from test_support import ownership_policies, build_runtime, run_command


PROGRAM = '''enum Tag
\tFirst
\tSecond
rec Plain(x: i64, flag: bool)
rec Managed(text: string, values: Array[i64])
let Choice = Plain | Managed
rec State(ints: Array[i64], flags: Array[bool], tags: Array[Tag], plain: Array[Plain], items: Array[Managed], nested: Array[Array[i64]], opts: Array[Optional[string]])
def make() -> State
\treturn State([-7, 8], [true, false], [Tag.First()], [Plain(3, true)], [Managed("old", [9])], [[4]], [string?()])
def main() -> i64
\tvar state = make()
\tlet saved = state
\tstate.ints[!-1] = -12
\tstate.ints = state.ints.append(5)
\tstate.flags[!0] = false
\tstate.flags = state.flags.append(true)
\tstate.tags[!0] = Tag.Second()
\tstate.plain[!0] = Plain(6, false)
\tstate.items[!0] = Managed("new", [10])
\tstate.items = state.items.append(Managed("tail", [11]))
\tstate.nested[!0][!0] = 13
\tstate.opts[!0] = string?("present")
\tprint(saved == make())
\tprint(state != saved)
\tprint(saved.ints[?-1] or 0)
\tprint(state.ints[!1])
\tprint(state.ints[!-1])
\tprint(saved.flags[!0])
\tprint(state.flags[?0] or true)
\tprint(state.flags[?-1] or false)
\tprint(state.flags[?20] or true)
\tprint(Tag.index(state.tags[!0]))
\tprint(state.plain[!0].x)
\tprint(saved.items[!0].text)
\tprint(state.items[?-1]!.text)
\tprint(state.nested[!0][!0])
\tprint(saved.nested[!0][!0])
\tprint((saved.opts[?0]! or "empty"))
\tprint(state.opts[!0]!)
\tlet converted: Array[Choice] = state.items
\tprint(Choice.index(converted[!0]))
\tprint(len(converted))
\tlet no_items = Array[Managed]()
\tprint(len(no_items))
\tprint((no_items[?0] or Managed("miss", [])).text)
\treturn 0
'''
EXPECTED = b'true\ntrue\n8\n-12\n5\ntrue\nfalse\ntrue\ntrue\n1\n6\nold\ntail\n13\n4\nempty\npresent\n1\n2\n0\nmiss\n'


def main():
    policies = ownership_policies()
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        audit = root / 'audit.o'
        build_runtime(cc, audit, '-DSIRIUS_ARC_AUDIT')
        source, generated = root / 'layout.sirius', root / 'layout.c'
        binary = executable_path(root / 'layout')
        source.write_text(PROGRAM, encoding='utf-8')
        for flags in policies:
            run_command([str(compiler), *flags, str(source), str(generated)], check=True, capture_output=True, timeout=120)
            code = generated.read_text(encoding='utf-8')
            # Packed i64 cells use their own ABI. Generic trivial and managed
            # cells must not be confused just because their handle type agrees.
            assert 's_array_i64_make(' in code, flags
            assert re.search(r's_array_make(?:_take)?\([^\n]*sizeof\(bool \), NULL, NULL\)', code), flags
            assert re.search(r's_array_make(?:_take)?\([^\n]*sizeof\(Rst1_\d+_\d+_\d+_\d+ \), NULL, NULL\)', code), flags
            assert re.search(r's_array_make(?:_take)?\([^\n]*sizeof\(Rst1_\d+_\d+_\d+_\d+ \), copy_item_st1_\d+_\d+_\d+_\d+, drop_item_st1_\d+_\d+_\d+_\d+\)', code), flags
            assert re.search(r's_array_new\(sizeof\(Ust1_\d+_\d+_\d+_\d+ \), copy_item_st1_\d+_\d+_\d+_\d+, drop_item_st1_\d+_\d+_\d+_\d+\)', code), flags
            assert 'bool array_item = ' in code, flags
            compile_rewrite_c(cc, generated, binary, audit)
            result = run_command([str(binary)], capture_output=True, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, EXPECTED, b''), (flags, result)
        print('PASS mixed array layouts: selected modes, checked/optional access, rewrap, field updates and ARC snapshots')


if __name__ == '__main__':
    main()
