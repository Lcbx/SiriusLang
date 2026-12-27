#!/usr/bin/env python3
"""Paired baseline/current checked array-cell traversal measurements.

Build both emitters' output with the same current runtime (physical ABI is
unchanged). The optional slow-cell flag is a correctness reference, not the
old emitter; it has additional layout checks.
"""
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile
from time import perf_counter

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import digest, run
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE
from build_support import BuildCache, require_cc, link_flags, register_compiler
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C

CASES = ('f64-map', 'i64-loop', 'record-loop', 'guarded-managed')
SLOW = '-DSIRIUS_ARRAY_CELL_SLOW'


def program(case, size, passes, intrinsic=False):
    if case == 'guarded-managed':
        expected = size * (size + 1) * passes + 2 * size * passes
        return f'''rec Cell(value: i64, label: string)
def guarded(values: Array[Cell], i: i64) -> i64
	let n = len(values)
	if i >= -n
		if i < n
			let cell = values[!i]
			return cell.value + len(cell.label)
	return 0
def main() -> i64
	var values = Array[Cell]()
	let label = str(1)
	for i in 0..{size}
		values = values.append(Cell(i + 1, label))
	var total = 0
	for pass in 0..{passes}
		for i in -len(values)..2 * len(values)
			total += guarded(values, i)
	var errors = 0
	if total != {expected}
		errors = 1
	print(errors)
	print(len(values))
	return errors
'''
    if case == 'f64-map':
        prefix = ('import Std.Functional alias F\n' if not intrinsic else '') + '''def step(x: f64) -> f64
	return x + 2.0
'''
        typ, initial = 'f64', 'f64(i + 1)'
        transform = '\t\tvalues = ' + ('map_intrinsic(step, values)' if intrinsic else 'F.map_same(values, step)') + '\n'
        test = f'values[!i] != f64(i + 1 + {2*passes}) or saved[!i] != f64(i + 1)'
    elif case == 'i64-loop':
        prefix, typ, initial = '', 'i64', 'i + 1'
        transform = '\t\tfor i in 0..len(values)\n\t\t\tvalues[!i] += 2\n'
        test = f'values[!i] != i + 1 + {2*passes} or saved[!i] != i + 1'
    elif case == 'record-loop':
        prefix, typ, initial = 'rec Cell(value: i64, flag: bool)\n', 'Cell', 'Cell(i + 1, i % 2 == 0)'
        transform = '''		for i in 0..len(values)
			let cell = values[!i]
			values[!i] = Cell(cell.value + 2, not cell.flag)
'''
        parity = '==' if passes % 2 == 0 else '!='
        test = (f'values[!i] != Cell(i + 1 + {2*passes}, i % 2 {parity} 0)'
                ' or saved[!i] != Cell(i + 1, i % 2 == 0)')
    else:
        raise ValueError(case)
    return prefix + f'''def main() -> i64
	var values = Array[{typ}]()
	for i in 0..{size}
		values = values.append({initial})
	let saved = values
	for pass in 0..{passes}
{transform}	var errors = 0
	for i in 0..len(values)
		if {test}
			errors += 1
	print(errors)
	print(len(values))
	return errors
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--baseline-compiler', type=Path, required=True)
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES[:-1]))
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=11)
    p.add_argument('--compiler-graph', type=Path, help='optional common source-module root with main entry for a compiler overhead comparison')
    p.add_argument('--compiler-repeats', type=int, default=5)
    p.add_argument('--json', type=Path, required=True)
    a = p.parse_args()
    if not 1 <= a.size <= 2**26 or not 1 <= a.passes <= 2**20 or min(a.repeats, a.compiler_repeats) < 1:
        p.error('invalid dimensions')
    if 'guarded-managed' in a.cases and a.size * (a.size + 3) * a.passes > 2**63 - 1:
        p.error('guarded-managed checksum exceeds i64')
    cc = require_cc(a.cc)
    current = register_compiler(a.compiler.resolve()) if a.compiler else BuildCache(cc).rewrite_compiler()
    baseline = register_compiler(a.baseline_compiler.resolve())
    flags = ['-std=c11', '-O2', '-ffp-contract=off', '-march=native']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), flags=flags, size=a.size, passes=a.passes,
                  repeats=a.repeats, compiler_sha256=digest(current), baseline_compiler_sha256=digest(baseline),
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    expected = f'0\n{a.size}\n'.encode()
    with tempfile.TemporaryDirectory(prefix='array-cells-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        # Use the common library subset so the older baseline compiler accepts it.
        (root/'Std/Functional.sirius').write_text((ROOT/'stdlib/Std/Functional.sirius').read_text().split('# Named parameters relate', 1)[0])
        for case in a.cases:
            variants = []
            plans = [('baseline', baseline, ()), ('current', current, ()), ('slow-cells', current, (SLOW,))]
            if case == 'f64-map':
                plans.append(('intrinsic', current, ()))
            for name, compiler, extra in plans:
                stem = case+'-'+name
                source, generated = root/'Main.sirius', root/(stem+'.c')
                source.write_text(program(case, a.size, a.passes, name == 'intrinsic'))
                run([compiler, '--compile-modules', root, 'Main', generated])
                binary, profile = executable_path(root/stem), executable_path(root/(stem+'-profile'))
                common = [cc, *flags, *extra, '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc)]
                run([*common, '-o', binary])
                run([*common, *PROFILE, *MEMORY, '-o', profile])
                measured = run([profile])
                assert normalize_newlines(measured.stdout) == expected, measured.stdout
                row = dict(case=case, variant=name, extra_flags=extra, source_sha256=digest(source),
                           generated_sha256=digest(generated), seconds=[], **checked_profile(measured.stderr))
                variants.append((binary, row))
                report['rows'].append(row)
            # Warm the executable and validate every cell, then alternate order
            # to avoid bias from drift over the course of the run.
            for binary, row in variants:
                result = run([binary]); assert normalize_newlines(result.stdout) == expected and not result.stderr
            for i in range(a.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter(); result = run([binary]); row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(result.stdout) == expected and not result.stderr
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(case, row['variant'], f'{row["median_seconds"]*1e3:.3f} ms',
                      row['memory']['peak'], row['ownership']['i64_new'], row['ownership']['array_new'], flush=True)
            baseline_row, current_row, slow_row = (row for _, row in variants[:3])
            for key in ('memory', 'ownership', 'peak_live_buffers'):
                assert baseline_row[key] == current_row[key] == slow_row[key], (case, key)
            assert current_row['generated_sha256'] == slow_row['generated_sha256'], case
        if a.compiler_graph:
            graph = a.compiler_graph.resolve()
            files = sorted(graph.rglob('*.sirius'))
            if not files:
                raise ValueError('empty compiler graph')
            comparison = dict(sources={str(path.relative_to(graph)): digest(path) for path in files},
                              repeats=a.compiler_repeats, variants={})
            report['compiler_graph'] = comparison
            time_cmd = Path('/usr/bin/time')
            pairs = [('baseline', baseline), ('current', current)]
            for name, _ in pairs:
                comparison['variants'][name] = dict(seconds=[], peak_rss_kib=[])
            output, rss = root/'compiler.c', root/'rss.txt'
            for i in range(a.compiler_repeats + 1):
                for name, compiler in (pairs if i % 2 == 0 else pairs[::-1]):
                    row = comparison['variants'][name]
                    output.unlink(missing_ok=True)
                    command = [compiler, '--compile-modules', graph, 'main', output]
                    if time_cmd.is_file():
                        command = [time_cmd, '-f', '%M', '-o', rss, *command]
                    start = perf_counter(); result = run(command); elapsed = perf_counter()-start
                    sha = digest(output)
                    assert not result.stdout and not result.stderr and row.setdefault('generated_sha256', sha) == sha
                    if i:
                        row['seconds'].append(elapsed)
                        if time_cmd.is_file():
                            row['peak_rss_kib'].append(int(rss.read_text().strip()))
            for name, row in comparison['variants'].items():
                row['median_seconds'] = statistics.median(row['seconds'])
                if row['peak_rss_kib']:
                    row['median_peak_rss_kib'] = statistics.median(row['peak_rss_kib'])
                print('compiler', name, row['median_seconds'], row.get('median_peak_rss_kib'), flush=True)
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
