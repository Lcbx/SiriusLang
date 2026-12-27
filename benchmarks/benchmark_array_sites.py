#!/usr/bin/env python3
"""Attribute generic array payload growth and simultaneous peak to constructors.

Clones inherit their original constructor, not the mutation site. Runtime-only
constructors stay in an explicit unattributed bucket (0).
"""
import argparse
import json
from pathlib import Path
import platform
import re
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import BODY, LABEL, MAIN, digest, parse_report, run
from benchmark_memory import MEMORY, checked_profile, fields
from benchmark_static_literals import PROFILE
from benchmark_empty_arrays import LAZY, SENTINEL
from build_support import BuildCache, C_FLAGS, link_flags, require_cc
from project_paths import executable_path
from rewrite_paths import BOOTSTRAP, RUNTIME, RUNTIME_C, SOURCE

SITE_FLAGS = ('-DSIRIUS_ARRAY_SITE_PROFILE',)
CALL = re.compile(r'\bs_array_(make_take|make|new|with_capacity)\(')
SIZE = re.compile(r'\bsizeof\(([^()]+)\)')
HELPER = re.compile(r'^static inline S_Array \*\s*(\w+)\(')
SITE_FIELDS = set('births clones copied_elements copied_bytes empty_births size_min size_max live peak allocated freed resize_in resize_out allocs resizes frees reserved used at_peak reserved_at_peak used_at_peak max_length max_capacity first_grows'.split())


def instrument(code):
    plain, annotations = parse_report(code)
    names = {int(m[1]): m[2] for m in re.finditer(r'^/\* S_ESCAPE_FUNCTION (\d+) (.+) \*/$', code, re.M)}
    sites = [dict(id=0, function='runtime/unattributed', function_id=None, pc=None, element=None, constructor=None)]
    function = pc = helper = None
    output = []
    annotated_sites = {(s.function, s.pc) for s in annotations if s.kind in ('array-managed', 'array-trivial', 'array-reserved')}
    seen = set()
    for line in plain.splitlines(keepends=True):
        if m := BODY.fullmatch(line):
            function, pc = int(m[1]), None
        elif m := LABEL.fullmatch(line):
            pc = int(m[1])
        if function is None and (m := HELPER.match(line)):
            helper = m[1]
        if m := CALL.search(line):
            sizes = SIZE.findall(line)
            if len(CALL.findall(line)) != 1 or len(sizes) != 1:
                raise ValueError(f'unsupported array constructor: {line!r}')
            if function is not None:
                key = (function, pc)
                if key not in annotated_sites or key in seen:
                    raise ValueError(f'unexpected or duplicate array site {key}')
                seen.add(key)
                name = names[function]
            else:
                if not helper or not helper.startswith('rewrap_') or m[1] != 'new':
                    raise ValueError(f'unexpected helper constructor: {line!r}')
                name = helper
            index = len(sites)
            sites.append(dict(id=index, function=name, function_id=function, pc=pc, element=sizes[0].strip(), constructor=m[1]))
            line = line[:m.start()] + f's_array_profile_{m[1]}({index}, ' + line[m.end():]
        output.append(line)
    if seen != annotated_sites:
        raise ValueError(f'missing annotated generic array sites: {annotated_sites - seen}')
    instrumented, count = MAIN.subn(lambda m: m[0] + f' s_array_profile_init({len(sites)});', ''.join(output))
    if count != 1:
        raise ValueError('unrecognized generated main')
    return instrumented, sites


