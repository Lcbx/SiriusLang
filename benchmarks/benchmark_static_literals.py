#!/usr/bin/env python3
"""Measure literal pooling separately from its experimental string ABI.

All timed translations use uninstrumented binaries. A separate heap-site
probe and runtime profiles establish exact allocation/ARC differences.
"""
import argparse
import json
from pathlib import Path
import platform
import re
import statistics
import subprocess
import tempfile
from time import perf_counter

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import CASES, MAIN, digest, parse_counts, run
from benchmark_ownership import parse_profile
from build_support import (BuildCache, compile_c, compiler_override, register_compiler,
                           require_cc)
from project_paths import executable_path, normalize_newlines
from rewrite_paths import BENCHMARKS, SOURCE, RUNTIME, RUNTIME_C

STATIC = ('-DSIRIUS_STATIC_STRINGS',)
PROFILE = ('-DSIRIUS_OWNERSHIP_PROFILE', '-DSIRIUS_OWNERSHIP_PEAK')
# A heap-only descriptor build isolates the extra pointer and sentinel check.
VARIANTS = {'flexible-heap': (), 'descriptor-heap': STATIC, 'static-pool': STATIC}
POOL = re.compile(r'^static S_String sl1_\d+_\d+_\d+_\d+ = \{S_STRING_STATIC_RC, (\d+), ".*"\};$', re.M)
HEAP_LITERAL = re.compile(r'\bs_string_from_bytes\("(?:\\[0-7]{3})*", \d+\)')


def instrument_literals(code):
    # Count the actual heap constructors in ordinary C. Escape-report emission
    # disables optimizations, so its sites need not match ordinary emission.
    measured, sites = HEAP_LITERAL.subn(r'(++s_literal_calls, \g<0>)', code)
    if sites != code.count('s_string_from_bytes('):
        raise ValueError('unrecognized heap literal constructor')
    measured, count = MAIN.subn(r'\g<0> if (atexit(s_report_literal_calls)) abort();', measured)
    if count != 1:
        raise ValueError('unrecognized generated main')
    prefix = '''#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
static uint64_t s_literal_calls;
static void s_report_literal_calls(void) {
    fprintf(stderr, "S_ESCAPE_COUNTS %" PRIu64 "\\n", s_literal_calls);
}
'''
    return prefix + measured, sites


def static_profile(stderr):
    lines = stderr.splitlines()
    if len(lines) != 2 or not lines[1].startswith(b'S_OWNERSHIP_PEAK live_buffers='):
        raise ValueError(f'invalid static profile: {stderr!r}')
    return parse_profile(lines[0] + b'\n'), int(lines[1].split(b'=')[1])


