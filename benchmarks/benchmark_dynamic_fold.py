#!/usr/bin/env python3
"""Measure managed fold through known and dynamic callbacks on the same input."""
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
from benchmark_ownership import digest, parse_profile, run
from build_support import BuildCache, link_flags, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C


def fixture(size: int, dynamic: bool, mixed: bool = False) -> str:
    callback = 'f' if dynamic else 'append_item'
    alternate = 'return [len(acc), item]' if mixed else 'return acc.append(item + 1)'
    return f'''import Std.Functional alias F

def append_item(acc: Array[i64], item: i64) -> Array[i64]
	return acc.append(item)

def append_shifted(acc: Array[i64], item: i64) -> Array[i64]
	{alternate}

def choose(flag: bool) -> Fn[Array[i64], i64, Array[i64]]
	if flag
		return append_item
	return append_shifted

def main() -> i64
	var values = Array[i64].with_capacity({size})
	for i in 0..{size}
		values = values.append(i)
	let f = choose(len(values) == {size})
	let result = F.fold(values, Array[i64].with_capacity(len(values)), {callback})
	if len(result) != len(values)
		return 1
	var checksum = 0
	for i in 0..len(result)
		if result[!i] != i
			return 2
		checksum += result[!i]
	print(checksum)
	return 0
'''


def expected(size: int) -> bytes:
    return f'{size * (size - 1) // 2}\n'.encode()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--sizes', type=int, nargs='+', default=[4096, 16384])
    p.add_argument('--mixed', action='store_true', help='alternate target borrows the accumulator')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--json', type=Path, required=True)
    a = p.parse_args()
    if min(a.sizes) < 1 or max(a.sizes) > 2**20 or a.repeats < 1:
        p.error('invalid sizes or repeat count')
    cc = require_cc(a.cc)
    compiler = a.compiler.resolve() if a.compiler else BuildCache(cc).rewrite_compiler()
    flags = ['-std=c11', '-O2']
    library = ROOT/'stdlib/Std/Functional.sirius'
    report = dict(schema=1, cc=run([cc, '--version'], 30).stdout.decode().splitlines()[0],
                  platform=platform.platform(), flags=flags, repeats=a.repeats, mixed=a.mixed,
                  compiler_sha256=digest(compiler), bootstrap_sha256=digest(BOOTSTRAP),
                  runtime_sha256=digest(RUNTIME_C), library_sha256=digest(library), rows=[])
    with tempfile.TemporaryDirectory(prefix='sirius-dynamic-fold-') as td:
        root = Path(td)
        (root/'Std').mkdir()
        shutil.copyfile(library, root/'Std/Functional.sirius')
        for size in a.sizes:
            variants = []
            for name in ('direct', 'dynamic'):
                source, generated = root/'Main.sirius', root/(name+'.c')
                source.write_text(fixture(size, name == 'dynamic', a.mixed), encoding='utf-8')
                run([compiler, '--compile-modules', root, 'Main', generated], 120)
                binary, profile = executable_path(root/name), executable_path(root/(name+'-profile'))
                common = [cc, *flags, '-I', RUNTIME, generated, RUNTIME_C, *link_flags(cc)]
                run([*common, '-o', binary], 120)
                run([*common, '-DSIRIUS_OWNERSHIP_PROFILE', '-o', profile], 120)
                measured = run([profile], 120)
                assert normalize_newlines(measured.stdout) == expected(size), measured
                counts = parse_profile(measured.stderr)
                warmup = run([binary], 120)
                assert normalize_newlines(warmup.stdout) == expected(size) and not warmup.stderr, warmup
                row = dict(variant=name, size=size, fixture_sha256=digest(source),
                           generated_sha256=digest(generated), ownership=counts, seconds=[])
                variants.append((binary, row))
                report['rows'].append(row)
            for index in range(a.repeats):
                for binary, row in (variants if index % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary], 120)
                    row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(result.stdout) == expected(size) and not result.stderr, result
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(size, row['variant'], row['median_seconds'], row['ownership'], flush=True)
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