def parse_sites(stderr, sites):
    summary, rows, other = None, {}, []
    for line in stderr.splitlines():
        parts = line.decode().split()
        if parts and parts[0] == 'S_ARRAY_SITE_SUMMARY':
            if summary is not None:
                raise ValueError('duplicate array-site summary')
            summary = fields(parts[1:], {'count', 'peak'})
        elif parts and parts[0] == 'S_ARRAY_SITE':
            index = int(parts[1])
            if index in rows or not 0 <= index < len(sites):
                raise ValueError(f'invalid array site: {line!r}')
            rows[index] = fields(parts[2:], SITE_FIELDS)
        else:
            other.append(line)
    if summary is None or summary['count'] != len(sites) or set(rows) != set(range(len(sites))):
        raise ValueError('incomplete array-site profile')
    profile = checked_profile(b''.join(line + b'\n' for line in other))
    data = profile['memory']['kinds']['array_data']
    ownership = profile['ownership']
    for key in ('live', 'allocated', 'freed', 'resize_in', 'resize_out', 'allocs', 'resizes', 'frees', 'reserved', 'used'):
        if sum(m[key] for m in rows.values()) != data[key]:
            raise ValueError(f'array sites disagree with byte profiler: {key}')
    for key, expected in (('births', ownership['array_new']), ('clones', ownership['array_clone']), ('copied_elements', ownership['array_copied']), ('at_peak', data['peak'])):
        if sum(m[key] for m in rows.values()) != expected:
            raise ValueError(f'array sites disagree with independent totals: {key}')
    if summary['peak'] != data['peak']:
        raise ValueError('array-site peak disagrees with byte profiler')
    for index, m in rows.items():
        if (m['allocated'] + m['resize_in'] != m['freed'] + m['resize_out'] + m['live']
                or not m['used'] <= m['reserved'] <= m['live'] <= m['peak'] <= data['peak']
                or not m['used_at_peak'] <= m['reserved_at_peak'] <= m['at_peak'] <= m['peak']
                or m['max_length'] > m['max_capacity'] or m['clones'] > m['births']
                or m['empty_births'] > m['births'] or m['first_grows'] > min(m['resizes'], m['empty_births'])
                or bool(m['births']) != bool(m['size_min']) or m['size_min'] > m['size_max']
                or not m['copied_elements'] * m['size_min'] <= m['copied_bytes'] <= m['copied_elements'] * m['size_max']
                or (index and m['size_min'] != m['size_max'])):
            raise ValueError(f'inconsistent array-site row: {index}: {m}')
    return dict(**profile, sites=[dict(**site, **rows[i]) for i, site in enumerate(sites)])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--lazy', action='store_true', help='defer generic empty payload allocation')
    p.add_argument('--sentinel', action='store_true', help='independent i64 empty-header comparison')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    cc = require_cc(args.cc)
    seed = BuildCache(cc).rewrite_seed()
    flags = [cc, *C_FLAGS, '-O2', '-I', RUNTIME, *MEMORY, *PROFILE, *SITE_FLAGS]
    if 'clang' in Path(cc).name:
        flags += ['-Wno-unused-function']
    if args.lazy:
        flags += LAZY
    if args.sentinel:
        flags += SENTINEL
    report = dict(schema=1, cc=run([cc, '--version']).stdout.decode().splitlines()[0], platform=platform.platform(),
                  bootstrap_sha256=digest(BOOTSTRAP), runtime_sha256=digest(RUNTIME_C), runtime_header_sha256=digest(RUNTIME / 'sirius_rewrite_runtime.h'),
                  optimization='-O2', lazy=args.lazy,
                  sentinel=args.sentinel, pooled=False, rows=[])
    with tempfile.TemporaryDirectory(prefix='rewrite-array-sites-') as td:
        root = Path(td)
        annotated, ordinary, measured, output = (root / f'{name}.c' for name in ('annotated', 'ordinary', 'measured', 'output'))
        run([seed, '--escape-report', '--compile-modules', SOURCE, 'main', annotated])
        run([seed, '--compile-modules', SOURCE, 'main', ordinary])
        if digest(ordinary) != report['bootstrap_sha256']:
            raise ValueError('bootstrap is not a fixed point')
        code = annotated.read_text(encoding='utf-8')
        plain, _ = parse_report(code)
        if plain != ordinary.read_text(encoding='utf-8'):
            raise ValueError('annotations changed ordinary C')
        generated, sites = instrument(code)
        measured.write_text(generated, encoding='utf-8')
        binary = executable_path(root / 'measured')
        run([*flags, measured, RUNTIME_C, *link_flags(cc), '-o', binary])
        for policy, flag in [('dense', '--compile-modules'), ('reuse', '--compile-modules-reuse-slots')]:
            run([seed, flag, SOURCE, 'main', ordinary])
            reference = digest(ordinary)
            result = run([binary, flag, SOURCE, 'main', output])
            if result.stdout or digest(output) != reference:
                raise ValueError(f'{policy}: instrumented compiler changed output')
            row = parse_sites(result.stderr, sites)
            report['rows'].append(dict(policy=policy, output_sha256=reference, **row))
            print(f'{policy}: {len(sites)-1} explicit constructor sites; peak generic payload {row["memory"]["kinds"]["array_data"]["peak"]:,} bytes', flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
