#!/usr/bin/env python3
"""Attribute generic-array CoW clones to lines of rewrite-emitted C.

Only temporary generated C/runtime copies are instrumented. Site zero denotes
runtime-internal calls. This measures logical element bytes, not allocator
traffic, elapsed time or RSS. Run a separate uninstrumented build for timing.
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_ownership import parse_profile
from build_support import require_cc, link_flags
from project_paths import executable_path
from rewrite_paths import RUNTIME, RUNTIME_C


CALLS = (
    ('s_array_append', 'S_Array *', 'S_Array *a, const void *item', 'a, item'),
    ('s_array_trivial_append', 'S_Array *', 'S_Array *a, const void *item, size_t width', 'a, item, width'),
    ('s_array_append_item_take', 'S_Array *', 'S_Array *a, const void *item', 'a, item'),
    ('s_array_set', 'void', 'S_Array **a, int64_t index, const void *item', 'a, index, item'),
    ('s_array_trivial_set', 'void', 'S_Array **a, int64_t index, const void *item, size_t width', 'a, index, item, width'),
    ('s_array_set_item_take', 'void', 'S_Array **a, int64_t index, const void *item', 'a, index, item'),
)


def instrument_c(source):
    marker = '#include "sirius_rewrite_runtime.h"\n'
    if source.count(marker) != 1:
        raise ValueError('expected rewrite-generated C with its runtime header')
    end = source.index(marker) + len(marker)
    lines = ['extern size_t clone_profile_site;']
    for name, result, parameters, arguments in CALLS:
        wrapper = 'profile_' + name
        lines.append(f'static inline {result} {wrapper}(size_t site, {parameters}) {{')
        lines.append('    size_t old = clone_profile_site; clone_profile_site = site;')
        lines.append(f'    {"" if result == "void" else result + " value = "}{name}({arguments});')
        lines.append('    clone_profile_site = old;')
        if result != 'void':
            lines.append('    return value;')
        lines.append('}')
        lines.append(f'#define {name}(...) {wrapper}(__LINE__, __VA_ARGS__)')
    lines.append(f'#line {source[:end].count(chr(10)) + 1}')
    return source[:end] + '\n'.join(lines) + '\n' + source[end:]


def instrument_runtime(runtime, count):
    # Fail explicitly if the runtime implementation changes, rather than
    # silently returning incomplete measurements from obsolete hooks.
    marker = 'static void s_array_unique(S_Array **owned) {'
    hit = '    OWN(s_ownership.array_clone++);'
    init = 'void s_rewrite_init(int argc, char **argv) {'
    if any(runtime.count(m) != 1 for m in (marker, hit, init)):
        raise ValueError('generic-array clone profiling hooks no longer match the runtime')
    declarations = f'''size_t clone_profile_site;
static struct {{ uint64_t clones, elements, bytes; size_t stride; }} clone_profile[{count}];
static void report_clone_profile(void) {{
    for (size_t i = 0; i < {count}; ++i) if (clone_profile[i].clones)
        fprintf(stderr, "CLONE_SITE %zu %" PRIu64 " %" PRIu64 " %" PRIu64 " %zu\\n",
                i, clone_profile[i].clones, clone_profile[i].elements,
                clone_profile[i].bytes, clone_profile[i].stride);
}}
'''
    record = f'''    size_t site = clone_profile_site;
    if (site >= {count}) s_panic("invalid clone profile site");
    if (!clone_profile[site].clones) clone_profile[site].stride = a->size;
    else if (clone_profile[site].stride != a->size) clone_profile[site].stride = 0;
    clone_profile[site].clones++;
    clone_profile[site].elements += (uint64_t)a->length;
    clone_profile[site].bytes += (uint64_t)a->length * (uint64_t)a->size;
'''
    return (runtime.replace(marker, declarations + marker)
            .replace(hit, record + hit)
            .replace(init, init + '\n    if (atexit(report_clone_profile)) s_panic("cannot register clone profile");'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', default=None)
    parser.add_argument('generated_c', type=Path)
    parser.add_argument('program_args', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cc = require_cc(args.cc)
    source = args.generated_c.read_text(encoding='utf-8')
    lines = source.splitlines()
    program_args = args.program_args
    if program_args[:1] == ['--']:
        program_args = program_args[1:]
    with tempfile.TemporaryDirectory(prefix='rewrite-clone-sites-') as td:
        root = Path(td)
        c, runtime = root / 'program.c', root / 'runtime.c'
        binary = executable_path(root / 'program')
        c.write_text(instrument_c(source), encoding='utf-8')
        runtime.write_text(instrument_runtime(RUNTIME_C.read_text(encoding='utf-8'), len(lines) + 1), encoding='utf-8')
        subprocess.run([cc, '-std=c11', '-O0', '-DSIRIUS_OWNERSHIP_PROFILE',
                        '-I', str(RUNTIME), str(c), str(runtime), *link_flags(cc), '-o', str(binary)], check=True)
        result = subprocess.run([str(binary), *program_args], capture_output=True, check=True, timeout=240)
        reports = result.stderr.splitlines()
        counts = parse_profile(b'\n'.join(line for line in reports if line.startswith(b'S_OWNERSHIP_PROFILE ')) + b'\n')
        rows = []
        for line in reports:
            if line.startswith(b'CLONE_SITE '):
                site, clones, elements, byte_count, stride = map(int, line.split()[1:])
                rows.append(dict(line=site, clones=clones, elements=elements, bytes=byte_count,
                                 stride=stride, code=lines[site - 1].strip() if site else '<runtime>'))
        assert sum(row['clones'] for row in rows) == counts['array_clone'], counts
        assert sum(row['elements'] for row in rows) == counts['array_copied'], counts
        rows.sort(key=lambda row: -row['bytes'])
        print(json.dumps(dict(generated_c=str(args.generated_c), counts=counts,
                              copied_bytes=sum(row['bytes'] for row in rows), sites=rows), indent=2))


if __name__ == '__main__':
    main()
