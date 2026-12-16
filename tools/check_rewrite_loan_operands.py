#!/usr/bin/env python3
"""Compare ordinary generated C's borrowed-cell uses with MIR loan annotations.

This deliberately consumes two separately emitted versions of the same program
and policy. It is a format-specific static checker, not a C parser or a proof
of operand order, multiplicity, or all side effects. Known direct owner
writes must be covered by the expected physical epoch changes.
"""
import argparse
import re
from pathlib import Path

from benchmark_rewrite_frames import FUNCTION, MAIN, BORROW_DECL
from instrument_rewrite_loans import ROOT, WRITE
from soa_scalar_reference import scalar_reference, exclusion_counts

LABEL = re.compile(r'^S_MIR_LABEL\((\d+)\);\n', re.M)
CELL = r'borrowed\d+'
TOKEN = re.compile(r'\b' + CELL + r'\b')
CAPTURE = re.compile(r'^loan_capture_logical\(&loan_(\d+), &(' + CELL + r'), &([^,]+), ', re.M)
PARAM = re.compile(r'^loan_call_parameter\(&loan_(\d+), &loan_incoming->tokens\[\d+\], &(' + CELL + r'), &(p\d+), ', re.M)
CAPTURE_LINE = re.compile(r'^loan_capture_logical\(([^\n]+)\);$', re.M)
EPOCH_WRITE = re.compile(r'^loan_write\(&loan_cell_(\d+)\);$', re.M)
EPOCH = re.compile(r'&loan_cell_(\d+)')
READ = re.compile(r'^loan_check\(&loan_(\d+)\);$', re.M)
ASSIGN = re.compile(r'\b(' + CELL + r')(?:\.\w+)*\s*=(?!=)')
UNION_SOURCE = re.compile(r'(.+)\.data\.p(\d+)\.f\d+')
LITERAL = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*', re.S)


def functions(code):
    matches = list(FUNCTION.finditer(code))
    main = MAIN.search(code)
    if not matches or not main or main.start() < matches[-1].end():
        raise ValueError('not rewrite-generated C')
    if [int(m[1]) for m in matches] != list(range(len(matches))):
        raise ValueError('unexpected function IDs')
    return [(m[0], code[m.end():matches[i+1].start() if i+1 < len(matches) else main.start()])
            for i, m in enumerate(matches)]


def blocks(body):
    matches = list(LABEL.finditer(body))
    if not matches or [int(m[1]) for m in matches] != list(range(len(matches))):
        raise ValueError('unexpected MIR labels')
    return body[:matches[0].start()], [body[m.end():matches[i+1].start() if i+1 < len(matches) else len(body)]
                                      for i, m in enumerate(matches)]


