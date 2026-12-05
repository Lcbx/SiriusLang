#!/usr/bin/env python3
"""Exact ARC reconciliation from generated physical frames and heap cells."""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_support import run_list
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from test_rewrite_arc_edges import SOURCE

# Leave inline owning values live across another generated call, even when
# their managed children also appear in heap cells. Borrowed projections and
# repeated aliases are covered by the existing focused ownership fixtures.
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

# Corrupt the actual generated root range registration to reject a
# silently missing or duplicated descriptor. Both faults leave the ARC
# retain/release ledger and the program's physical ownership unchanged.
ROOT_RANGE = re.compile(r'const S_ArcAuditRootRange audit_ranges\[\] = \{(\{[^{}]+\})([^\n]*)\};')
FRAME_ENTER = re.compile(r's_arc_audit_frame_enter\(&audit_frame, audit_ranges, (\d+)\);')


def corrupt_root(code, duplicate):
    # The final generated function is main for this specific fixture.
    matches = list(ROOT_RANGE.finditer(code))
    assert matches
    ranges = matches[-1]
    enter = FRAME_ENTER.search(code, ranges.end())
    assert enter
    count = int(enter[1])
    if duplicate:
        code = code[:enter.start(1)] + str(count + 1) + code[enter.end(1):]
        code = code[:ranges.end(1)] + ', ' + ranges[1] + code[ranges.end(1):]
    else:
        code = code[:enter.start(1)] + '0' + code[enter.end(1):]
    return code


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    modes = ([], ['--conservative-ownership'], ['--scope-drops'], ['--reuse-slots'],
             ['--combined-drops'], ['--combined-reuse'])
    with tempfile.TemporaryDirectory(prefix='sirius-arc-roots-') as td:
        root = Path(td)
        source, inline = root / 'source.sirius', root / 'inline.sirius'
        generated, binary = root / 'generated.c', executable_path(root / 'program')
        source.write_text(SOURCE, encoding='utf-8')
        inline.write_text(INLINE_SOURCE, encoding='utf-8')
        fixtures = ((source, b'3\n5\n'), (inline, b'1\nhello\nhello\n'),
                    (DRIVERS / 'call_take.sirius', b'129\n129\n130\n260\n134\n'),
                    (DRIVERS / 'multi_take.sirius', b'129\n129\n129\n130\n130\n'),
                    (DRIVERS / 'borrows_cfg.sirius', b'5120\n2\n3\n23\n22\n22\n86\n'),
                    (DRIVERS / 'scope_drops.sirius', b'11\n22\n11\n22\n11\n22\n8\nleft\n8\n6\n9\n1\n1\n2\n'),
                    (DRIVERS / 'edge_drops.sirius', b'1\n1\n2\n2\n1\n1\n10\n10\n20\n9\n2\n7\n2\n1\n2\n42\n'))
        for fixture, expected in fixtures:
            for flags in modes:
                run_list([compiler, *flags, fixture, generated], check=True)
                compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
                with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1',
                                              'SIRIUS_ARC_AUDIT_ROOT_REPORT': '1',
                                              'SIRIUS_ARC_AUDIT_EDGE_INTERVAL': '1',
                                              'SIRIUS_ARC_AUDIT_EDGE_REPORT': '1'}):
                    result = run_list([binary])
                assert (result.returncode, normalize_newlines(result.stdout)) == (0, expected), (fixture, flags, result)
                roots = re.search(rb'(\d+) exact root checkpoints', result.stderr)
                edges = re.search(rb'(\d+) edge checkpoints', result.stderr)
                assert roots and edges and int(roots[1]) > 0 and roots[1] == edges[1], result
            print(f'PASS exact ARC roots at every function boundary: {fixture.name}, all six emission modes', flush=True)
        run_list([compiler, '--conservative-ownership', inline, generated], check=True)
        code = generated.read_text(encoding='utf-8')
        for duplicate in (False, True):
            generated.write_text(corrupt_root(code, duplicate), encoding='utf-8')
            compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1'}):
                result = run_list([binary])
            assert result.returncode == 86 and b'heap root/child credit mismatch' in result.stderr, (duplicate, result)
            # Credit-only auditing cannot see these corrupted descriptors.
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '0'}):
                result = run_list([binary])
            assert (result.returncode, normalize_newlines(result.stdout)) == (0, fixtures[1][1]), result
        print('PASS missing and duplicate generated root ranges rejected only by exact scanning')
        # An audited runtime alone is not sufficient: the generated C must
        # participate. Do not silently accept a request for zero exact checks.
        generated.write_text(code, encoding='utf-8')
        compile_c(cache.cc, generated, binary, runtime)
        with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1'}):
            result = run_list([binary])
        assert result.returncode == 86 and b'no exact root checkpoints' in result.stderr, result
        print('PASS exact audit rejects runtime-only instrumentation')


if __name__ == '__main__':
    main()
