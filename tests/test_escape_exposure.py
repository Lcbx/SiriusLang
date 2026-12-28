#!/usr/bin/env python3
"""Independent graph-oracle test for reporting-only backing exposure propagation."""
import os
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_list

GENERATOR = '''rec Edge(source: i64, target: i64)

def graph(n: i64, variant: i64) -> Array[Edge]
	var edges = Array[Edge]()
	for i in 0..n
		if variant == 0
			if i + 1 < n
				edges .= append(Edge(i, i + 1))
		elif variant == 1
			if i + 1 < n
				edges .= append(Edge(i + 1, i))
		elif variant == 2
			if i + 1 < n
				edges .= append(Edge(i, i + 1))
			if i > 0 and i % 5 == 0
				edges .= append(Edge(i, i - 1))
		elif variant == 3
			if i + 1 < n
				edges .= append(Edge(i + 1, i))
				edges .= append(Edge(i + 1, i))
		elif variant == 4
			if i > 0
				edges .= append(Edge(i, i - 1))
			if i + 2 < n
				edges .= append(Edge(i, i + 2))
		elif variant == 5
			edges .= append(Edge(i, i))
		elif variant == 6
			if i % 2 == 0 and i + 1 < n
				edges .= append(Edge(i, i + 1))
				edges .= append(Edge(i + 1, i))
		else
			if i + 1 < n
				edges .= append(Edge(i, i + 1))
				edges .= append(Edge(i, i + 1))
	return edges

def run(n: i64, variant: i64) -> i64
	var flags = Array[i64]()
	for i in 0..n
		flags .= append(0)
	if n > 0
		flags[!0] = 1
		flags[!n - 1] = flags[!n - 1] | 2
		flags[!n / 2] = flags[!n / 2] | 4
	let result = propagate_exposure(flags, graph(n, variant))
	var count = 0
	var sum = 0
	for i in 0..len(result)
		if result[!i] != 0
			count += 1
		sum += (i + 1) * result[!i]
	print(count)
	print(sum)
	return 0

def main() -> i64
	let initial = run(0, 0)
	for n in 1..161
		for variant in 0..8
			let unused = run(n, variant)
	for variant in 0..8
		let unused = run(12000, variant)
	return 0
'''


def edges(n, variant):
    out = []
    for i in range(n):
        if variant == 0:
            if i + 1 < n: out.append((i, i + 1))
        elif variant == 1:
            if i + 1 < n: out.append((i + 1, i))
        elif variant == 2:
            if i + 1 < n: out.append((i, i + 1))
            if i > 0 and i % 5 == 0: out.append((i, i - 1))
        elif variant == 3:
            if i + 1 < n: out.extend([(i + 1, i)] * 2)
        elif variant == 4:
            if i > 0: out.append((i, i - 1))
            if i + 2 < n: out.append((i, i + 2))
        elif variant == 5:
            out.append((i, i))
        elif variant == 6:
            if i % 2 == 0 and i + 1 < n: out.extend([(i, i + 1), (i + 1, i)])
        else:
            if i + 1 < n: out.extend([(i, i + 1)] * 2)
    return out


def oracle(n, variant):
    flags = [0] * n
    if n:
        flags[0] |= 1
        flags[-1] |= 2
        flags[n // 2] |= 4
    incoming = [[] for _ in range(n)]
    for source, target in edges(n, variant):
        incoming[target].append(source)
    queue = deque(i for i, flag in enumerate(flags) if flag)
    while queue:
        target = queue.popleft()
        for source in incoming[target]:
            combined = flags[source] | flags[target]
            if combined != flags[source]:
                flags[source] = combined
                queue.append(source)
    return sum(bool(x) for x in flags), sum((i + 1) * value for i, value in enumerate(flags))


def main():
    text = (ROOT / 'src/escape.sirius').read_text(encoding='utf-8')
    start = text.index('\ndef propagate_exposure(') + 1
    end = text.index('\n# The report consumes verified', start)
    extracted = text[start:end]
    assert extracted.startswith('def propagate_exposure(')
    program = GENERATOR.replace('\ndef graph(', '\n' + extracted + '\ndef graph(', 1)
    expected = bytearray(b'0\n0\n')
    for n in list(range(1, 161)) + [12000]:
        for variant in range(8):
            count, total = oracle(n, variant)
            expected.extend(f'{count}\n{total}\n'.encode())
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    with tempfile.TemporaryDirectory(prefix='sirius-escape-exposure-') as td:
        root = Path(td)
        source = root / 'graph.sirius'
        generated = root / 'graph.c'
        binary = executable_path(root / 'graph')
        source.write_text(program, encoding='utf-8')
        compiled = run_list([compiler, source, generated])
        assert compiled.returncode == 0 and not compiled.stderr, compiled
        compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
        env = os.environ.copy()
        env['SIRIUS_ARC_AUDIT_REPORT'] = '1'
        executed = subprocess.run([binary], env=env, capture_output=True, check=True, timeout=30)
        assert normalize_newlines(executed.stdout) == expected, 'wrong exposure propagation'
        assert normalize_newlines(executed.stderr) == b'Sirius ARC audit: clean exit\n', executed
    print('PASS exposure worklist: 1289 graphs, independent oracle, 12k-node chains, native ARC')


if __name__ == '__main__':
    main()
