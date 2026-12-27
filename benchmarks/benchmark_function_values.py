#!/usr/bin/env python3
"""Compare named map to a normal generic library loop with known callback."""
import argparse
import json
from pathlib import Path
import platform
import shutil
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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc', default='clang')
    p.add_argument('--compiler', type=Path)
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
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C), rows=[])
    with tempfile.TemporaryDirectory(prefix='function-values-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copy(ROOT/'stdlib/Std/Functional.sirius', root/'Std/Functional.sirius')
        expected = f'{1+2*a.passes}\n{a.size+2*a.passes}\n{a.size}\n'.encode()
        variants = []
        for name, expr in [('intrinsic', 'map_intrinsic(step, values)'), ('library', 'F.map_same(values, step)')]:
            source, generated = root/'Main.sirius', root/(name+'.c')
            source.write_text(('import Std.Functional alias F\n' if name == 'library' else '') + f'''def step(x: f64) -> f64
	return x + 2.0

def main() -> i64
	var values = Array[f64]()
	for i in 0..{a.size}
		values = values.append(f64(i + 1))
	let saved = values
	for pass in 0..{a.passes}
		values = {expr}
	print(values[!0])
	print(values[!-1])
	print(saved[!-1])
	return 0
''')
            run([compiler, '--compile-modules', root, 'Main', generated])
            binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
            common = [cc, *flags, '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc)]
            run([*common, '-o', binary])
            run([*common, *PROFILE, *MEMORY, '-o', profile])
            measured = run([profile])
            assert normalize_newlines(measured.stdout) == expected, measured.stdout
            row = dict(variant=name, source_sha256=digest(source), generated_sha256=digest(generated),
                       seconds=[], **checked_profile(measured.stderr))
            variants.append((binary, row))
            report['rows'].append(row)
        for i in range(a.repeats):
            for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                start = perf_counter()
                result = run([binary])
                row['seconds'].append(perf_counter()-start)
                assert normalize_newlines(result.stdout) == expected and not result.stderr
        for _, row in variants:
            row['median_seconds'] = statistics.median(row['seconds'])
            print(row['variant'], row['median_seconds'], row['memory']['peak'], row['ownership'], flush=True)
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
