#!/usr/bin/env python3
"""Round-trip versioned literal link metadata through Sirius and the filesystem."""
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import ARC_FLAGS, BuildCache, compile_c, compiler_override, require_cc
from project_paths import executable_path
from rewrite_paths import DRIVERS, MODULES
from test_support import run_command


def read_metadata(path):
    data = path.read_bytes()
    header = b'sirius-literal-unit-v1\n'
    assert data.startswith(header)
    pos = len(header)
    entries = []
    while data[pos:pos + 1] != b'!':
        flag = data[pos:pos + 1]
        assert flag in (b'd', b'r', b'b')
        pos += 1
        fields = []
        for _ in range(2):
            colon = data.index(b':', pos)
            length = int(data[pos:colon])
            pos = colon + 1
            fields.append(data[pos:pos + length])
            pos += length
        entries.append((flag, *fields))
    assert pos == len(data) - 1
    return entries


def write_path_list(path, entries):
    with path.open('wb') as stream:
        stream.write(b'sirius-literal-paths-v1\n')
        for entry in entries:
            data = os.fsencode(entry)
            stream.write(str(len(data)).encode('ascii') + b':' + data)
        stream.write(b'!')


def function_tokens(data):
    header = b'sirius-function-unit-v1\n'
    assert data.startswith(header) and data.endswith(b'!')
    values = []
    pos = len(header)
    while pos < len(data) - 1:
        colon = data.index(b':', pos)
        length = int(data[pos:colon])
        pos = colon + 1
        values.append(data[pos:pos + length])
        pos += length
    assert pos == len(data) - 1
    return values


def function_wire(values):
    return b'sirius-function-unit-v1\n' + b''.join(
        str(len(value)).encode('ascii') + b':' + value for value in values) + b'!'


