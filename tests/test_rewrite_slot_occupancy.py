#!/usr/bin/env python3
"""Independent physical occupancy and ordered native operand checks."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from check_rewrite_loan_operands import blocks, functions
from check_rewrite_slot_occupancy import Cell, Step, check, step_metadata, verify_occupancy
from project_paths import executable_path, normalize_newlines
from rewrite_paths import DRIVERS, SOURCE
from test_support import run_list
from test_rewrite_loan_audit import loan_fixtures

POLICIES = (('', '--reuse-slots'), ('--combined-drops', '--combined-reuse'))
SCALAR = 'def main() -> i64\n\tlet a = 41\n\tlet b = 99\n\tprint(a)\n\tprint(b)\n\treturn 0\n'
SCOPE_EXIT = '''def main() -> i64
\tvar total = 0
\tfor i in 0..3
\t\tlet current = [i + 11]
\t\tif i == 1
\t\t\t{exit_statement}
\t\ttotal += current[!0]
\tlet after = [31]
\tprint(total + after[!0])
\treturn 0
'''
ANNOTATIONS = re.compile(r'^/\* S_SLOT_(?:PARAMETERS|MAP|STEP) [^\n]* \*/\n', re.M)
ENV = dict(os.environ, SIRIUS_ARC_AUDIT_MIR_INTERVAL='1', SIRIUS_ARC_AUDIT_REPORT='1')


def rejects(action, message):
    try:
        action()
    except ValueError as exc:
        assert message in str(exc), exc
    else:
        raise AssertionError(f'accepted fault: {message}')


def alias_body(code, source, target):
    # Deliberately change *every* occurrence of a logical cell, not a single
    # operand. Declarations and ARC roots stay unchanged. This tests a wrong
    # but internally consistent allocation, rather than a mapping mismatch.
    start = code.index('S_MIR_LABEL(0);')
    assert source in code[start:] and target in code[start:]
    return code[:start] + code[start:].replace(source, target)


def control_flow_tests():
    def step(dst=-1, successors=(), reads=(), consumes=(), initialize=False, elided=False, cleanup=()):
        return Step(dst, successors, initialize, elided, reads, consumes, cleanup)

    cells = {f'v[{i}]': Cell('v', 'uint64_t', False) for i in range(2)}
    separate = {0: 'v[0]', 1: 'v[1]'}
    alias = {0: 'v[0]', 1: 'v[0]'}

    def fail(where, message):
        raise ValueError(f'{where}: {message}')

    # The first visit is valid; only the backedge introduces a stale logical
    # value at the header. Check a diamond with a clobber on one arm too.
    loop = [step(0, (1,)), step(successors=(2, 3), reads=(0,)),
            step(1, (1,)), step(reads=(0,), consumes=(0,))]
    join = [step(0, (1,)), step(successors=(2, 3), reads=(0,)),
            step(1, (3,)), step(reads=(0,), consumes=(0,))]
    for steps in (loop, join):
        verify_occupancy(steps, separate, cells, 0, fail)
        rejects(lambda: verify_occupancy(steps, alias, cells, 0, fail), 'stale or uninitialized read')
    # The same instruction cannot transfer between distinct logical values
    # in a single cell, even if an abstract read/consume/write order works.
    move = [step(0, (1,)), step(1, (2,), reads=(0,), consumes=(0,)),
            step(reads=(1,), consumes=(1,))]
    rejects(lambda: verify_occupancy(move, alias, cells, 0, fail), 'overlapping instruction operands')

    owners = {'s[0]': Cell('s', 'S_String *', False)}
    mapping = {0: 's[0]', 1: 's[0]'}
    # An empty clear is not a physical write. It must not kill the new
    # occupant. An actual clear on an uninitialized cell is invalid.
    valid = [step(0, (1,), initialize=True), step(successors=(2,), consumes=(0,), reads=(0,)),
             step(1, (3,), initialize=True), step(successors=(4,), consumes=(0,), elided=True),
             step(reads=(1,), consumes=(1,))]
    verify_occupancy(valid, mapping, owners, 0, fail)
    invalid = [step(successors=(1,), consumes=(0,)), step(1, (2,), initialize=True),
               step(reads=(1,), consumes=(1,))]
    rejects(lambda: verify_occupancy(invalid, mapping, owners, 0, fail), 'consume of wrong occupant')
    # A conditional owner release can use an actually initialized empty cell
    # on the branch that never acquired a logical value.
    conditional = [step(successors=(1, 2)), step(0, (2,), initialize=True),
                   step(successors=(3,), consumes=(0,)), step(1, (4,), initialize=True),
                   step(reads=(1,), consumes=(1,))]
    zeroed = {'s[0]': Cell('s', 'S_String *', True)}
    verify_occupancy(conditional, mapping, zeroed, 0, fail)
    rejects(lambda: verify_occupancy(conditional, mapping, owners, 0, fail), 'consume of wrong occupant')
    print('PASS independent occupancy: loop backedge, join, intra-instruction alias, elided clear and conditional initialization')


def omit_scope_exit_reset(reference, reused):
    _, dense_body = functions(reference)[0]
    _, reused_body = functions(reused)[0]
    _, dense_blocks = blocks(dense_body)
    _, reused_blocks = blocks(reused_body)
    steps = [step_metadata(block)[0] for block in dense_blocks]

    # The taken exit reaches a reset directly. The other arm reads the
    # current array before dropping it, then the post-loop array reuses it.
    reset = re.compile(r'^store_array\(&(a\[\d+\]), \(S_Array_i64 \*\)\{0\}\);\n')
    exits = [(target, match[1]) for step in steps if len(step.successors) == 2
             for target in step.successors if (match := reset.match(reused_blocks[target]))]
    [(pc, cell)] = exits
    reads = [(step.reads[0], match[1]) for step, code in zip(steps, reused_blocks)
             if (match := re.search(r'\bs_array_i64_read_cell\((a\[\d+\]),', code))]
    [(current, current_cell), (after, after_cell)] = reads
    assert current != after and current_cell == after_cell == cell, (exits, reads)
    assert steps[pc].consumes == (current,) and steps[pc].reads in ((), (current,)), steps[pc]

    # Give both versions the same missing reset so the comparison reaches
    # the occupancy analysis. Keep the MIR label and its successor intact.
    annotation, dense_code = dense_blocks[pc].split('\n', 1)
    fields = annotation.split(';')
    fields[5:7] = ['', '']
    assert reset.match(dense_code), dense_code
    label = f'S_MIR_LABEL({pc});\n'
    missing_dense = ';'.join(fields) + '\n' + reset.sub('', dense_code, count=1)
    missing_reused = reset.sub('', reused_blocks[pc], count=1)
    return (reference.replace(label + dense_blocks[pc], label + missing_dense, 1),
            reused.replace(label + reused_blocks[pc], label + missing_reused, 1))


def main():
    control_flow_tests()
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    runtime = cache.runtime(ARC_FLAGS)
    with tempfile.TemporaryDirectory(prefix='sirius-slot-occupancy-') as td:
        root = Path(td)
        generated, modified = root / 'generated.c', root / 'modified.c'
        binary = executable_path(root / 'program')

        def emit(source, mode='', audit=False):
            run_list([compiler, *(['--slot-audit'] if audit else []), *([mode] if mode else []), source, generated], check=True)
            return generated.read_text(encoding='utf-8')

        fixtures = [source for source, _ in loan_fixtures(root)]
        fixtures += [DRIVERS / f'{name}.sirius' for name in (
            'loan_scopes', 'scope_drops', 'edge_drops', 'collection_extract_take',
            'collection_update_take', 'field_take', 'field_replace', 'scalar_projection',
            'repeated_take', 'repeated_insert', 'optional_default_take', 'rewrap_take',
            'multi_take', 'return_ownership', 'early_drops', 'consuming_updates')]
        for source in fixtures:
            for dense, reuse in POLICIES:
                reference = emit(source, dense, True)
                plain = emit(source, dense)
                assert ANNOTATIONS.sub('', reference) == plain, source
                stats = check(reference, emit(source, reuse))
                assert stats['instructions'] > 0 and stats['mapped_slots'] > 0, stats
            print(f'PASS both reused layouts: {source.name}', flush=True)

        scope_exit = root / 'scope_exit.sirius'
        for statement, expected in (('continue', b'55\n'), ('break', b'42\n')):
            scope_exit.write_text(SCOPE_EXIT.format(exit_statement=statement), encoding='utf-8')
            reference = emit(scope_exit, '--combined-drops', True)
            dense = emit(scope_exit, '--combined-drops')
            reused = emit(scope_exit, '--combined-reuse')
            assert ANNOTATIONS.sub('', reference) == dense
            check(reference, reused)
            bad_reference, bad_reused = omit_scope_exit_reset(reference, reused)
            rejects(lambda: check(bad_reference, bad_reused), 'owning destination overwrite')
            for code in (dense, reused):
                modified.write_text(code, encoding='utf-8')
                compile_c(cache.cc, modified, binary, runtime, extra_flags=ARC_FLAGS)
                result = subprocess.run([binary], env=ENV, capture_output=True, timeout=30)
                assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
                    0, expected, b'Sirius ARC audit: clean exit\n'), (statement, result)
            print(f'PASS {statement} releases the scoped array before reusing its cell; occupancy rejects a missing reset')

        scalar = root / 'scalar.sirius'
        scalar.write_text(SCALAR, encoding='utf-8')
        reference, plain = emit(scalar, audit=True), emit(scalar)
        check(reference, plain)
        assert 'v[1] = v[0];' in plain and 'v[3] = v[2];' in plain
        wrong = alias_body(plain, 'v[3]', 'v[1]')
        rejects(lambda: check(reference, wrong), 'stale or uninitialized read')
        modified.write_text(wrong, encoding='utf-8')
        compile_c(cache.cc, modified, binary, runtime, extra_flags=ARC_FLAGS)
        result = subprocess.run([binary], env=ENV, capture_output=True, timeout=30)
        assert (result.returncode, normalize_newlines(result.stdout), normalize_newlines(result.stderr)) == (
            0, b'99\n99\n', b'Sirius ARC audit: clean exit\n'), result
        print('PASS consistently aliased scalar produces wrong initialized output and passes exact ARC, rejected by occupancy')

        owner = root / 'owner.sirius'
        owner.write_text('def main() -> i64\n\tlet a = "left"\n\tlet b = "right"\n\tprint(a)\n\tprint(b)\n\treturn 0\n', encoding='utf-8')
        reference, plain = emit(owner, audit=True), emit(owner)
        wrong = alias_body(plain, 's[1]', 's[0]')
        rejects(lambda: check(reference, wrong), 'owning destination overwrite')
        print('PASS consistently aliased owning cells rejected before any subsequent read')

        ordered = root / 'ordered.sirius'
        ordered.write_text('def main() -> i64\n\tlet a = 41\n\tlet b = 99\n\tprint(a - b)\n\tprint(a + a)\n\tprint(a / b)\n\treturn 0\n', encoding='utf-8')
        reference, plain = emit(ordered, audit=True), emit(ordered)
        sub = re.search(r'^(v\[\d+\]) = (v\[\d+\]) - (v\[\d+\]);$', plain, re.M)
        assert sub and sub[2] != sub[3]
        swapped = f'{sub[1]} = {sub[3]} - {sub[2]};'
        rejects(lambda: check(reference, plain.replace(sub[0], swapped, 1)), 'inconsistent actual mapping')
        add = re.search(r'^(v\[\d+\]) = (v\[\d+\]) \+ (v\[\d+\]);$', plain, re.M)
        assert add
        missing = f'{add[1]} = {add[2]};'
        rejects(lambda: check(reference, plain.replace(add[0], missing, 1)), 'non-storage C or operand occurrence differs')
        # Division uses the same denominator in its guards and expression.
        # Substitute only one occurrence, while leaving the other appearances
        # and the overall set of physical cell names intact.
        division = re.search(r'^if \(signed_value\((v\[\d+\])\) == 0\) s_panic\("division by zero"\);$', plain, re.M)
        assert division
        operands = re.search(r'^v\[\d+\] = signed_value\((v\[\d+\])\) / signed_value\((v\[\d+\])\);$', plain, re.M)
        assert operands and operands[2] == division[1] and operands[1] != operands[2]
        wrong_guard = division[0].replace(division[1], operands[1])
        rejects(lambda: check(reference, plain.replace(division[0], wrong_guard, 1)), 'inconsistent actual mapping')
        print('PASS wrong ordered operand, missing operand, and wrong repeated occurrence rejected')

        # All normal source and module CLI flags retain their meanings. The
        # annotations are available only for sparse, non-reused emission.
        for mode in ('--reuse-slots', '--combined-reuse', '--scope-drops', '--conservative-ownership'):
            result = run_list([compiler, '--slot-audit', mode, scalar, generated])
            assert result.returncode == 1 and b'slot audit requires dense' in result.stderr, result
        if os.environ.get('SIRIUS_TEST_SLOT_AUDIT_FULL') == '1':
            for dense, reuse in (('--compile-modules', '--compile-modules-reuse-slots'),
                                 ('--compile-modules-combined-drops', '--compile-modules-combined-reuse')):
                run_list([compiler, '--slot-audit', dense, SOURCE, 'main', generated], check=True, timeout=240)
                reference = generated.read_text(encoding='utf-8')
                run_list([compiler, reuse, SOURCE, 'main', generated], check=True, timeout=240)
                print(f'PASS full compiler {reuse}: {check(reference, generated.read_text(encoding="utf-8"))}', flush=True)


if __name__ == '__main__':
    main()
