#!/usr/bin/env python3
"""Persisted split dispatcher requirements, cases, and audit agreement."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compiler_override, require_cc
from test_link_metadata import write_path_list
from test_split_dispatch import LIBRARY, BODY
from test_support import run_command

HEADER = b'sirius-dispatch-unit-v1\n'


def read_facts(path):
    data = path.read_bytes()
    assert data.startswith(HEADER) and data.endswith(b'!')
    pos = len(HEADER)
    tokens = []
    while pos < len(data) - 1:
        colon = data.index(b':', pos)
        length = int(data[pos:colon])
        pos = colon + 1
        tokens.append(data[pos:pos + length])
        pos += length
    assert pos == len(data) - 1
    pos = 0
    audit = tokens[pos]
    count = int(tokens[pos + 1])
    pos += 2
    entries = []
    for _ in range(count):
        length = int(tokens[pos + 1])
        end = pos + 4 + length
        entries.append(tokens[pos:end])
        pos = end
    count = int(tokens[pos])
    pos += 1
    values = [tokens[pos + 2 * i:pos + 2 * i + 2] for i in range(count)]
    pos += 2 * count
    count = int(tokens[pos])
    pos += 1
    cases = []
    for _ in range(count):
        length = int(tokens[pos + 1])
        end = pos + 3 + length
        cases.append(tokens[pos:end])
        pos = end
    assert pos == len(tokens)
    return audit, entries, values, cases


def write_facts(path, facts):
    audit, entries, values, cases = facts
    fields = [audit, str(len(entries)).encode(), *(item for row in entries for item in row),
              str(len(values)).encode(), *(item for row in values for item in row),
              str(len(cases)).encode(), *(item for row in cases for item in row)]
    path.write_bytes(HEADER + b''.join(str(len(v)).encode() + b':' + v for v in fields) + b'!')


def main():
    compiler = compiler_override() or BuildCache(require_cc()).rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-dispatch-metadata-') as td:
        root = Path(td)
        (root / 'Main.sirius').write_text('import Lib alias L\n' + BODY, encoding='utf-8')
        (root / 'Lib.sirius').write_text(LIBRARY, encoding='utf-8')
        generated = root / 'generated.c'
        paths = root / 'paths'
        for audit in (False, True):
            flags = ['--loan-audit'] if audit else []
            run_command([compiler, '--split-modules', *flags, '--compile-modules', root, 'Main', generated],
                        capture_output=True, check=True, timeout=180)
            manifest = Path(str(generated) + '.modules').read_text(encoding='utf-8').splitlines()
            units = [generated, *(Path(str(generated) + row.split('\t')[1]) for row in manifest)]
            write_path_list(paths, units)
            command = [compiler, *flags, '--check-dispatch-metadata', paths]
            def check(expected=None):
                result = run_command(command, capture_output=True, timeout=90)
                if expected is None:
                    assert result.returncode == 0, result
                else:
                    assert result.returncode != 0 and expected in result.stderr, result
            check()
            owner = Path(str(generated) + '.dispatch.c.dispatch-meta')
            original = owner.read_bytes()
            owner_facts = read_facts(owner)
            assert owner_facts[1] and len(owner_facts[3]) >= 2, owner_facts
            assert sum(len(read_facts(Path(str(unit) + '.dispatch-meta'))[2]) for unit in units) >= 2
            assert Path(str(generated) + '.dispatch.c').read_bytes().count(b'case UINT64_C(') == len(owner_facts[3])
            a, entries, values, cases = owner_facts
            for changed, diagnostic in (
                    ((a, [], values, []), b'missing dispatch definition'),
                    ((a, entries + [entries[0]], values, cases), b'duplicate dispatch metadata'),
                    ((a, entries, values, cases[:-1]), b'missing dispatcher target case'),
                    ((a, entries, values, cases + [cases[0]]), b'duplicate dispatcher case'),
                    ((a, entries, values, [[b'999999', *cases[0][1:]], *cases[1:]]), b'invalid dispatcher case'),
                    ((b'0' if audit else b'1', entries, values, cases), b'invalid dispatcher metadata')):
                write_facts(owner, changed)
                check(diagnostic)
            for corrupt in (b'', original[:-1], original + b'x', HEADER + b'1:2!'):
                owner.write_bytes(corrupt)
                check(b'invalid dispatcher metadata')
            owner.write_bytes(original)
            consumer = next(Path(str(unit) + '.dispatch-meta') for unit in units
                            if read_facts(Path(str(unit) + '.dispatch-meta'))[1])
            consumer_original = consumer.read_bytes()
            a, entries, values, cases = read_facts(consumer)
            write_facts(consumer, (a, entries + [entries[0]], values, cases))
            check(b'duplicate dispatch metadata')
            write_facts(consumer, (b'0' if audit else b'1', entries, values, cases))
            check(b'invalid dispatch unit metadata')
            consumer.unlink()
            check(b'cannot read dispatch metadata')
            consumer.write_bytes(consumer_original)
            check()
            reference = next(Path(str(unit) + '.dispatch-meta') for unit in units
                             if read_facts(Path(str(unit) + '.dispatch-meta'))[2])
            reference_original = reference.read_bytes()
            a, entries, values, cases = read_facts(reference)
            write_facts(reference, (a, entries, [[values[0][0], b'999999'], *values[1:]], cases))
            check(b'invalid function reference metadata')
            reference.write_bytes(reference_original)
            check()
    print('PASS persisted dispatcher requirements, cases, audit and malformed facts')


if __name__ == '__main__':
    main()
