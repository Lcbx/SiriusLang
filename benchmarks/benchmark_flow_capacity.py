#!/usr/bin/env python3
"""Isolate exact-capacity Flow construction without a language or ABI change.

The site and count register are obtained by inspecting the host's emitted C.
Only temporary C copies are modified. Both hosts use the same runtime copy;
ordinary timing is separate from all profiling. This is not a compiler pass.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from benchmark_escape import digest, run
from rewrite_paths import RUNTIME_C

HEADER = '#include "sirius_rewrite_runtime.h"\n'
RUNTIME_MARKER = 'static S_Array *s_array_make_storage('
PROTOTYPE = ('S_Array *s_experiment_array_capacity(size_t capacity, size_t size, '
             'S_CopyElem copy, S_DropElem drop);\n')
RESERVE = '''S_Array *s_experiment_array_capacity(size_t capacity, size_t size, S_CopyElem copy, S_DropElem drop) {
    S_Array *a = s_array_new(size, copy, drop);
    if (capacity) {
        a->data = s_alloc(capacity, size);
        a->capacity = capacity;
        MEM_ALLOC(array_data, capacity * size);
        MEM_CAP(array_data, 0, 0, capacity * size, 0);
    }
    return a;
}
'''


def instrument_host(code, function, pc, count_slot):
    marker = f'S_MIR_FUNCTION({function})\n'
    if code.count(marker) != 1 or code.count(HEADER) != 1:
        raise ValueError('host function or runtime include not unique')
    start = code.index(marker) + len(marker)
    end = code.find('S_MIR_FUNCTION(', start)
    body = code[start:] if end < 0 else code[start:end]
    label = f'S_MIR_LABEL({pc});\n'
    if body.count(label) != 1:
        raise ValueError('target MIR label not unique')
    site = body.index(label) + len(label)
    match = re.match(r'(?P<lhs>\w+\[\d+\] = )s_array_make(?:_take)?\(0, NULL, (?P<args>sizeof\(Rst1_\d+_\d+_\d+_\d+ \), copy_item_st1_\d+_\d+_\d+_\d+, drop_item_st1_\d+_\d+_\d+_\d+)\);\n', body[site:])
    if not match:
        raise ValueError('target is not a zero-length generic record-array constructor')
    register = f'v[{count_slot}]'
    # The current count must come directly from an earlier array-length read.
    # This syntactic guard is not a proof of dominance or liveness: the caller
    # must confirm both, and that this is decode_body's instruction count.
    assignments = re.findall(r'^' + re.escape(register) + r' = (.+);$', body[:site], re.M)
    if not assignments or not re.fullmatch(r'\(uint64_t\)s_array_length\(\w+\)', assignments[-1]):
        raise ValueError('count register does not contain a preceding array-length read')
    replacement = f'{match["lhs"]}s_experiment_array_capacity((size_t){register}, {match["args"]});\n'
    offset = start + site
    changed = code[:offset] + replacement + code[offset + len(match[0]):]
    return changed.replace(HEADER, HEADER + PROTOTYPE), match[0].strip(), assignments[-1]


def instrument_runtime(code):
    if code.count(RUNTIME_MARKER) != 1:
        raise ValueError('runtime constructor hook no longer matches')
    return code.replace(RUNTIME_MARKER, RESERVE + RUNTIME_MARKER)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', required=True, type=Path)
    p.add_argument('--source', required=True, type=Path)
    p.add_argument('--function', required=True, type=int)
    p.add_argument('--pc', required=True, type=int)
    p.add_argument('--count-slot', required=True, type=int)
    p.add_argument('--cc', default='clang')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--json', required=True, type=Path)
    args = p.parse_args()
    generated, site, count = instrument_host(args.host.read_text(encoding='utf-8'), args.function, args.pc, args.count_slot)
    with tempfile.TemporaryDirectory(prefix='sirius-flow-capacity-') as td:
        root = Path(td)
        host, runtime, result = root / 'capacity.c', root / 'runtime.c', root / 'profile.json'
        host.write_text(generated, encoding='utf-8')
        runtime.write_text(instrument_runtime(RUNTIME_C.read_text(encoding='utf-8')), encoding='utf-8')
        command = [sys.executable, Path(__file__).with_name('benchmark_mir_lifetimes.py'),
                   '--cc', args.cc, '--before', args.host, '--after', host, '--runtime-c', runtime,
                   '--source', args.source, '--repeats', args.repeats, '--policy', 'dense',
                   '--policy', 'combined', '--json', result]
        print(run(command).stdout.decode(), end='')
        report = json.loads(result.read_text(encoding='utf-8'))
    report['experiment'] = dict(function=args.function, pc=args.pc, count_slot=args.count_slot,
                                constructor=site, count_read=count, ordinary_runtime_sha256=digest(RUNTIME_C))
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
