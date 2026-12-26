#!/usr/bin/env python3
"""Instrument actual emitted C loan definitions and uses, independently of MIR.

This is an experimental audit tool, not a C parser or compiler pass. Reject
unknown borrowed declarations/assignments and generated-function format drift.
Compile the result with SIRIUS_ARC_AUDIT and -I tools.
"""
import argparse
import re
from pathlib import Path

from benchmark_rewrite_frames import FUNCTION, MAIN, BORROW_DECL
from soa_scalar_reference import scalar_reference, exclusion_counts

TOKEN = re.compile(r'\bborrowed\d+\b')
ROOT_CELL = r'[dsabrou]\d*\[\d+\]'
ROOT = re.compile(ROOT_CELL)
# The current emitter writes owned cells using C assignments, store helpers,
# in-place array setters and explicit release helpers. A field write changes
# the whole root's epoch, matching the current whole-owner loan contract.
WRITE = re.compile(r'\b(' + ROOT_CELL + r')(?:\.\w+)*\s*=(?!=)'
                   r'|\b(?:store_\w+|s_array(?:_i64)?_set(?:_item_take|_soa_column)?|s_array_trivial_set|s_array_(?:i64|f64)_write_(?:cell|proven|guarded(?:_update)?)|array_set_column_\d+_explicit_field_\d+|soa_set_R\d+)\(&(' + ROOT_CELL + r')'
                   r'|\b(?:release_[ROU]st1_\d+_\d+_\d+_\d+|s_(?:dict|array|array_i64|string)_release)\((' + ROOT_CELL + r')')
LABEL = re.compile(r'^S_MIR_LABEL\((\d+)\);$')


def owner_name(root):
    return 'epoch_' + root.replace('[', '_').replace(']', '')

DEFINE = re.compile(r'^(borrowed\d+) = ((?:p\d+|borrowed\d+|[dsabrou]\d*\[\d+\])(?:\.f\d+|\.data\.p\d+)*);$')
SCANNER = re.compile(r'^static inline void (scan_item_st1_\d+_\d+_\d+_\d+)\(const void \*cell, S_ArcAuditVisit visit, void \*context\) \{\n([^\n]+)', re.M)


def instrument(code):
    exclusions = exclusion_counts(code)
    code, _ = scalar_reference(code)
    scanners = {}
    for match in SCANNER.finditer(code):
        line = match[2]
        if pointer := re.fullmatch(r'visit\(\*\((S_\w+ \*)const \*\)cell, context\);', line):
            scanners[pointer[1]] = match[1]
        elif aggregate := re.fullmatch(r'const ([ROU]st1_\d+_\d+_\d+_\d+) \*value = cell;', line):
            scanners[aggregate[1]] = match[1]
    functions = list(FUNCTION.finditer(code))
    main = MAIN.search(code)
    if not functions or not main or main.start() < functions[-1].end():
        raise ValueError('not rewrite-generated C')
    if [int(m[1]) for m in functions] != list(range(len(functions))):
        raise ValueError('unexpected function IDs')
    output = [code[:functions[0].start()], '#include "loan_probe.h"\n']
    definitions = uses = 0
    for i, match in enumerate(functions):
        end = functions[i + 1].start() if i + 1 < len(functions) else main.start()
        body = code[match.end():end]
        cells = {}
        for declaration in BORROW_DECL.finditer(body):
            kind, name = declaration[1].strip(), declaration[2]
            if kind not in scanners or name in cells:
                raise ValueError(f'f{i}: unsupported borrowed declaration {declaration[0]!r}')
            cells[name] = scanners[kind]
        owners = {root[0] for line in body.splitlines() if (definition := DEFINE.fullmatch(line))
                  and (root := ROOT.match(definition[2]))}
        output.append(match[0])
        for root in sorted(owners):
            output.append(f'uint64_t {owner_name(root)} = 0;\n')
        label = 'entry'
        for line in body.splitlines(keepends=True):
            if marker := LABEL.fullmatch(line.rstrip('\n')):
                label = 'L' + marker[1]
            if declaration := BORROW_DECL.fullmatch(line):
                output.extend([line, f'LoanProbe loan_{declaration[2]} = {{0}};\n'])
                continue
            if assignment := DEFINE.fullmatch(line.rstrip('\n')):
                name, source = assignment.groups()
                if name not in cells:
                    raise ValueError(f'f{i}: undeclared borrowed destination')
                parent = TOKEN.match(source)
                parent_expr = f'&loan_{parent[0]}' if parent else 'NULL'
                if parent and parent[0] not in cells:
                    raise ValueError(f'f{i}: undeclared borrowed source')
                output.append(f'loan_at("f{i} {label} {name} definition");\n')
                if parent:
                    output.append(f'loan_check({parent_expr});\n')
                    uses += 1
                root = ROOT.match(source)
                epoch = '&' + owner_name(root[0]) if root else 'NULL'
                output.extend([line, f'loan_capture(&loan_{name}, &{name}, &{source}, {cells[name]}, {parent_expr}, {epoch});\n'])
                definitions += 1
                continue
            # Generated instruction lines are complete statements or start/end
            # compound blocks. The only loan writes are the definitions above.
            if re.search(r'\bborrowed\d+(?:\.[\w]+)*\s*=(?!=)', line):
                raise ValueError(f'f{i}: unrecognized loan assignment {line!r}')
            for name in sorted(set(TOKEN.findall(line))):
                if name not in cells:
                    raise ValueError(f'f{i}: undeclared loan {name}')
                output.append(f'loan_at("f{i} {label} {name} use"); loan_check(&loan_{name});\n')
                uses += 1
            # The known generated patterns put these writes in complete
            # statement lines or compound statements. Do not treat arbitrary
            # address-taking (e.g. passing a read-only item) as a write.
            writes = {next(x for x in m.groups() if x) for m in WRITE.finditer(line)} & owners
            for root in sorted(writes):
                output.append(f'loan_write(&{owner_name(root)});\n')
            if line == 'return result; }\n':
                for name in cells:
                    output.append(f'loan_finish(&loan_{name});\n')
            output.append(line)
    output.append(code[main.start():])
    return ''.join(output), {'definitions': definitions, 'use_sites': uses, **exclusions}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    p.add_argument('output', type=Path)
    args = p.parse_args()
    if args.input.resolve() == args.output.resolve():
        p.error('refusing to overwrite original C')
    code, stats = instrument(args.input.read_text(encoding='utf-8'))
    args.output.write_text(code, encoding='utf-8')
    print(stats)


if __name__ == '__main__':
    main()
