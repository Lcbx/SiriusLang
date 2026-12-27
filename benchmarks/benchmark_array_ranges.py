#!/usr/bin/env python3
"""Measure proven loop accesses and guarded uniqueness against checked helpers.

Use the exact same generated C, with only the runtime's differential flag
changed. The shared case retains an input snapshot across every update.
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
from benchmark_ownership import digest, run
from benchmark_memory import MEMORY, checked_profile
from benchmark_static_literals import PROFILE
from build_support import BuildCache, link_flags, register_compiler, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C

CASES = ('unique', 'shared')
CHECKED = '-DSIRIUS_ARRAY_RANGE_CHECKED'
UNGUARDED = '-DSIRIUS_ARRAY_LOOP_UNGUARDED'


def fixture(size, passes, shared, cell='i64', branched=False, soa=False, explicit_bound=False, multi_column=False, record_path=False, compound=False):
    floating = cell == 'f64'
    zero = '0.0' if floating else '0'
    one = '1.0' if floating else '1'
    item = 'f64(i)' if floating else 'i'
    first = 'f64(pass)' if floating else 'pass'
    last_step = 2 if branched and (size-1) % 2 else 1
    last_expr = f'{size}-1+2*pass' if last_step == 2 else f'{size}-1+pass'
    last = f'f64({last_expr})' if floating else last_expr
    checksum = 'i64(total)' if floating else 'total'
    two = '2.0' if floating else '2'
    if branched:
        sum_body = f'\t\tif i % 2 == 0\n\t\t\ttotal += a[!i]\n\t\telse\n\t\t\ttotal += {two} * a[!i]'
        inc_body = f'\t\tif i % 2 == 0\n\t\t\tb[!i] += {one}\n\t\telse\n\t\t\tb[!i] += {two}'
    else:
        sum_body = '\t\ttotal += a[!i]'
        inc_body = f'\t\tb[!i] += {one}'
    save = '\t\tlet saved = a\n' if shared else ''
    verify = (f'\t\tif saved[!0] != {first} or saved[!-1] != {last}\n'
              '\t\t\treturn 2\n') if shared else ''
    source = f'''def sum(a: Array[{cell}]) -> {cell}
\tvar total = {zero}
\tfor i in 0..len(a)
{sum_body}
\treturn total

def inc(a: Array[{cell}]) -> Array[{cell}]
\tvar b = a
\tfor i in 0..len(b)
{inc_body}
\treturn b

def main() -> i64
\tvar a = Array[{cell}].with_capacity({size})
\tfor i in 0..{size}
\t\ta = a.append({item})
\tvar total = {zero}
\tfor pass in 0..{passes}
{save}\t\ta = inc(a)
\t\ttotal += sum(a)
{verify}\tprint({checksum})
\treturn 0
'''
    if explicit_bound:
        # The bound is a separate parameter, not a local len(receiver) fact.
        source = source.replace(f'a: Array[{cell}])', f'a: Array[{cell}], n: i64)')
        source = source.replace('0..len(a)', '0..n').replace('0..len(b)', '0..n')
        source = source.replace('inc(a)', f'inc(a, {size})').replace('sum(a)', f'sum(a, {size})')
    if soa:
        # Two ordinary columns; only value is written, step is read in the loop.
        source = source.replace(f'Array[{cell}]', 'SoA[Row]')
        source = source.replace('a[!', 'a.value[!').replace('b[!', 'b.value[!').replace('saved[!', 'saved.value[!')
        source = source.replace(f'SoA[Row].with_capacity({size})', 'SoA[Row]()')
        source = source.replace(f'a.append({item})', f'a.append(Row({item}, {one}))')
        source = source.replace(f'b.value[!i] += {one}', 'b.value[!i] += b.step[!i]')
        if branched:
            source = source.replace(f'b.value[!i] += {two}', f'b.value[!i] += {two} * b.step[!i]')
        source = f'rec Row(value: {cell}, step: {cell})\n\n' + source
    if multi_column:
        assert soa
        # Keep the original value-column checksum, but write a second column
        # at every iteration and verify its current and saved endpoints.
        indent = '\t' * (3 if branched else 2)
        source = source.replace('b.value[!i] += b.step[!i]',
                                f'b.value[!i] += {one}\n{indent}b.step[!i] += {one}')
        if branched:
            source = source.replace(f'b.value[!i] += {two} * b.step[!i]',
                                    f'b.value[!i] += {two}\n{indent}b.step[!i] += {one}')
        current_step = 'f64(pass + 2)' if floating else 'pass + 2'
        saved_step = 'f64(pass + 1)' if floating else 'pass + 1'
        sum_call = f'sum(a, {size})' if explicit_bound else 'sum(a)'
        source = source.replace(f'\t\ttotal += {sum_call}\n',
                                f'\t\ttotal += {sum_call}\n'
                                f'\t\tif a.step[!0] != {current_step} or a.step[!-1] != {current_step}\n'
                                '\t\t\treturn 3\n')
        if shared:
            source = source.replace('\t\t\treturn 2\n',
                                    '\t\t\treturn 2\n'
                                    f'\t\tif saved.step[!0] != {saved_step} or saved.step[!-1] != {saved_step}\n'
                                    '\t\t\treturn 4\n')
    if record_path:
        # An ordinary nested record, with no logical SoA invariant. Compare
        # explicit RHS reads or parser-generated compound old-value reads.
        source = source.replace(f'a: Array[{cell}]', 'a: Box').replace(f'-> Array[{cell}]', '-> Box')
        for name in ('a', 'b', 'saved'):
            source = source.replace(f'{name}[!', f'{name}.columns.value[!')
            source = source.replace(f'len({name})', f'len({name}.columns.value)')
        if not compound:
            source = source.replace('b.columns.value[!i] += ', 'b.columns.value[!i] = b.columns.value[!i] + ')
        source = source.replace('var a = Array[', 'var raw = Array[')
        source = source.replace(f'a = a.append({item})', f'raw = raw.append({item})\n\tvar a = Box(Columns(raw))')
        source = f'rec Columns(value: Array[{cell}])\nrec Box(columns: Columns)\n\n' + source
    return source


def checksum_value(size, passes, branched=False):
    if branched:
        even, odd = (size + 1) // 2, size // 2
        return (even * (even - 1) + 2 * odd * odd) * passes + (even + 4 * odd) * passes * (passes + 1) // 2
    return size * (size - 1) // 2 * passes + size * passes * (passes + 1) // 2


def expected(size, passes, branched=False):
    value = checksum_value(size, passes, branched)
    value = (value + 2**63) % 2**64 - 2**63
    return f'{value}\n'.encode()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--reference', type=Path, help='optional previous compiler for a matched emitted-C comparison')
    p.add_argument('--size', type=int, default=4000000)
    p.add_argument('--passes', type=int, default=64)
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--cases', choices=CASES, nargs='+', default=list(CASES))
    p.add_argument('--cell', choices=('i64', 'f64'), default='i64')
    p.add_argument('--branched', action='store_true', help='conditional reads and updates with a common latch')
    p.add_argument('--soa', action='store_true', help='explicit two-column SoA, updating one column')
    p.add_argument('--record-path', action='store_true', help='ordinary array nested inside two inline records')
    p.add_argument('--compound', action='store_true', help='use compound assignments in --record-path instead of explicit RHS reads')
    p.add_argument('--multi-column', action='store_true', help='update both SoA columns independently')
    p.add_argument('--explicit-bound', action='store_true', help='use a separate loop-bound parameter to exercise checked cell accesses, without range proofs')
    p.add_argument('--native', action='store_true')
    p.add_argument('--json', type=Path, required=True)
    a = p.parse_args()
    if not 1 <= a.size <= 2**26 or not 1 <= a.passes <= 2**20 or a.repeats < 1:
        p.error('invalid dimensions or repeat count')
    if a.record_path and (a.soa or a.multi_column or a.explicit_bound):
        p.error('--record-path is a separate storage and bound case')
    if a.compound and not a.record_path:
        p.error('--compound requires --record-path')
    if a.multi_column and not a.soa:
        p.error('--multi-column requires --soa')
    # All floating additions are nonnegative exact integers up to the checksum.
    if a.cell == 'f64' and checksum_value(a.size, a.passes, a.branched) > 2**53:
        p.error('f64 fixture checksum would exceed exact binary64 integer range')
    cc = require_cc(a.cc)
    compiler = register_compiler(a.compiler.resolve()) if a.compiler else BuildCache(cc).rewrite_compiler()
    reference = register_compiler(a.reference.resolve()) if a.reference else None
    flags = ['-std=c11', '-O2'] + (['-march=native'] if a.native else [])
    report = dict(schema=1, cc=run([cc, '--version'], 30).stdout.decode().splitlines()[0],
                  platform=platform.platform(), flags=flags, size=a.size, passes=a.passes,
                  repeats=a.repeats, cell=a.cell, branched=a.branched, soa=a.soa, multi_column=a.multi_column, record_path=a.record_path, compound=a.compound, explicit_bound=a.explicit_bound, compiler_sha256=digest(compiler), bootstrap_sha256=digest(BOOTSTRAP),
                  reference_sha256=digest(reference) if reference else None, runtime_sha256=digest(RUNTIME_C), runtime_header_sha256=digest(RUNTIME/'sirius_rewrite_runtime.h'), rows=[])
    want = expected(a.size, a.passes, a.branched)
    with tempfile.TemporaryDirectory(prefix='sirius-array-ranges-') as td:
        root = Path(td)
        for case in a.cases:
            source, generated = root/'main.sirius', root/(case+'.c')
            source.write_text(fixture(a.size, a.passes, case == 'shared', a.cell, a.branched, a.soa, a.explicit_bound, a.multi_column, a.record_path, a.compound))
            run([compiler, source, generated], 120)
            text = generated.read_text()
            variants = []
            if a.explicit_bound:
                assert f's_array_{a.cell}_read_proven(' not in text and f's_array_{a.cell}_write_guarded' not in text, 'fixture unexpectedly acquired a range proof'
                sources = [('checked', (), generated)]
            else:
                assert text.count(f's_array_{a.cell}_read_proven(') >= (4 if a.branched else 2), 'fixture did not exercise proven reads'
                count = (2 if a.branched else 1) * (2 if a.multi_column else 1)
                guard_count = (text.count(f's_array_{a.cell}_write_guarded_update(') +
                               text.count(f's_array_{a.cell}_write_guarded('))
                if a.multi_column and a.cell == 'f64':
                    assert guard_count == 0 and text.count('s_array_f64_write_proven(') >= count
                else:
                    assert guard_count >= count, 'fixture did not exercise proven guards'
                sources = [('checked', (CHECKED,), generated), ('proven', (UNGUARDED,), generated), ('guarded', (), generated)]
            if reference:
                baseline = root/(case+'-reference.c')
                run([reference, source, baseline], 120)
                sources.append(('reference', (), baseline))
            for name, extra, c_source in sources:
                stem = case+'-'+name
                binary, profile = executable_path(root/stem), executable_path(root/(stem+'-profile'))
                common = [cc, *flags, *extra, '-I', RUNTIME, c_source, RUNTIME_C, *link_flags(cc)]
                run([*common, '-o', binary], 120)
                run([*common, *PROFILE, *MEMORY, '-o', profile], 120)
                measured = run([profile], 120)
                assert normalize_newlines(measured.stdout) == want, measured
                row = dict(case=case, variant=name, extra_flags=extra, source_sha256=digest(source),
                           generated_sha256=digest(c_source), seconds=[], **checked_profile(measured.stderr))
                variants.append((binary, row))
                report['rows'].append(row)
                warmup = run([binary], 120)
                assert normalize_newlines(warmup.stdout) == want and not warmup.stderr, warmup
            checked = variants[0][1]
            for _, row in variants[1:]:
                for key in ('memory', 'ownership', 'peak_live_buffers'):
                    assert checked[key] == row[key], (case, row['variant'], key)
            kind = 'i64' if a.cell == 'i64' else 'array'
            clones = checked['ownership'][f'{kind}_clone']
            assert clones == (a.passes * (2 if a.multi_column else 1) if case == 'shared' else 0), (case, clones)
            for i in range(a.repeats):
                for binary, row in (variants if i % 2 == 0 else variants[::-1]):
                    start = perf_counter()
                    result = run([binary], 120)
                    row['seconds'].append(perf_counter()-start)
                    assert normalize_newlines(result.stdout) == want and not result.stderr, result
            for _, row in variants:
                row['median_seconds'] = statistics.median(row['seconds'])
                print(case, row['variant'], f'{row["median_seconds"]:.4f} s', 'clones', clones,
                      'copied elements', row['ownership'][f'{kind}_copied'], flush=True)
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
