#!/usr/bin/env python3
"""Validate frame measurement against a native recursive, branched fixture."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from test_support import run_command, build_runtime
from benchmark_frames import CLEAN, RESULT, RESET, RETURN, instrument, parse_counts
from build_support import BuildCache, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, compile_rewrite_c

SOURCE = '''rec Box(text: string)

def descend(n: i64, box: Box) -> string
	if n == 0
		return box.text
	return descend(n - 1, box)

def identity(n: i64) -> i64
	return n

def main() -> i64
	let box = Box("saved")
	for i in 0..3
		print(descend(identity(i), box))
	return 0
'''


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-frame-test-') as tmp:
        root = Path(tmp)
        source = root / 'input.sirius'
        source.write_text(SOURCE, encoding='utf-8')
        generated = root / 'generated.c'
        run_command([str(compiler), str(source), str(generated)], capture_output=True, check=True, timeout=240)
        code = generated.read_text(encoding='utf-8')
        audited = root / 'runtime.o'
        build_runtime(cache.cc, audited, '-DSIRIUS_ARC_AUDIT')
        for sample_every in (1, 2):
            profile, rows = instrument(code, sample_every)
            assert len(rows) == 3, rows
            recursive, scalar, entry = rows
            assert recursive['return_sites'] == 2 and entry['return_sites'] == 1, rows
            assert recursive['borrowed_cells'] > 0, recursive
            assert all(not k.startswith('borrowed') for k in recursive['groups']), recursive
            path = root / 'profile.c'
            path.write_text(profile, encoding='utf-8')
            binary = executable_path(root / 'program')
            compile_rewrite_c(cache.cc, path, binary, audited)
            result = run_command([str(binary)], capture_output=True, check=True, timeout=30)
            assert normalize_newlines(result.stdout) == b'saved\nsaved\nsaved\n', result
            parse_counts(result.stderr, rows, sample_every)
            assert recursive['calls'] == recursive['returns'] == 6, recursive
            assert entry['calls'] == entry['returns'] == 1, entry
            assert scalar['calls'] == scalar['returns'] == 3 and scalar['zero_cells'] == 0, scalar
            for row in rows:
                assert row['zero_visits'] == row['calls'] * row['zero_cells']
            assert recursive['cleanup_visits'] == 3 * sum(recursive['return_cells'])
            assert entry['cleanup_visits'] == sum(entry['return_cells'])
            assert scalar['cleanup_visits'] == 0
            assert recursive['zero_cells'] == 0 and entry['zero_cells'] == 0
            assert recursive['return_cells'] == [0, 0] and entry['return_cells'] == [0]
            try:
                parse_counts(result.stderr.splitlines()[0] + b'\n', rows, sample_every)
            except ValueError:
                pass
            else:
                raise AssertionError('truncated profile accepted')
        # The conservative mode still emits full-frame loops. Independently
        # exercise partial sparse ranges in the profiler by omitting the
        # already-reset result cell on the first recursive return.
        run_command([str(compiler), '--conservative-ownership', str(source), str(generated)], capture_output=True, check=True, timeout=240)
        code = generated.read_text(encoding='utf-8')
        profile, full_rows = instrument(code, 2)
        path.write_text(profile, encoding='utf-8')
        compile_rewrite_c(cache.cc, path, binary, audited)
        result = run_command([str(binary)], capture_output=True, check=True, timeout=30)
        assert normalize_newlines(result.stdout) == b'saved\nsaved\nsaved\n', result
        parse_counts(result.stderr, full_rows, 2)
        for row in full_rows:
            assert row['return_cells'] == [row['zero_cells']] * row['return_sites']
        recursive = full_rows[0]
        first = RESULT.search(code)
        reset = RESET.match(code, first.end())
        assert reset and reset.groups() == first.groups()
        end = code.index(RETURN, reset.end())
        group, index = first[1], int(first[2])
        def omit_result(loop):
            lo, hi, release, storage = loop.groups()
            lo, hi = int(lo), int(hi)
            if storage != group or not lo <= index < hi:
                return loop[0]
            parts = []
            for start, stop in ((lo, index), (index + 1, hi)):
                if stop == start + 1:
                    parts.append(f'{release}({group}[{start}]);\n')
                elif stop > start:
                    parts.append(f'for (size_t i = {start}; i < {stop}; ++i) {release}({group}[i]);\n')
            return ''.join(parts)
        sparse = code[:reset.end()] + CLEAN.sub(omit_result, code[reset.end():end]) + code[end:]
        assert sparse != code
        profiled, rows = instrument(sparse, 2)
        path.write_text(profiled, encoding='utf-8')
        compile_rewrite_c(cache.cc, path, binary, audited)
        result = run_command([str(binary)], capture_output=True, check=True, timeout=30)
        assert normalize_newlines(result.stdout) == b'saved\nsaved\nsaved\n', result
        parse_counts(result.stderr, rows, 2)
        assert rows[0]['cleanup_visits'] == recursive['cleanup_visits'] - 3, rows[0]
        assert rows[0]['return_cells'][0] == recursive['return_cells'][0] - 1
        # Malformed ranges and duplicate visits must not be accepted.
        changed = CLEAN.sub(lambda m: m[0].replace('i < ' + m[2], 'i < 99999999'), code, count=1)
        duplicate = CLEAN.sub(lambda m: m[0] * 2, code, count=1)
        wrong_id = code.replace('S_MIR_FUNCTION(0)', 'S_MIR_FUNCTION(999)', 1)
        aggregate_cleanup = next(m for m in CLEAN.finditer(code) if m[3].startswith('release_R'))
        wrong_helper = code[:aggregate_cleanup.start()] + aggregate_cleanup[0].replace('st1_', 'st1_0', 1) + code[aggregate_cleanup.end():]
        for malformed in (changed, duplicate, wrong_id, wrong_helper):
            assert malformed != code
            try:
                instrument(malformed, 2)
            except ValueError:
                pass
            else:
                raise AssertionError('malformed cleanup range accepted')
        # Both entry ABIs must retain their normal status and arguments after
        # inserting the report: inferred borrowing and conservative ownership.
        source.write_text('def main(argv: Array[string]) -> i64\n\tprint(len(argv))\n\treturn 7\n', encoding='utf-8')
        for options, wrapper in [([], 'S_Array *args = s_arguments();'),
                                 (['--conservative-ownership'], 's_arguments()));')]:
            run_command([str(compiler), *options, str(source), str(generated)], capture_output=True, check=True, timeout=240)
            code = generated.read_text(encoding='utf-8')
            assert wrapper in code[code.index('int main('):], options
            profile, rows = instrument(code, 1)
            path.write_text(profile, encoding='utf-8')
            compile_rewrite_c(cache.cc, path, binary, audited)
            result = run_command([str(binary), 'argument'], capture_output=True, timeout=30)
            assert result.returncode == 7 and normalize_newlines(result.stdout) == b'2\n', result
            parse_counts(result.stderr, rows, 1)
            assert rows[-1]['calls'] == rows[-1]['returns'] == 1, rows
    print('PASS frame measurement: exact recursive calls/returns, both return edges, inline records, scalar-only frames, ARC, sampling, sparse ranges and malformed layout rejection')


if __name__ == '__main__':
    main()
