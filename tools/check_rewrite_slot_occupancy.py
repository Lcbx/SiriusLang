#!/usr/bin/env python3
"""Check ordinary sparse reused C against a dense --slot-audit reference.

Recover the candidate mapping from actual C operands (including their order
and multiplicity). Independently propagate possible logical occupants through
all MIR control-flow edges, without consulting the allocator's live intervals.
This is a format-specific differential checker, not a general C interpreter.
"""
import argparse
from collections import deque
from dataclasses import dataclass
import re
from pathlib import Path

from benchmark_rewrite_frames import BORROW_DECL, DECL, FUNCTION, MAIN, MIR_FUNCTION
from check_rewrite_loan_operands import blocks, functions, LITERAL
from soa_scalar_reference import scalar_reference, exclusion_counts

CELL = r'(?:borrowed\d+|(?:[vfdsab]|[rou]\d+)\[\d+\])'
TOKEN = re.compile(LITERAL.pattern + r'|(?P<cell>\b' + CELL + r'(?!\w))', re.S)
MAP = re.compile(r'^/\* S_SLOT_MAP (\d+) (' + CELL + r') \*/\n', re.M)
PARAMETERS = re.compile(r'^/\* S_SLOT_PARAMETERS (\d+) \*/\n')
STEP = re.compile(r'^/\* S_SLOT_STEP ([^\n]*) \*/\n')
GOTO = re.compile(r'\bgoto L(\d+);')
PARAM_ASSIGN = re.compile(r'^(' + CELL + r') = p(\d+);\n', re.M)
# States are bitsets of possible occupants: the two low bits are physical
# uninitialized storage and an initialized, ownership-empty cell. Logical IDs
# have their own bits even for scalar zero or an Optional.None value.
UNINIT, EMPTY = 1, 2


def bit(slot):
    return 1 << (slot + 2)


@dataclass(frozen=True)
class Cell:
    group: str
    ctype: str
    zero: bool

    @property
    def owning(self):
        return self.group not in ('v', 'f', 'borrowed')


@dataclass(frozen=True)
class Step:
    dst: int
    successors: tuple[int, ...]
    initialize: bool
    elided: bool
    reads: tuple[int, ...]
    consumes: tuple[int, ...]
    cleanup: tuple[int, ...]


def step_metadata(code):
    match = STEP.match(code)
    if not match:
        raise ValueError('missing logical step annotation')
    dst, next_pc, other, initialize, elided, reads, consumes, cleanup = match[1].split(';')
    def ids(value):
        return tuple(map(int, value.split(','))) if value else ()
    def boolean(value):
        if value not in ('true', 'false'):
            raise ValueError('invalid boolean annotation')
        return value == 'true'
    successors = tuple(dict.fromkeys(i for i in (int(next_pc), int(other)) if i >= 0))
    return Step(int(dst), successors, boolean(initialize), boolean(elided), ids(reads), ids(consumes), ids(cleanup)), code[match.end():]


def entry_parts(entry, reference):
    """Separate ordinary frame declarations, ARC-only setup and entry stores."""
    marker = MIR_FUNCTION.match(entry)
    if not marker:
        raise ValueError('missing function marker')
    offset = marker.end()
    cells = {}
    def declare(name, value):
        if name in cells:
            raise ValueError('duplicate cell declaration')
        cells[name] = value
    while match := BORROW_DECL.match(entry, offset):
        declare(match[2], Cell('borrowed', match[1].strip(), False))
        offset = match.end()
    while match := DECL.match(entry, offset):
        ctype, group, count, zero = match.groups()
        if int(count) <= 0 or (group in ('v', 'f') and zero):
            raise ValueError('invalid storage declaration')
        for i in range(int(count)):
            declare(f'{group}[{i}]', Cell(group, ctype.strip(), bool(zero)))
        offset = match.end()
    # The ARC-only prologue is intentionally different across layouts. It is
    # excluded, not executed or interpreted as ordinary initialization.
    if not entry.startswith('#ifdef SIRIUS_ARC_AUDIT\n', offset):
        raise ValueError('unexpected frame prologue')
    end = entry.find('\n#endif\n', offset)
    if end < 0:
        raise ValueError('unterminated ARC prologue')
    rest = entry[end + len('\n#endif\n'):]
    logical = {}
    count = None
    if reference:
        parameters = PARAMETERS.match(rest)
        if not parameters:
            raise ValueError('missing parameter annotation')
        count = int(parameters[1])
        rest = rest[parameters.end():]
        while match := MAP.match(rest):
            slot, cell = int(match[1]), match[2]
            if slot in logical or cell not in cells:
                raise ValueError('invalid logical slot declaration')
            logical[slot] = cell
            rest = rest[match.end():]
        if len(set(logical.values())) != len(logical) or set(logical.values()) != cells.keys():
            raise ValueError('dense reference is not one-to-one')
        if any(i not in logical for i in range(count)):
            raise ValueError('missing logical parameter')
    return cells, logical, count, rest


