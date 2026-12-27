#!/usr/bin/env python3
"""Matched ordinary mixed-type mapping, with and without a reserved result."""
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
from build_support import BuildCache, require_cc, link_flags
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def program(size, passes, variant):
    allocation = 'Array[f64]()' if variant == 'append' else 'Array[f64].with_capacity(len(values))'
    expr = {'intrinsic': 'map_intrinsic(widen, values)', 'library': 'F.map(values, widen)'}.get(variant, f'F.map_append(values, widen, {allocation})')
    return f'''import Std.Functional alias F
def widen(x: i64) -> f64
	return f64(x) + 0.5

def main() -> i64
	var values = Array[i64]()
	for i in 0..{size}
		values = values.append(i)
	var errors = 0
	for pass in 0..{passes}
		let result = {expr}
		if len(result) != len(values)
			errors += 1
		for i in 0..len(values)
			if result[!i] != f64(i) + 0.5 or values[!i] != i
				errors += 1
	print(errors)
	return errors
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--baseline-compiler', type=Path, help='also measure preceding emitter on identical sources and current runtime')
    p.add_argument('--size', type=int, default=262147)
    p.add_argument('--passes', type=int, default=32)
    p.add_argument('--repeats', type=int, default=9)
    p.add_argument('--json', type=Path, required=True)
    a = p.parse_args()
    if not 1 <= a.size <= 2**26 or not 1 <= a.passes <= 2**20 or a.repeats < 1:
        p.error('invalid dimensions')
    cc = require_cc(a.cc)
    compiler = a.compiler.resolve() if a.compiler else BuildCache(cc).rewrite_compiler()
    flags = ['-std=c11', '-O2', '-ffp-contract=off', '-march=native']
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0],
                  platform=platform.platform(), flags=flags, size=a.size, passes=a.passes,
                  repeats=a.repeats, compiler_sha256=digest(compiler),
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C),
                  runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    baseline = a.baseline_compiler.resolve() if a.baseline_compiler else None
    if baseline:
        report['baseline_compiler_sha256'] = digest(baseline)
    with tempfile.TemporaryDirectory(prefix='array-capacity-bench-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        library = (ROOT/'stdlib/Std/Functional.sirius').read_text()
        # The previous compiler reserves map; its common subset is sufficient.
        common_library = library.split('# Named parameters relate', 1)[0]
        variants = []
        plans = [(v, v, compiler, ()) for v in ('append', 'reserved', 'library', 'intrinsic')]
        if baseline:
            for v in ('append', 'reserved'):
                plans += [(v+'-baseline', v, baseline, ()),
                          (v+'-slow', v, compiler, ('-DSIRIUS_ARRAY_APPEND_SLOW',))]
        for variant, workload, emitter, extra in plans:
            source, generated = root/'Main.sirius', root/(variant+'.c')
            source.write_text(program(a.size, a.passes, workload))
            (root/'Std/Functional.sirius').write_text(common_library if workload in ('append', 'reserved') else library)
            run([emitter, '--compile-modules', root, 'Main', generated])
            binary, profile = executable_path(root/variant), executable_path(root/(variant+'-profile'))
            common = [cc, *flags, *extra, '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc)]
            run([*common, '-o', binary])
            run([*common, *PROFILE, *MEMORY, '-o', profile])
            result = run([profile]); assert normalize_newlines(result.stdout) == b'0\n', result
            row = dict(variant=variant, extra_flags=extra, source_sha256=digest(source), generated_sha256=digest(generated),
                       seconds=[], **checked_profile(result.stderr))
            report['rows'].append(row)
            variants.append((binary, row))
            result = run([binary]); assert normalize_newlines(result.stdout) == b'0\n' and not result.stderr, result
        for i in range(a.repeats):
            for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                start = perf_counter(); result = run([binary]); row['seconds'].append(perf_counter()-start)
                assert normalize_newlines(result.stdout) == b'0\n' and not result.stderr, result
        for _, row in variants:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(row['variant'], f'{row["median_seconds"]*1000:.3f} ms',
                  'peak bytes', row['memory']['peak'], 'generic grows', row['ownership']['array_grow'],
                  'generic clones', row['ownership']['array_clone'], flush=True)
        if baseline:
            rows = {row['variant']: row for _, row in variants}
            for v in ('append', 'reserved'):
                for key in ('memory', 'ownership', 'peak_live_buffers'):
                    assert rows[v][key] == rows[v+'-baseline'][key] == rows[v+'-slow'][key], (v, key)
                assert rows[v]['generated_sha256'] == rows[v+'-slow']['generated_sha256']
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
