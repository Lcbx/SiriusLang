#!/usr/bin/env python3
"""Exact ARC ownership checks at function and prepared MIR boundaries."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import ownership_policies, run_list
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from test_arc_edges import SOURCE

# Leave inline owning values live across another generated call, even when
# their managed children also appear in heap cells.
INLINE_SOURCE = '''rec Pair(first: string, second: string)
rec Empty(value: i64)
let Choice = Empty | Pair
rec Box(value: Optional[Choice])
def observe(box: Box) -> i64
\treturn Choice.index(box.value!)
def main() -> i64
\tlet text = "hello"
\tlet pair = Pair(text, text)
\tlet choice: Choice = pair
\tlet box = Box(Choice?(choice))
\tprint(observe(box))
\tprint(pair.first)
\tprint(pair.second)
\treturn 0
'''

# Transitive loans cross both branches; the old snapshot must survive a
# consuming writeback on one path. Scope exits include continue, break and
# return. The final nested result transfers managed fields to the caller.
COMBINED = '''rec Leaf(values: Array[i64], label: string)
rec Tree(leaf: Leaf)
def observe(tree: Tree, flag: bool) -> i64
\tlet leaf = tree.leaf
\tlet values = leaf.values
\tlet label = leaf.label
\tif flag
\t\treturn len(values)
\treturn len(label)
def transform(tree: Tree, stop: bool) -> Tree
\tvar result = tree
\tfor i in 0..4
\t\tlet leaf = result.leaf
\t\tlet view = leaf.values
\t\tif i == 1
\t\t\tcontinue
\t\tif stop and i == 3
\t\t\tbreak
\t\tresult.leaf.values = result.leaf.values.append(i)
\t\tprint(len(view))
\t\tprint(observe(result, i % 2 == 0))
\treturn result
def main() -> i64
\tlet original = Tree(Leaf([7], "old"))
\tlet changed = transform(original, true)
\tprint(len(original.leaf.values))
\tprint(len(changed.leaf.values))
\tlet longer = transform(changed, false)
\tprint(len(changed.leaf.values))
\tprint(len(longer.leaf.values))
\treturn 0
'''


# Exercise every retain/release helper family in the same inline record,
# including trivial nested records and a CoW clone of the outer array.
MIXED_FIELDS = '''rec Empty()
rec Plain(count: i64, flag: bool)
rec Leaf(text: string)
let Choice = Empty | Leaf
rec Mixed(number: i64, flag: bool, label: string, ints: Array[i64], texts: Array[string], lookup: Dict[string,string], inner: Leaf, optional: Optional[string], choice: Choice, plain: Plain)
def main() -> i64
\tlet label = "old"
\tlet leaf = Leaf(label)
\tlet choice: Choice = leaf
\tlet value = Mixed(7, true, label, [1], [label], Dict[string,string]().insert(label, label), leaf, string?(label), choice, Plain(9, false))
\tvar values = [value]
\tlet old = values
\tvalues = values.append(value)
\tvalues[!0].label = "new"
\tvalues[!0].ints = values[!0].ints.append(2)
\tvalues[!0].texts = values[!0].texts.append("new")
\tvalues[!0].lookup = values[!0].lookup.insert("new", "new")
\tprint(old[!0].label)
\tprint(len(old[!0].ints))
\tprint(len(old[!0].texts))
\tprint(len(old[!0].lookup))
\tprint(old[!0].inner.text)
\tprint(old[!0].optional or "absent")
\tprint(old[!0].plain.count)
\tprint(values[!0].label)
\tprint(len(values[!0].ints))
\tprint(len(values[!0].texts))
\tprint(len(values[!0].lookup))
\treturn 0
'''


def run_audit(binary, interval, *, roots=0):
    with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_MIR_INTERVAL': str(interval),
                                'SIRIUS_ARC_AUDIT_MIR_REPORT': '1',
                                'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': str(roots),
                                'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '0'}):
        return run_list([binary])


def count(result):
    match = re.search(rb'(\d+) MIR root checkpoints', result.stderr)
    assert match, result
    return int(match[1])


def corrupt_root(code, duplicate):
    # Corrupt the actual generated ranges without changing physical ownership.
    pattern = re.compile(r'const S_ArcAuditRootRange audit_ranges\[\] = \{(\{[^{}]+\})([^\n]*)\};')
    matches = list(pattern.finditer(code))
    assert matches
    ranges = matches[-1]  # main is the final generated function for this fixture
    enter = re.compile(r's_arc_audit_frame_enter\(&audit_frame, audit_ranges, (\d+)\);').search(code, ranges.end())
    assert enter
    if duplicate:
        code = code[:enter.start(1)] + str(int(enter[1]) + 1) + code[enter.end(1):]
        code = code[:ranges.end(1)] + ', ' + ranges[1] + code[ranges.end(1):]
    else:
        code = code[:enter.start(1)] + '0' + code[enter.end(1):]
    return code


def main(*, shared=False):
    policies = ownership_policies()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    with tempfile.TemporaryDirectory(prefix='sirius-arc-mir-') as td:
        root = Path(td)
        generated, binary = root / 'generated.c', executable_path(root / 'program')
        source, inline, combined, mixed = (root / name for name in ('source.sirius', 'inline.sirius', 'combined.sirius', 'mixed.sirius'))
        for path, text in ((source, SOURCE), (inline, INLINE_SOURCE), (combined, COMBINED), (mixed, MIXED_FIELDS)):
            path.write_text(text, encoding='utf-8')
        inline_expected = b'1\nhello\nhello\n'
        # Explicit groups keep the two processes balanced and ensure the
        # root and MIR checks for each shared fixture use one compilation.
        shared_fixtures = ((source, b'3\n5\n'), (inline, inline_expected),
                           (DRIVERS / 'call_take.sirius', b'129\n129\n130\n260\n134\n'),
                           (DRIVERS / 'multi_take.sirius', b'129\n129\n129\n130\n130\n'),
                           (DRIVERS / 'borrows_cfg.sirius', b'5120\n2\n3\n23\n22\n22\n86\n'),
                           (DRIVERS / 'scope_drops.sirius', b'11\n22\n11\n22\n11\n22\n8\nleft\n8\n6\n9\n1\n1\n2\n'),
                           (DRIVERS / 'edge_drops.sirius', b'1\n1\n2\n2\n1\n1\n10\n10\n20\n9\n2\n7\n2\n1\n2\n42\n'))
        mir_fixtures = ((combined, b'1\n2\n2\n3\n1\n3\n3\n4\n4\n5\n5\n3\n3\n6\n'),
                        (mixed, b'old\n1\n1\n1\nold\nold\n9\nnew\n2\n2\n2\n'),
                        (DRIVERS / 'borrowed_slots.sirius', b'24\n72\n126\n23\n'),
                        (DRIVERS / 'field_take.sirius', b'PASS field replacement takes\n'),
                        (DRIVERS / 'collection_extract_take.sirius', b'PASS collection extract takes\n'),
                        (DRIVERS / 'collection_update_take.sirius', b'PASS collection update takes\n'))
        for fixture, expected in shared_fixtures if shared else mir_fixtures:
            for flags in policies:
                run_list([compiler, *flags, fixture, generated], check=True)
                compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
                if shared:
                    with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1',
                                                  'SIRIUS_ARC_AUDIT_ROOT_REPORT': '1',
                                                  'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '1',
                                                  'SIRIUS_ARC_AUDIT_EDGE_REPORT': '1'}):
                        boundary = run_list([binary])
                    assert (boundary.returncode, normalize_newlines(boundary.stdout)) == (0, expected), (fixture, flags, boundary)
                    roots = re.search(rb'(\d+) exact root checkpoints', boundary.stderr)
                    edges = re.search(rb'(\d+) edge checkpoints', boundary.stderr)
                    assert roots and edges and int(roots[1]) > 0 and roots[1] == edges[1], boundary
                result = run_audit(binary, 1)
                assert (result.returncode, normalize_newlines(result.stdout)) == (0, expected), (fixture, flags, result)
                total = count(result)
                assert total > 1, result
                # The first instruction is always checked, followed by every Nth.
                sampled = run_audit(binary, 7, roots=11)
                assert (sampled.returncode, normalize_newlines(sampled.stdout)) == (0, expected), (fixture, flags, sampled)
                assert count(sampled) == (total - 1) // 7 + 1, sampled
            print(f'PASS every MIR instruction and sampling: {fixture.name}, selected modes', flush=True)
            if shared:
                print(f'PASS exact ARC roots at every function boundary: {fixture.name}, selected modes', flush=True)

        if shared:
            # Missing or duplicated root descriptors leave the credit ledger and
            # physical ownership unchanged, but exact reconciliation must reject them.
            run_list([compiler, '--conservative-ownership', inline, generated], check=True)
            code = generated.read_text(encoding='utf-8')
            for duplicate in (False, True):
                generated.write_text(corrupt_root(code, duplicate), encoding='utf-8')
                compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
                with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1'}):
                    result = run_list([binary])
                assert result.returncode == 86 and b'heap root/child credit mismatch' in result.stderr, (duplicate, result)
                with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '0'}):
                    result = run_list([binary])
                assert (result.returncode, normalize_newlines(result.stdout)) == (0, inline_expected), result
            print('PASS missing and duplicate generated root ranges rejected only by exact scanning')
            generated.write_text(code, encoding='utf-8')
            compile_c(cache.cc, generated, binary, runtime)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1'}):
                result = run_list([binary])
            assert result.returncode == 86 and b'no exact root checkpoints' in result.stderr, result
            print('PASS exact audit rejects runtime-only instrumentation')
            return

        # Exercise the linked-module CLI with a managed cross-module call,
        # also verifying that fresh-output enforcement handles both modes.
        modules = root / 'modules'
        modules.mkdir()
        (modules / 'Lib.sirius').write_text(
            'export def read(values: Array[string]) -> i64\n'
            '\tlet copy = values\n\treturn len(copy)\n', encoding='utf-8')
        entry = modules / 'Main.sirius'
        entry.write_text('import Lib alias L\ndef main() -> i64\n'
                         '\tif true\n\t\tlet values = ["a", "b"]\n'
                         '\t\tprint(L.read(values))\n\treturn 0\n', encoding='utf-8')
        for flag in ('--compile-modules-combined-drops', '--compile-modules-combined-reuse'):
            run_list([compiler, flag, modules, 'Main', generated], check=True)
            compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
            result = run_audit(binary, 1, roots=1)
            assert (result.returncode, normalize_newlines(result.stdout)) == (0, b'2\n'), (flag, result)
            assert count(result) > 1, result
        entry.write_text('def main() -> i64\n\tif true\n\t\tlet values = ["a"]\n'
                         '\treturn len(values)\n', encoding='utf-8')
        for flag in ('--compile-modules-combined-drops', '--compile-modules-combined-reuse'):
            result = run_list([compiler, flag, modules, 'Main', generated])
            assert result.returncode == 1 and b'ERROR' in result.stderr and not generated.exists(), (flag, result)
        print('PASS linked combined modes, exhaustive audit and invalid escaped binding', flush=True)

        # An extra retain/release pair changes neither final credits nor
        # function-boundary counts. At an intermediate stable instruction
        # boundary, however, the extra credit has no physical owner.
        fault = root / 'fault.sirius'
        fault.write_text('def main() -> i64\n\tlet text = "audit"\n\tprint(text)\n\treturn 0\n', encoding='utf-8')
        run_list([compiler, '--conservative-ownership', fault, generated], check=True)
        code = generated.read_text(encoding='utf-8')
        match = re.search(r'store_string\(&([a-zA-Z_]+\[\d+\]), s_string_from_bytes\([^\n]+\);\ngoto L(\d+);\n(S_MIR_LABEL\(\2\);)', code)
        assert match, code
        cell, label, check = match.groups()
        function = re.findall(r'S_MIR_FUNCTION\((\d+)\)', code[:match.start()])[-1]
        # Expand the label macro at just this site to insert a fault after
        # the jump target but before the exact check.
        bad = code[:match.start(3)] + f'L{label}:;\ns_string_retain({cell});\ns_arc_audit_mir_checkpoint(s_mir_function_id, {label});\ns_string_release({cell});' + code[match.end(3):]
        generated.write_text(bad, encoding='utf-8')
        compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
        boundary = run_audit(binary, 0, roots=1)
        assert (boundary.returncode, normalize_newlines(boundary.stdout), count(boundary)) == (0, b'audit\n', 0), boundary
        exact = run_audit(binary, 1)
        assert exact.returncode == 86 and b'heap root/child credit mismatch' in exact.stderr, exact
        assert f'at f{function} L{label} (prepared MIR)'.encode() in exact.stderr, exact
        print('PASS transient extra credit invisible at function boundaries, detected at MIR label', flush=True)
        # Bypass both credit hooks entirely. Shadow credits and owning roots
        # agree, but the physical count is temporarily wrong. Restore it
        # before any normal release so transition-only checks cannot see it.
        for change, restore, actual in (('++', '--', 2), ('--', '++', 0)):
            bad = code[:match.start(3)] + (
                f'L{label}:;\n{change}{cell}->refcount;\n'
                f's_arc_audit_mir_checkpoint(s_mir_function_id, {label});\n'
                f'{restore}{cell}->refcount;') + code[match.end(3):]
            generated.write_text(bad, encoding='utf-8')
            compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
            boundary = run_audit(binary, 0, roots=1)
            assert (boundary.returncode, normalize_newlines(boundary.stdout)) == (0, b'audit\n'), boundary
            exact = run_audit(binary, 1)
            assert exact.returncode == 86 and b'physical refcount mismatch' in exact.stderr, exact
            assert f'physical refcount {actual}, shadow credits 1'.encode() in exact.stderr, exact
            assert f'at f{function} L{label} (prepared MIR)'.encode() in exact.stderr, exact
        print('PASS transient physical refcount corruption with unchanged shadow credits', flush=True)
        generated.write_text(code, encoding='utf-8')
        compile_c(cache.cc, generated, binary, runtime)
        result = run_audit(binary, 1)
        assert result.returncode == 86 and b'no MIR root checkpoints' in result.stderr, result
        print('PASS MIR audit rejects runtime-only instrumentation', flush=True)


if __name__ == '__main__':
    main()
