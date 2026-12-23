#!/usr/bin/env python3
"""Optional string formatting across native ARC and MIR interpretation."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import BuildCache, compile_c, require_cc
from project_paths import normalize_newlines
from rewrite_paths import ENTRY, MODULES
from test_support import build_runtime, run_args as run


PROGRAM = r'''def show(value: Optional[string]) -> string
	return str(value)
def make() -> Optional[string]
	print(17)
	return string?("made")
def main(args: Array[string]) -> i64
	var value = read_text(args[!1])
	let snapshot = value
	let formatted = show(value)
	value = string?("replacement")
	print(formatted)
	print(str(snapshot))
	print(f"format: ${snapshot}")
	print(str(value))
	print(str(string?()))
	print(str(string?("")))
	print(str("ordinary"))
	print(f"call: ${make()}")
	return 0
'''


def escaped(data):
    result = bytearray(b'Some("')
    for byte in data:
        if byte in (34, 92):
            result.extend(b'\\' + bytes([byte]))
        elif byte < 32 or byte >= 127:
            result.extend(f'\\x{byte:02x}'.encode('ascii'))
        else:
            result.append(byte)
    return bytes(result) + b'")'


def main():
    cache = BuildCache(require_cc())
    compiler = cache.rewrite_driver('rewrite-optional-string-format', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / 'runtime.o'
        source, c_file, binary = (root / name for name in ('input.sirius', 'generated.c', 'program'))
        source.write_text(PROGRAM, encoding='utf-8')
        for flags in ([], ['--static-literals']):
            c_flags = ('-DSIRIUS_STATIC_STRINGS',) if flags else ()
            build_runtime(cache.cc, runtime, '-DSIRIUS_ARC_AUDIT', *c_flags)
            result = run(compiler, *flags, source, c_file)
            assert result.returncode == 0, ('compile', flags, result)
            compile_c(cache.cc, c_file, binary, runtime, extra_flags=c_flags)
            for content in (b'', b'hello "world"\\\n\0', b'caf\xc3\xa9 \xf0\x9f\x98\x80', bytes(range(256))):
                path = root / 'contents'
                path.write_bytes(content)
                formatted = escaped(content)
                expected = b'\n'.join((formatted, formatted, b'format: ' + formatted,
                                       b'Some("replacement")', b'None', b'Some("")', b'ordinary',
                                       b'17', b'call: Some("made")', b''))
                for command in ((binary, path), (compiler, '--interpret', source, '--', path)):
                    result = run(*command)
                    assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (flags, content, command, result)
            absent = root / 'missing'
            expected = b'None\nNone\nformat: None\nSome("replacement")\nNone\nSome("")\nordinary\n17\ncall: Some("made")\n'
            for command in ((binary, absent), (compiler, '--interpret', source, '--', absent)):
                result = run(*command)
                assert (result.returncode, normalize_newlines(result.stdout), result.stderr) == (0, expected, b''), (flags, command, result)
        source.write_text('def main() -> i64\n\tprint(str(Array[i64]?([1])))\n\treturn 0\n', encoding='utf-8')
        result = run(compiler, source, c_file)
        assert result.returncode == 1 and b'str(Optional[T])' in result.stderr, result
    print('PASS optional string formatting: native ARC, static literals, interpreter, byte coverage and invalid type')


if __name__ == '__main__':
    main()
