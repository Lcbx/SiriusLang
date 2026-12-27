#!/usr/bin/env python3
"""Backing provenance report, nonescaping/escaping aggregates, and measured sites."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from benchmark_escape import (RETURN, BORROWED_CALL, OWNED_CALL, UPDATE,
                                      instrument, parse_report, parse_counts, runtime_coverage)
from benchmark_computed_strings import computed_sites
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS
from test_support import ownership_modes, run_list
from test_rewrite_loan_mir import ENV, CLEAN

EXPECTED = b'5\nreturned\nnested\nelement\noptional\nvalue\nprojection\n9\nsli\n2\n3\n2\n2\n10\n3\n8\nowned\n2\n3\nsecond\n2\n'


def check_sites(sites, mode):
    groups = {}
    for site in sites:
        groups.setdefault(site.name, []).append(site)
    def named(name):
        return groups[name]
    def exact(name, kind, extent, flags, cyclic=False):
        actual = [(s.kind, s.extent, s.flags, s.cyclic) for s in named(name)]
        assert actual == [(kind, extent, flags, cyclic)], (mode, name, actual)
    exact('local_text', 'string-literal', 5, 0)
    exact('returned_text', 'string-literal', 8, RETURN)
    exact('returned_nested', 'string-literal', 6, RETURN)
    exact('returned_optional', 'string-literal', 8, RETURN)
    exact('extracted', 'string-literal', 10, RETURN)
    for name in ('returned_array', 'returned_dict', 'update_nested', 'snapshot', 'choose', 'carried'):
        assert all(s.flags & RETURN for s in named(name)), (mode, name, named(name))
    assert all(s.flags == 0 for s in named('local_nested')), named('local_nested')
    assert [(s.kind, s.flags) for s in named('fresh_slice')] == [('string-literal', 0), ('string-computed', RETURN)]
    assert any(s.flags & UPDATE for s in named('snapshot'))
    assert any(s.flags & UPDATE for s in named('returned_dict'))
    assert any(s.flags & UPDATE for s in named('update_nested'))
    exact('scratch', 'array-i64', 2, 0, True)
    assert named('carried')[1].cyclic and not named('carried')[0].cyclic
    # No actual loop in main; synthetic edge trampolines must not mark one.
    assert all(not s.cyclic for s in named('main')), named('main')
    conservative = mode in ('--scope-drops', '--conservative-ownership')
    exact('through_borrow', 'string-literal', 8, OWNED_CALL if conservative else BORROWED_CALL)
    exact('through_owned', 'string-literal', 5, RETURN | OWNED_CALL)
    exact('trivial', 'array-trivial', 2, 0)
    # The deliberately flow-insensitive analysis merges overwritten definitions.
    assert all(s.flags & RETURN for s in named('overwritten')), named('overwritten')
    exact('local_update', 'array-i64', 1, UPDATE)


def rejects(code):
    try:
        parse_report(code)
    except ValueError:
        return
    raise AssertionError('malformed report accepted')


def main():
    modes = ownership_modes()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    profile = cache.runtime(('-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK'))
    with tempfile.TemporaryDirectory(prefix='sirius-escape-') as td:
        root = Path(td)
        output, binary = root / 'generated.c', executable_path(root / 'program')
        fixture = DRIVERS / 'escape.sirius'
        def emit(source, mode='', report=True):
            args = [compiler, *(['--escape-report'] if report else []), *([mode] if mode else []), source, output]
            result = run_list(args, check=True)
            assert not result.stderr, result
            return output.read_text(encoding='utf-8')
        for mode in modes:
            annotated = emit(fixture, mode)
            plain, sites = parse_report(annotated)
            assert plain == emit(fixture, mode, False)
            check_sites(sites, mode)
            output.write_text(annotated, encoding='utf-8')
            compile_c(cache.cc, output, binary, runtime, extra_flags=ARC_FLAGS)
            result = subprocess.run([binary], capture_output=True, env=ENV, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, EXPECTED, CLEAN), result
        print('PASS escape facts, selected modes: direct/nested returns, arrays, dictionaries, unions, optionals, projections, snapshots, calls, loops and overwrites')
        # Static report and actual native site counts agree with the loop bounds.
        annotated = emit(fixture)
        measured, sites = instrument(annotated)
        output.write_text(measured, encoding='utf-8')
        compile_c(cache.cc, output, binary, profile)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert result.returncode == 0 and normalize_newlines(result.stdout) == EXPECTED, result
        hits, counters, peak = parse_counts(result.stderr, len(sites))
        assert peak > 0
        assert [n for s, n in zip(sites, hits) if s.name == 'scratch'] == [4]
        assert [n for s, n in zip(sites, hits) if s.name == 'carried'] == [1, 3]
        assert [n for s, n in zip(sites, hits) if s.name == 'through_borrow'] == [1]
        runtime_coverage(sites, hits, counters)
        plain, _ = parse_report(annotated)
        computed = computed_sites(plain, sites, hits)
        assert computed['operations'] == {'slice': 1, 'from_i64': 3}, computed
        assert computed['functions']['fresh_slice'] == {'slice': 1}, computed
        try:
            computed_sites(plain.replace('s_string_slice(', 'unknown_slice('), sites, hits)
        except ValueError:
            pass
        else:
            raise AssertionError('unrecognized computed allocation operation accepted')
        # A diagnostic parser must reject malformed, duplicate, or absent labels.
        site = re.search(r'^/\* S_ESCAPE_SITE .*\*/\n', annotated, re.M)[0]
        rejects(annotated.replace(site, site + site, 1))
        rejects(annotated.replace(site, '/* S_ESCAPE_SITE 0 999999 string-literal 5 0 false */\n', 1))
        rejects(annotated.replace(site, site.replace(' 0 false', ' 16 false'), 1))
        rejects(emit(fixture, report=False))
        # Explicit SoA is an inline managed aggregate. Its columns must be
        # reported as ordinary allocation sites, including returned backings.
        soa_source = root / 'soa.sirius'
        soa_source.write_text('''rec Row(flag: bool, mass: i64, label: string)
def make() -> SoA[Row]
	return SoA[Row]().append(Row(true, 7, str(9)))
def main() -> i64
	var rows = make()
	let saved = rows
	rows.mass[!0] = 8
	print(saved.mass[!0])
	print(rows.mass[!0])
	print(rows.label[!0])
	return 0
''', encoding='utf-8')
        for mode in modes:
            annotated = emit(soa_source, mode)
            plain, sites = parse_report(annotated)
            # Reporting mode disables native kernels and range optimizations.
            # Compare observable behavior rather than requiring identical C.
            ordinary = emit(soa_source, mode, False)
            output.write_text(ordinary, encoding='utf-8')
            compile_c(cache.cc, output, binary, runtime, extra_flags=ARC_FLAGS)
            reference = subprocess.run([binary], capture_output=True, env=ENV, timeout=30)
            assert (reference.returncode, normalize_newlines(reference.stdout), normalize_newlines(reference.stderr)) == (0, b'7\n8\n9\n', CLEAN), reference
            columns = [s for s in sites if s.name == 'make' and s.kind.startswith('array-')]
            assert sorted(s.kind for s in columns) == ['array-i64', 'array-managed', 'array-trivial'], columns
            assert all(s.extent == 0 and s.flags & RETURN for s in columns), columns
            output.write_text(annotated, encoding='utf-8')
            compile_c(cache.cc, output, binary, runtime, extra_flags=ARC_FLAGS)
            result = subprocess.run([binary], capture_output=True, env=ENV, timeout=30)
            assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (0, b'7\n8\n9\n', CLEAN), result
        measured, sites = instrument(emit(soa_source))
        output.write_text(measured, encoding='utf-8')
        compile_c(cache.cc, output, binary, profile)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert result.returncode == 0 and normalize_newlines(result.stdout) == b'7\n8\n9\n', result
        hits, counters, _ = parse_counts(result.stderr, len(sites))
        assert all(n == 1 for s, n in zip(sites, hits) if s.name == 'make' and s.kind.startswith('array-'))
        runtime_coverage(sites, hits, counters)
        print('PASS explicit SoA ordinary column allocation sites, selected modes and native site counts')
        # Empty report is valid if the scalar program has no backing constructors.
        source = root / 'scalar.sirius'
        source.write_text('def main() -> i64\n\treturn 0\n', encoding='utf-8')
        measured, sites = instrument(emit(source))
        assert not sites
        output.write_text(measured, encoding='utf-8')
        compile_c(cache.cc, output, binary, profile)
        result = subprocess.run([binary], capture_output=True, timeout=30)
        assert result.returncode == 0 and not result.stdout
        assert parse_counts(result.stderr, 0)[0] == []
        source.write_text('def main() -> i64\n\treturn "wrong"\n', encoding='utf-8')
        result = run_list([compiler, '--escape-report', source, output])
        assert result.returncode != 0 and not output.exists(), result
        print('PASS native site counts, runtime coverage, malformed annotations, empty report and invalid source')


if __name__ == '__main__':
    main()