def shape(code):
    """Return exact non-cell text and ordered storage occurrences.

    Keep strings and comments opaque: a generated literal can contain text
    looking like a physical storage name. Whitespace is intentionally strict.
    """
    cells = []
    def replace(match):
        if match['cell'] is None:
            return match[0]
        cells.append(match['cell'])
        return '\x00'
    return TOKEN.sub(replace, code), cells


def infer_mapping(dense, reused, reference_cells, actual_cells, logical, mapping, fail):
    reference_shape, expected = shape(dense)
    actual_shape, actual = shape(reused)
    if reference_shape != actual_shape or len(expected) != len(actual):
        fail('non-storage C or operand occurrence differs')
    slots = set()
    for src, dst in zip(expected, actual):
        if src not in logical or dst not in actual_cells:
            fail(f'undeclared cell: {src} -> {dst}')
        old, new = reference_cells[src], actual_cells[dst]
        if (old.group, old.ctype) != (new.group, new.ctype):
            fail(f'incompatible physical cell: {src} -> {dst}')
        slot = logical[src]
        if mapping.setdefault(slot, dst) != dst:
            fail(f'inconsistent actual mapping for logical slot {slot}: {mapping[slot]} vs {dst}')
        slots.add(slot)
    return slots, len(actual)


def verify_occupancy(steps, mapping, cells, parameters, fail):
    """Independent forward may-occupant fixed point at basic-block entries.

    A read must see its logical ID on *every* incoming path. A managed cell
    cannot be overwritten by a different owning logical value even if that
    value is never read again. A release must see the intended ID or a known
    empty cell; a direct initialization must not destroy an owned value.
    """
    cell_names = list(cells)
    indexes = {name: i for i, name in enumerate(cell_names)}
    physical = {slot: indexes[name] for slot, name in mapping.items()}
    owning = {i for i, name in enumerate(cell_names) if cells[name].owning}
    state = [EMPTY if cells[name].zero else UNINIT for name in cell_names]
    for slot in range(parameters):
        if slot not in physical:
            fail('entry', f'unmapped parameter {slot}')
        p = physical[slot]
        if state[p] not in (EMPTY, UNINIT):
            fail('entry', f'overlapping parameters at {cell_names[p]}')
        state[p] = bit(slot)
    leaders = {0}
    for pc, step in enumerate(steps):
        if step.successors != (pc + 1,):
            leaders.update(step.successors)
            if pc + 1 < len(steps):
                leaders.add(pc + 1)
    starts = sorted(leaders)
    if not steps or starts[-1] >= len(steps):
        fail('entry', 'invalid CFG successors')
    ends = dict(zip(starts, starts[1:] + [len(steps)]))
    incoming = {0: tuple(state)}
    queue = deque([0])
    pending = {0}
    visits = 0
    def describe(mask):
        names = []
        if mask & UNINIT:
            names.append('uninitialized')
        if mask & EMPTY:
            names.append('empty')
        mask >>= 2
        while mask:
            low = mask & -mask
            names.append(str(low.bit_length() - 1))
            mask ^= low
        return '|'.join(names)
    while queue:
        start = queue.popleft()
        pending.remove(start)
        visits += 1
        state = list(incoming[start])
        for pc in range(start, ends[start]):
            step = steps[pc]
            def cell(slot):
                if slot not in physical:
                    fail(f'L{pc}', f'unmapped required logical slot {slot}')
                return physical[slot]
            def require(slot, allowed, reason):
                p = cell(slot)
                if state[p] & ~allowed:
                    fail(f'L{pc}', f'{reason}: {cell_names[p]} expected slot {slot}, possible occupants {describe(state[p])}')
                return p
            # Even a read-then-consume followed by a definition in the same
            # instruction may use both C lvalues (e.g. move then reset source).
            # The allocator promises distinct cells for simultaneous logical
            # effects, including implicit borrow owners and return cleanup.
            if not step.elided:
                slots = set(step.reads + step.consumes + step.cleanup)
                if step.dst >= 0:
                    slots.add(step.dst)
                touched = {}
                for slot in sorted(slots):
                    p = cell(slot)
                    if touched.setdefault(p, slot) != slot:
                        fail(f'L{pc}', f'overlapping instruction operands: {cell_names[p]} for slots {touched[p]} and {slot}')
            for slot in step.reads:
                require(slot, bit(slot), 'stale or uninitialized read')
            for slot in step.consumes:
                if step.elided:
                    # No physical write occurs. The same cell may now belong
                    # to some other logical slot; do not invalidate that cell.
                    if slot in physical and state[physical[slot]] & bit(slot):
                        fail(f'L{pc}', f'elided clear still owns logical slot {slot}')
                    continue
                p = require(slot, bit(slot) | EMPTY, 'consume of wrong occupant')
                state[p] = EMPTY
            if step.dst >= 0:
                slot = step.dst
                p = cell(slot)
                if p in owning:
                    allowed = (EMPTY | UNINIT) if step.initialize else (EMPTY | bit(slot))
                    require(slot, allowed, 'owning destination overwrite')
                state[p] = bit(slot)
            for slot in step.cleanup:
                p = require(slot, bit(slot) | EMPTY, 'return cleanup of wrong occupant')
                if p not in owning:
                    fail(f'L{pc}', 'return cleanup of non-owning cell')
                state[p] = EMPTY
            if not step.successors and step.reads:
                # ReturnTake has an explicit result read. Trap has no inputs
                # and terminates the process rather than unwinding the frame.
                for p in owning:
                    if state[p] & ~(EMPTY | UNINIT):
                        fail(f'L{pc}', f'unreleased owning cell {cell_names[p]}: {describe(state[p])}')
        for successor in steps[ends[start] - 1].successors:
            old = incoming.get(successor)
            updated = tuple(state) if old is None else tuple(a | b for a, b in zip(old, state))
            if old != updated:
                incoming[successor] = updated
                if successor not in pending:
                    queue.append(successor)
                    pending.add(successor)
    if incoming.keys() != ends.keys():
        fail('entry', 'unreachable annotated basic block')
    return len(starts), visits


