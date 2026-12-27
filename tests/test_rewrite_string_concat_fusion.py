#!/usr/bin/env python3
"""Concat tree fusion, evaluation order, byte behavior and allocation counts."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import ownership_policies, require_assertions, build_runtime
require_assertions()
from benchmark_ownership import parse_profile
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, compile_rewrite_c
from test_rewrite_early_drops import run


def main():
    policies = ownership_policies('default', 'reuse-slots', 'conservative', 'scope-drops')
    cc = require_cc()
    compiler = BuildCache(cc).rewrite_driver(
        'restart-compiler', ENTRY, extra_modules=MODULES)
    expected = ('a\nb\nc\nabc\nd\ne\nf\ndef\ng\nh\ng:h:7\né\0z\nsss\ns\n'
                'xa0a1a2\nx\n<yes>\nno\n<no!?>\nab\n').encode('utf-8')
    with tempfile.TemporaryDirectory(prefix='rewrite-concat-fusion-') as td:
        root = Path(td)
        generated, runtime, src = (root / x for x in ('program.c', 'profile.o', 'compare.sirius'))
        binary = executable_path(root / 'program')
        build_runtime(cc, runtime, '-DSIRIUS_ARC_AUDIT', '-DSIRIUS_OWNERSHIP_PROFILE')
        for mode in policies:
            run([compiler, *mode, DRIVERS / 'string_concat_fusion.sirius', generated])
            code = generated.read_text(encoding='utf-8')
            assert 's_string_concat_many(4,' in code and 's_string_concat_many(3,' in code, mode
            assert 's_string_concat(' in code, mode  # two operands still use the binary helper
            compile_rewrite_c(cc, generated, binary, runtime)
            result = run([binary])
            assert normalize_newlines(result.stdout) == expected, (mode, result)
            parse_profile(result.stderr)  # includes complete allocation/ownership balance checks
            # Same leaves and result; explicit intermediate bindings prevent fusion.
            counts = []
            for body in ('\tlet ab = a + b\n\tlet abc = ab + c\n\treturn abc + d\n',
                         '\treturn a + b + c + d\n'):
                src.write_text('def chain(a: string, b: string, c: string, d: string) -> string\n'
                               + body + '\ndef main() -> i64\n\tprint(chain("a", "b", "c", "d"))\n\treturn 0\n',
                               encoding='utf-8')
                run([compiler, *mode, src, generated])
                code = generated.read_text(encoding='utf-8')
                if not counts:
                    assert 's_string_concat_many(' not in code, mode
                else:
                    assert 's_string_concat_many(4,' in code, mode
                    assert 's_string_concat(' not in code, mode
                compile_rewrite_c(cc, generated, binary, runtime)
                result = run([binary])
                assert normalize_newlines(result.stdout) == b'abcd\n', result
                counts.append(parse_profile(result.stderr))
            before, after = counts
            assert (before['string_new'], after['string_new']) == (7, 5), (mode, counts)
            assert before['alloc_calls'] - after['alloc_calls'] == 2, (mode, counts)
            assert all(before[k] == after[k] for k in before if not k.startswith('string_') and k != 'alloc_calls'), counts
        # A long left-associated tree is flattened without compiler recursion.
        src.write_text('def main() -> i64\n\tprint(' + ' + '.join(['"x"'] * 130) + ')\n\treturn 0\n', encoding='utf-8')
        run([compiler, '--reuse-slots', src, generated])
        assert re.search(r's_string_concat_many\(130,', generated.read_text(encoding='utf-8'))
        compile_rewrite_c(cc, generated, binary, runtime)
        result = run([binary])
        assert normalize_newlines(result.stdout) == b'x' * 130 + b'\n', result
        assert parse_profile(result.stderr)['string_new'] == 131
        print('PASS concat trees: evaluation order, lazy defaults, interpolation, UTF-8/NUL, aliasing, loops, long chains, selected modes and allocation balance')


if __name__ == '__main__':
    main()
