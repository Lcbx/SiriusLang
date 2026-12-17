#!/usr/bin/env python3
"""Independent SCC oracle for the reporting-only iterative MIR cycle finder.

Compile the *actual* Sirius function with a minimal two-successor record;
using a small stand-alone graph avoids the rest of the escape-report pipeline
masking mistakes in singleton/self-edge or iterative DFS bookkeeping.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import ROOT, executable_path, normalize_newlines
from test_support import run_list


# Covers long paths in either direction, real back-edge cycles, backward-only
# DAGs, diamonds, self-edges, two-node SCCs, one large SCC, and duplicate edges.
GENERATOR = '''rec Step(next: i64, other: i64)

def graph(n: i64, variant: i64) -> Array[Step]
	var result = Array[Step]()
	for i in 0..n
		var next = -1
		var other = -1
		if variant == 0
			if i + 1 < n
				next = i + 1
		elif variant == 1
			if i + 1 < n
				next = i + 1
			if i > 0 and i % 113 == 0
				other = i - 109
		elif variant == 2
			if i > 0
				next = i - 1
		elif variant == 3
			if i + 1 < n
				next = i + 1
			if i + 2 < n
				other = i + 2
		elif variant == 4
			if i + 1 < n
				next = i + 1
			if i % 31 == 0
				other = i
		elif variant == 5
			if i % 2 == 0 and i + 1 < n
				next = i + 1
			elif i % 2 == 1
				next = i - 1
		elif variant == 6
			if i + 1 < n
				next = i + 1
			else
				next = 0
		elif variant == 7
			next = (i * 13 + 19) % n
			other = (i * 37 + 3) % n
		else
			if i + 1 < n
				next = i + 1
				other = next
		result .= append(Step(next, other))
	return result

def show(n: i64, variant: i64) -> i64
	let flags = cyclic_sites(graph(n, variant))
	var count = 0
	var weight = 0
	for i in 0..len(flags)
		if flags[!i]
			count += 1
			weight += i + 1
	print(count)
	print(weight)
	return 0

def main() -> i64
	let unused = show(0, 0)
	for n in 1..161
		for variant in 0..9
			let unused = show(n, variant)
	for variant in 0..9
		let unused = show(12000, variant)
	return 0
'''


def graph(n, variant):
    edges = []
    for i in range(n):
        next, other = -1, -1
        if variant == 0:
            if i + 1 < n: next = i + 1
        elif variant == 1:
            if i + 1 < n: next = i + 1
            if i > 0 and i % 113 == 0: other = i - 109
        elif variant == 2:
            if i > 0: next = i - 1
        elif variant == 3:
            if i + 1 < n: next = i + 1
            if i + 2 < n: other = i + 2
        elif variant == 4:
            if i + 1 < n: next = i + 1
            if i % 31 == 0: other = i
        elif variant == 5:
            if i % 2 == 0 and i + 1 < n: next = i + 1
            elif i % 2 == 1: next = i - 1
        elif variant == 6:
            next = i + 1 if i + 1 < n else 0
        elif variant == 7:
            next, other = (i * 13 + 19) % n, (i * 37 + 3) % n
        else:
            if i + 1 < n: next = other = i + 1
        edges.append((next, other))
    return edges


def oracle(edges):
    """Independent iterative Kosaraju reference, including disconnected PCs."""
    n = len(edges)
    reverse = [[] for _ in edges]
    for pc, targets in enumerate(edges):
        for target in targets:
            if target >= 0:
                reverse[target].append(pc)
    explored = [False] * n
    order = []
    for root in range(n):
        if explored[root]:
            continue
        explored[root] = True
        dfs = [(root, 0)]
        while dfs:
            pc, phase = dfs.pop()
            if phase == 2:
                order.append(pc)
                continue
            dfs.append((pc, phase + 1))
            target = edges[pc][phase]
            if target >= 0 and not explored[target]:
                explored[target] = True
                dfs.append((target, 0))
    assigned = [False] * n
    cyclic = [False] * n
    for root in reversed(order):
        if assigned[root]:
            continue
        members = [root]
        assigned[root] = True
        for pc in members:
            for previous in reverse[pc]:
                if not assigned[previous]:
                    assigned[previous] = True
                    members.append(previous)
        if len(members) > 1 or root in edges[root]:
            for pc in members:
                cyclic[pc] = True
    return sum(cyclic), sum(i + 1 for i, member in enumerate(cyclic) if member)


def main():
    # Runtime output is checked against an independent Python graph oracle,
    # not against another compiled copy of the SCC implementation.
    source = (ROOT / 'src/escape.sirius').read_text(encoding='utf-8')
    start = source.index('\ndef cyclic_sites(') + 1
    end = source.index('\n# Exposure propagates', start)
    extracted = source[start:end].replace('Effects.Flow', 'Step')
    assert extracted.startswith('def cyclic_sites(flows: Array[Step]) -> Array[bool]')
    program = GENERATOR.replace('\ndef graph(', '\n' + extracted + '\ndef graph(', 1)
    expected = bytearray()
    expected.extend(b'0\n0\n')
    for n in list(range(1, 161)) + [12000]:
        for variant in range(9):
            a, b = oracle(graph(n, variant))
            expected.extend(f'{a}\n{b}\n'.encode())
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    with tempfile.TemporaryDirectory(prefix='sirius-escape-scc-') as td:
        root = Path(td)
        program_path = root / 'graph.sirius'
        generated = root / 'graph.c'
        binary = executable_path(root / 'graph')
        program_path.write_text(program, encoding='utf-8')
        compiled = run_list([compiler, program_path, generated])
        assert compiled.returncode == 0 and not compiled.stderr, compiled
        compile_c(cache.cc, generated, binary, runtime, extra_flags=ARC_FLAGS)
        env = os.environ.copy()
        env['SIRIUS_ARC_AUDIT_REPORT'] = '1'
        executed = subprocess.run([binary], env=env, capture_output=True, check=True, timeout=30)
        assert normalize_newlines(executed.stdout) == expected, 'wrong SCC classification'
        assert normalize_newlines(executed.stderr) == b'Sirius ARC audit: clean exit\n', executed
    print('PASS iterative SCC: 1450 graphs, independent oracle, 12k-depth path, native ARC')


if __name__ == '__main__':
    main()