def check(plain, audited):
    if '#include "loan_probe.h"' in plain or '#include "loan_probe.h"' not in audited:
        raise ValueError('expected ordinary C followed by --loan-audit C')
    exclusions = exclusion_counts(plain)
    plain, _ = scalar_reference(plain)
    normal, reference = functions(plain), functions(audited)
    if len(normal) != len(reference):
        raise ValueError('function count differs')
    stats = {'functions': len(normal), 'instructions': 0, 'borrowed_reads': 0, 'definitions': 0,
             'union_single_tag_definitions': 0, 'union_multi_tag_definitions': 0,
             'tracked_owner_writes': 0, **exclusions}
    for i, ((sig, body), (ref_sig, ref)) in enumerate(zip(normal, reference)):
        def fail(where, message):
            raise ValueError(f'f{i} {where}: {message}')
        if sig != ref_sig:
            fail('entry', 'signature differs')
        entry, steps = blocks(body)
        ref_entry, ref_steps = blocks(ref)
        if len(steps) != len(ref_steps):
            fail('entry', 'label count differs')
        cells = {m[2] for m in BORROW_DECL.finditer(entry)}
        if cells != {m[2] for m in BORROW_DECL.finditer(ref_entry)}:
            fail('entry', 'borrowed declarations differ')
        mapping = {}
        for match in (*PARAM.finditer(ref), *CAPTURE.finditer(ref)):
            logical, cell, _ = match.groups()
            if cell not in cells or mapping.setdefault(logical, cell) != cell:
                fail('entry', 'inconsistent logical loan mapping')
        if set(mapping.values()) != cells:
            fail('entry', 'missing loan mapping')
        # Recover the *expected* owner epochs from MIR-selected capture
        # operands, not from the ordinary C assignments. Several logical
        # owners can share one physical epoch after slot allocation.
        owners = {}
        for capture in CAPTURE_LINE.finditer(ref):
            args = capture[1].split(', ')
            if len(args) != 9:
                fail('entry', 'unexpected capture format')
            epoch = EPOCH.fullmatch(args[5])
            if epoch:
                cell = ROOT.match(args[2].removeprefix('&'))
                if not cell or owners.setdefault(cell[0], epoch[1]) != epoch[1]:
                    fail('entry', 'inconsistent owner epoch mapping')
        if len(set(owners.values())) != len(owners):
            fail('entry', 'owner epoch aliases distinct cells')
        expected_params = sorted((m[2], m[3]) for m in PARAM.finditer(ref_entry))
        actual_entry = BORROW_DECL.sub('', entry)
        actual_params = sorted(re.findall(r'^(' + CELL + r') = (p\d+);$', actual_entry, re.M))
        if actual_params != expected_params or sorted(TOKEN.findall(actual_entry)) != sorted(c for c, _ in expected_params):
            fail('entry', 'borrowed parameter assignment differs')
        stats['instructions'] += len(steps)
        for pc, (step, expected) in enumerate(zip(steps, ref_steps)):
            where = f'L{pc}'
            reads = READ.findall(expected)
            if any(logical not in mapping for logical in reads):
                fail(where, 'unknown expected loan')
            wanted = {mapping[logical] for logical in reads}
            definitions = list(CAPTURE.finditer(expected))
            if len({(m[1], m[2]) for m in definitions}) > 1:
                fail(where, 'multiple logical loan definitions')
            # The only legal writes to borrowed storage are MIR borrow
            # definitions. Check exact projection and separate its LHS from
            # actual uses, even if a physical name is also an input.
            actual = LITERAL.sub(' ', step)
            # Recover the tag selector and alternatives from the independent
            # MIR capture addresses. Checking only the individual assignments
            # misses a removed single-tag guard, wrong switch selector or
            # missing default trap. Literals/comments have already been masked.
            union_sources = [UNION_SOURCE.fullmatch(m[3]) for m in definitions]
            if any(union_sources):
                if not all(union_sources) or len({m[1] for m in union_sources}) != 1:
                    fail(where, 'inconsistent MIR union projection sources')
                source = union_sources[0][1]
                tags = [m[2] for m in union_sources]
                if len(set(tags)) != len(tags):
                    fail(where, 'duplicate MIR union projection tag')
                assignments = [f'{m[2]} = {m[3]};' for m in definitions]
                trap = 's_panic( );'
                switch = f'switch ({source}.tag) {{\n' + ''.join(
                    f'case {tag}:\n{assignment}\nbreak;\n'
                    for tag, assignment in zip(tags, assignments)) + f'default: {trap} }}'
                alternatives = [switch]
                if len(tags) == 1:
                    alternatives.append(f'if ({source}.tag != UINT64_C({tags[0]})) {trap}\n{assignments[0]}')
                if not any(actual.startswith(fragment + '\n') for fragment in alternatives):
                    fail(where, 'borrowed definition differs from MIR projection tag or guard')
                key = 'union_single_tag_definitions' if len(tags) == 1 else 'union_multi_tag_definitions'
                stats[key] += 1
            elif len(definitions) > 1:
                fail(where, 'multiple non-union borrowed projections')
            for definition in definitions:
                _, dst, src = definition.groups()
                assignment = f'{dst} = {src};'
                if actual.splitlines().count(assignment) != 1:
                    fail(where, 'borrowed definition differs from MIR projection')
                actual = actual.replace(assignment, src, 1)
            if definitions:
                stats['definitions'] += 1
            if ASSIGN.search(actual):
                fail(where, 'unexpected borrowed-cell write')
            found = set(TOKEN.findall(actual))
            if found != wanted:
                fail(where, f'borrowed operands differ: expected {sorted(wanted)}, found {sorted(found)}')
            stats['borrowed_reads'] += len(reads)
            # This is intentionally a one-way check. MIR can invalidate an
            # epoch for a sparse-elided clear; return cleanup is a separate
            # physical plan and has no subsequent borrow use in this frame.
            if 'return result; }' not in actual:
                writes = {next(x for x in m.groups() if x) for m in WRITE.finditer(actual)} & owners.keys()
                expected_writes = set(EPOCH_WRITE.findall(expected))
                unexpected = sorted(cell for cell in writes if owners[cell] not in expected_writes)
                if unexpected:
                    fail(where, f'unexpected tracked owner write: {unexpected}')
                stats['tracked_owner_writes'] += len(writes)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ordinary', type=Path)
    parser.add_argument('audited', type=Path)
    args = parser.parse_args()
    print(check(args.ordinary.read_text(encoding='utf-8'), args.audited.read_text(encoding='utf-8')))


if __name__ == '__main__':
    main()