def main():
    cache = BuildCache(require_cc())
    compiler = compiler_override() or cache.rewrite_compiler()
    with tempfile.TemporaryDirectory(prefix='sirius-link-metadata-') as td:
        root = Path(td)
        for module in MODULES:
            shutil.copyfile(module, root / module.name)
        shutil.copyfile(DRIVERS / 'link_metadata.sirius', root / 'Main.sirius')
        source = root / 'generated.c'
        binary = executable_path(root / 'native')
        compiled = run_command([compiler, '--compile-modules', root, 'Main', source], capture_output=True, timeout=180)
        assert compiled.returncode == 0, compiled
        for flags in ((), ARC_FLAGS):
            compile_c(cache.cc, source, binary, cache.runtime(flags), extra_flags=flags)
            saved = root / 'literals.metadata'
            arbitrary = root / 'arbitrary.bin'
            arbitrary.write_bytes(b'\x80invalid')
            with patch.dict(os.environ, {'SIRIUS_ARC_AUDIT_ROOT_INTERVAL': '1', 'SIRIUS_ARC_AUDIT_MIR_INTERVAL': '1'}):
                result = run_command([binary, saved, arbitrary], capture_output=True, timeout=90)
            assert (result.returncode, result.stdout, result.stderr) == (0, b'', b''), (flags, result)
            assert b'line\n:a\0\xc3\xa9' in saved.read_bytes()
            functions = Path(str(saved) + '.functions')
            original = functions.read_bytes()
            checked = run_command([binary, '--functions', functions], capture_output=True, timeout=90)
            assert checked.returncode == 0, checked
            values = function_tokens(original)
            assert values[0] == b'4' and values[21] == b'4' and values[27].startswith(b'sf1_')
            malformed = root / 'bad.functions'
            # Descriptor kind, integer framing, type index, origin, symbol,
            # handle, boolean flags, signature, and direct dependency target.
            for index, value in ((0, b'999999999999999999999999'), (1, b'z'),
                                 (2, b'-2'), (3, b'0'), (23, b'x'),
                                 (24, b''), (27, b'forged'), (28, b'0'),
                                 (29, b'2'), (33, b'999'), (34, b'2'),
                                 (37, b'999')):
                changed = values.copy()
                changed[index] = value
                malformed.write_bytes(function_wire(changed))
                rejected = run_command([binary, '--functions', malformed], capture_output=True, timeout=90)
                assert rejected.returncode == 25, (index, value, rejected)
            for data in (original[:-1], original + b'x', b'sirius-function-unit-v1\n1:\x80!'):
                malformed.write_bytes(data)
                rejected = run_command([binary, '--functions', malformed], capture_output=True, timeout=90)
                assert rejected.returncode == 25, rejected
        # Compare persisted facts to emitted declarations and definitions,
        # including a foreign-call wrapper assigned to the entry unit.
        sources = root / 'fixture'
        sources.mkdir()
        (sources / 'Main.sirius').write_text(
            'import Lib alias L\nimport Empty alias E\n'
            'def main() -> i64\n\tprint(L.label())\n\tprint(L.foreign())\n'
            '\tprint("shared")\n\tprint("line\\n:a\\0é")\n\treturn 0\n', encoding='utf-8')
        (sources / 'Lib.sirius').write_text(
            'inline C """static int64_t identity(int64_t x) { return x; }"""\n'
            'extern C def identity(x: i64) -> i64\n'
            'export def label() -> string\n\treturn "shared"\n'
            'export def foreign() -> string\n\tlet x = identity(1)\n\treturn "foreign"\n', encoding='utf-8')
        (sources / 'Empty.sirius').write_text('export def value() -> i64\n\treturn 7\n', encoding='utf-8')
        split = root / 'split.c'
        for static in (False, True):
            run_command([compiler, '--split-modules', *(['--static-literals'] if static else []),
                         '--compile-modules', sources, 'Main', split],
                        capture_output=True, check=True, timeout=180)
            manifest = Path(str(split) + '.modules').read_text(encoding='utf-8').splitlines()
            bodies = {owner: Path(str(split) + suffix) for owner, suffix in (row.split('\t') for row in manifest)}
            pool = Path(str(split) + '.literals.c')
            consumers = [split, *bodies.values()]
            paths = [Path(str(unit) + '.literal-meta') for unit in (*consumers, pool)]
            decoded = [read_metadata(path) for path in paths]
            for unit, entries in zip(consumers, decoded):
                names = re.findall(rb'^extern S_String (sl1_\w+);$', unit.read_bytes(), re.MULTILINE)
                assert {name for flag, name, value in entries if flag == b'r'} == set(names)
                assert all(flag == b'r' for flag, _, _ in entries)
            pool_names = re.findall(rb'^S_String (sl1_\w+) = ', pool.read_bytes(), re.MULTILINE)
            assert {name for flag, name, value in decoded[-1] if flag == b'd'} == set(pool_names)
            assert all(flag == b'd' for flag, _, _ in decoded[-1])
            assert not read_metadata(Path(str(bodies['Empty']) + '.literal-meta'))
            if static:
                assert {value for _, _, value in decoded[-1]} == {b'shared', b'foreign', b'line\n:a\0\xc3\xa9'}
                assert not decoded[0]
                assert {value for _, _, value in read_metadata(Path(str(bodies['Lib']) + '.literal-meta'))} == {b'shared', b'foreign'}
                assert {value for _, _, value in read_metadata(Path(str(bodies['Main']) + '.literal-meta'))} == {b'shared', b'line\n:a\0\xc3\xa9'}
            else:
                assert all(not entries for entries in decoded)
            verified = run_command([binary, '--files', *paths], capture_output=True, timeout=90)
            assert (verified.returncode, verified.stdout, verified.stderr) == (0, b'', b''), verified
            copied_pool = root / 'pool café.literal-meta'
            copied_pool.write_bytes(paths[-1].read_bytes())
            path_list = root / 'metadata paths'
            write_path_list(path_list, [*paths[:-1], copied_pool])
            checked = run_command([compiler, '--check-literal-metadata', path_list], capture_output=True, timeout=90)
            assert (checked.returncode, checked.stdout, checked.stderr) == (0, b'', b''), checked
            if static:
                missing = run_command([binary, '--files', *paths[:-1]], capture_output=True, timeout=90)
                duplicate = run_command([binary, '--files', *paths, paths[-1]], capture_output=True, timeout=90)
                assert missing.returncode == duplicate.returncode == 23
                bad = root / 'bad.literal-meta'
                original = paths[-1].read_bytes()
                bad.write_bytes(original.replace(b'foreign', b'forgery'))
                assert bad.read_bytes() != original
                invalid = run_command([binary, '--files', *paths[:-1], bad], capture_output=True, timeout=90)
                assert invalid.returncode == 22
                for entries, diagnostic in ((paths[:-1], b'missing static literal definition'),
                                             ([*paths, copied_pool], b'duplicate static literal definition'),
                                             ([*paths[:-1], bad], b'invalid static literal identity'),
                                             ([*paths[:-1], root / 'missing'], b'cannot read literal metadata'),
                                             ([paths[0], paths[0]], b'invalid literal metadata path list')):
                    write_path_list(path_list, entries)
                    checked = run_command([compiler, '--check-literal-metadata', path_list], capture_output=True, timeout=90)
                    assert checked.returncode != 0 and diagnostic in checked.stderr, checked
                for data in (b'', b'sirius-literal-paths-v2\n!', b'sirius-literal-paths-v1\n!',
                             b'sirius-literal-paths-v1\n2:a', b'sirius-literal-paths-v1\n1:\x00!',
                             b'sirius-literal-paths-v1\n1:a!trailing'):
                    path_list.write_bytes(data)
                    checked = run_command([compiler, '--check-literal-metadata', path_list], capture_output=True, timeout=90)
                    assert checked.returncode != 0, (data, checked)
    print('PASS literal and function metadata round-trip, malformed input, reconciliation, native and ARC')


if __name__ == '__main__':
    main()