def check(reference, candidate):
    if '/* S_SLOT_PARAMETERS ' not in reference or '/* S_SLOT_PARAMETERS ' in candidate:
        raise ValueError('expected dense --slot-audit C followed by ordinary reused C')
    if '#include "loan_probe.h"' in reference or '#include "loan_probe.h"' in candidate:
        raise ValueError('loan-instrumented C is not ordinary emission')
    exclusions = exclusion_counts(candidate)
    candidate, _ = scalar_reference(candidate)
    dense, reused = functions(reference), functions(candidate)
    # No layout changes are expected outside function definitions.
    if reference[:FUNCTION.search(reference).start()] != candidate[:FUNCTION.search(candidate).start()]:
        raise ValueError('C helper definitions differ')
    if MAIN.search(reference)[0] != MAIN.search(candidate)[0]:
        raise ValueError('C entry point differs')
    if len(dense) != len(reused):
        raise ValueError('function count differs')
    stats = dict(functions=len(dense), instructions=0, logical_slots=0, mapped_slots=0,
                 physical_cells=0, occurrences=0, reads=0, basic_blocks=0, block_visits=0,
                 **exclusions)
    for i, ((sig, body), (new_sig, new_body)) in enumerate(zip(dense, reused)):
        def fail(where, message):
            raise ValueError(f'f{i} {where}: {message}')
        if sig != new_sig:
            fail('entry', 'signature differs')
        entry, steps = blocks(body)
        new_entry, new_steps = blocks(new_body)
        if len(steps) != len(new_steps):
            fail('entry', 'instruction count differs')
        old_cells, logical, parameters, entry = entry_parts(entry, True)
        cells, _, _, new_entry = entry_parts(new_entry, False)
        reverse = {name: slot for slot, name in logical.items()}
        mapping = {}
        def pair(a, b, where):
            slots, count = infer_mapping(a, b, old_cells, cells, reverse, mapping,
                                         lambda message: fail(where, message))
            stats['occurrences'] += count
            return slots
        actual = pair(entry, new_entry, 'entry')
        if actual != set(range(parameters)) or sorted((reverse[c], int(p)) for c, p in PARAM_ASSIGN.findall(entry)) != [(p, p) for p in range(parameters)]:
            fail('entry', 'parameter assignments differ from logical parameter IDs')
        parsed = []
        for pc, (annotated, actual) in enumerate(zip(steps, new_steps)):
            step, text = step_metadata(annotated)
            parsed.append(step)
            where = f'L{pc}'
            referenced = pair(text, actual, where)
            effects = set(step.reads + step.consumes + step.cleanup)
            if step.dst >= 0:
                effects.add(step.dst)
            if not effects <= logical.keys() or not referenced <= effects:
                fail(where, 'native storage occurrence outside logical effects')
            if step.elided and (referenced or len(step.consumes) != 1 or step.reads or step.dst >= 0):
                fail(where, 'invalid elided clear')
            # Native labels/gotos must match logical edges; protected strings
            # cannot manufacture a goto. There is no fallthrough between MIR
            # blocks in generated C.
            targets = set(map(int, GOTO.findall(LITERAL.sub(' ', text))))
            if targets != set(step.successors) or any(t >= len(steps) for t in targets):
                fail(where, 'native CFG successors differ from logical effects')
            stats['reads'] += len(step.reads)
        nblocks, visits = verify_occupancy(parsed, mapping, cells, parameters, fail)
        stats['instructions'] += len(steps)
        stats['logical_slots'] += len(logical)
        stats['mapped_slots'] += len(mapping)
        stats['physical_cells'] += len(cells)
        stats['basic_blocks'] += nblocks
        stats['block_visits'] += visits
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dense_reference', type=Path)
    parser.add_argument('ordinary_reused', type=Path)
    args = parser.parse_args()
    print(check(args.dense_reference.read_text(encoding='utf-8'), args.ordinary_reused.read_text(encoding='utf-8')))


if __name__ == '__main__':
    main()