def run_windows_rss(command):
    import ctypes
    from ctypes import wintypes

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('page_faults', wintypes.DWORD),
                    ('peak_working_set', ctypes.c_size_t), ('remaining', ctypes.c_size_t * 7)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
    kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            stdout, stderr = process.communicate(timeout=240)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
        result.check_returncode()
        # Popen keeps the child process object alive after exit, preserving its peak.
        query_limited_information = 0x1000
        handle = kernel.OpenProcess(query_limited_information, False, process.pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            size = ctypes.sizeof(ProcessMemoryCounters)
            counters = ProcessMemoryCounters(size=size)
            if not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), size):
                raise ctypes.WinError(ctypes.get_last_error())
            return result, counters.peak_working_set // 1024
        finally:
            kernel.CloseHandle(handle)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cc')
    p.add_argument('--compiler', type=Path)
    p.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    p.add_argument('--size', type=int, default=1024)
    p.add_argument('--optimization', choices=['0', '2'], default='2')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--rss', action='store_true', help='separate peak RSS run for compiler (Linux or Windows)')
    p.add_argument('--json', type=Path)
    args = p.parse_args()
    if not 1 <= args.size <= 2**32 or args.repeats < 1:
        p.error('positive repeats and size in 1..2^32 required')
    system = platform.system()
    if args.rss and system != 'Windows' and (system != 'Linux' or not Path('/usr/bin/time').is_file()):
        p.error('--rss requires Windows or GNU /usr/bin/time on Linux')
    cc = require_cc(args.cc)
    cache = BuildCache(cc)
    compiler = register_compiler(args.compiler.resolve()) if args.compiler else compiler_override() or cache.rewrite_compiler()
    opt = ('-O' + args.optimization,)
    report = {'schema': 2, 'platform': platform.platform(), 'cc': run([cc, '--version']).stdout.decode().splitlines()[0],
              'compiler_sha256': digest(compiler), 'runtime_sha256': digest(RUNTIME_C),
              'runtime_header_sha256': digest(RUNTIME / 'sirius_rewrite_runtime.h'),
              'optimization': opt[0], 'repeats': args.repeats, 'rows': []}
    with tempfile.TemporaryDirectory(prefix='rewrite-static-literals-') as td:
        root = Path(td)
        for case in args.cases:
            source, output = root / 'source.sirius', root / 'out.c'
            plain, pooled, measured = (root / f'{name}.c' for name in ('plain', 'pooled', 'measured'))
            if case == 'compiler':
                inputs = ['--compile-modules', SOURCE, 'main']
                expected = b''
            else:
                fixture = BENCHMARKS / ('escape' if case == 'scratch' else 'ownership') / f'{case}.sirius'
                source.write_text(fixture.read_text(encoding='utf-8') +
                                  f'\n\ndef main() -> i64\n\tprint(benchmark({args.size}))\n\treturn 0\n', encoding='utf-8')
                inputs = [source]
                expected = f'{args.size * (args.size - 1) // 2}\n'.encode()
            for opts, path in [((), plain), (('--static-literals',), pooled)]:
                if run([compiler, *opts, *inputs, path]).stderr:
                    raise ValueError('unexpected compiler diagnostic')
            code, literal_sites = instrument_literals(plain.read_text(encoding='utf-8'))
            measured.write_text(code, encoding='utf-8')
            pooled_code = pooled.read_text(encoding='utf-8')
            lengths = list(map(int, POOL.findall(pooled_code)))
            if ('s_string_from_bytes(' in pooled_code
                    or len(re.findall(r'&sl1_\d+_\d+_\d+_\d+\b', pooled_code)) - len(lengths) != literal_sites):
                raise ValueError('literal pool occurrence count does not match allocation sites')
            row = {'case': case, 'n': None if case == 'compiler' else args.size,
                   'literal_sites': literal_sites, 'distinct_literals': len(lengths),
                   'literal_bytes_including_terminators': sum(n + 1 for n in lengths),
                   'ordinary_c_bytes': plain.stat().st_size, 'static_c_bytes': pooled.stat().st_size,
                   'ordinary_sha256': digest(plain), 'static_sha256': digest(pooled), 'variants': {}}
            binaries = {}
            baseline = removed = None

            def invoke(binary, target='ordinary', *, measure_rss=False):
                output.unlink(missing_ok=True)
                extra = []
                if case == 'compiler':
                    extra = [*(['--static-literals'] if target == 'static' else []), *inputs, output]
                start = perf_counter()
                command = [binary, *extra]
                if measure_rss and system == 'Windows':
                    result, measurement = run_windows_rss(command)
                    if result.stderr:
                        raise ValueError(f'unexpected RSS diagnostic: {result.stderr!r}')
                elif measure_rss:
                    result = run(['/usr/bin/time', '-f', '%M', *command])
                    measurement = int(result.stderr.strip())
                else:
                    result = run(command)
                    measurement = perf_counter() - start
                if normalize_newlines(result.stdout) != expected:
                    raise ValueError(f'{case}: wrong native output {result.stdout!r}')
                if case == 'compiler' and output.read_bytes() != (pooled if target == 'static' else plain).read_bytes():
                    raise ValueError(f'{case}: failed {target} C fixed point')
                return result, measurement

            for variant, macros in VARIANTS.items():
                static = variant == 'static-pool'
                profile_binary = executable_path(root / 'profile')
                compile_c(cc, pooled if static else measured, profile_binary,
                          cache.runtime((*opt, *macros, *PROFILE)), extra_flags=(*opt, *macros, *PROFILE))
                result, _ = invoke(profile_binary)
                if static:
                    counters, peak = static_profile(result.stderr)
                else:
                    (literal_calls,), counters, peak = parse_counts(result.stderr, 1)
                    if baseline is None:
                        removed, baseline = literal_calls, counters
                    elif literal_calls != removed or counters != baseline:
                        raise ValueError('descriptor-only ABI changed literal/ARC counters')
                if static:
                    for field in ('string_new', 'string_free', 'alloc_calls'):
                        if baseline[field] - counters[field] != removed:
                            raise ValueError(f'{case}: {field} does not match executed literal constructors')
                    if any(counters[k] != baseline[k] for k in baseline if k not in (
                            'string_new', 'string_free', 'alloc_calls', 'string_retain', 'string_release')):
                        raise ValueError(f'{case}: non-string allocation/ARC counters changed')
                row['variants'][variant] = {'ownership': counters, 'peak_live_buffers': peak}
                if case == 'compiler':
                    binary = executable_path(root / variant)
                    compile_c(cc, pooled if static else plain, binary, cache.runtime((*opt, *macros)), extra_flags=(*opt, *macros))
                    binaries[variant] = binary
                    row['variants'][variant].update(binary_bytes=binary.stat().st_size, seconds={})
            row['removed_literal_allocations'] = removed
            # Run serial, rotating order to reduce systematic warm-up/drift effects.
            if case == 'compiler':
                for target in ('ordinary', 'static'):
                    for rep in range(args.repeats):
                        order = list(binaries)
                        order = order[rep % len(order):] + order[:rep % len(order)]
                        for variant in order:
                            result, elapsed = invoke(binaries[variant], target)
                            if result.stderr:
                                raise ValueError(f'unexpected timing diagnostic: {result.stderr!r}')
                            row['variants'][variant]['seconds'].setdefault(target, []).append(elapsed)
                    for variant in binaries:
                        stats = row['variants'][variant]
                        stats.setdefault('median_seconds', {})[target] = statistics.median(stats['seconds'][target])
                if args.rss:
                    for variant, binary in binaries.items():
                        _, peak_rss = invoke(binary, measure_rss=True)
                        row['variants'][variant]['peak_rss_kib'] = peak_rss
            report['rows'].append(row)
            print(f'{case}: {literal_sites} sites / {len(lengths)} literals, removed {row["removed_literal_allocations"]:,} heap allocations', flush=True)
            for variant, stats in row['variants'].items():
                print(f'  {variant}: alloc={stats["ownership"]["alloc_calls"]:,} peak={stats["peak_live_buffers"]:,} '
                      f'time={stats.get("median_seconds", {})}'
                      + (f' peak RSS={stats["peak_rss_kib"]:,} KiB' if 'peak_rss_kib' in stats else ''), flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
