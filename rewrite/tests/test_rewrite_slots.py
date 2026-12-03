#!/usr/bin/env python3
"""Dense C storage, independent of source lowering, with sparse typed IR slots."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c


def run(command):
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=240)
    assert result.returncode == 0 and not result.stderr, result
    return result


def check_layout(body, expected, returns):
    # Count declarations, not references. Each physical class must have its
    # exact population; all numeric references must be dense and in bounds.
    declarations = re.findall(r'^.*\b([vdsab]|[rou]\d+)\[(\d+)\](?: = \{0\})?; \(void\)\1;$', body, re.M)
    counts = {name: int(count) for name, count in declarations}
    assert len(counts) == len(declarations), declarations
    actual = sorted((name[0], count) for name, count in counts.items())
    assert actual == sorted(expected), (actual, expected)
    # Include parameter stores before the first label, but not declarations.
    instructions = re.sub(r'^.*; \(void\)(?:[vdsab]|[rou]\d+);$', '', body, flags=re.M)
    for name, count in counts.items():
        indices = {int(i) for i in re.findall(rf'\b{name}\[(\d+)\]', instructions)}
        assert indices == set(range(count)), (name, count, indices)
        cleanup = re.findall(rf'for \(size_t i = 0; i < (\d+); \+\+i\) [^\n]*\({name}\[i\]\);', instructions)
        assert cleanup == ([str(count)] * returns if name != 'v' else []), (name, cleanup)


def main():
    cache = BuildCache(require_cc())
    override = os.environ.get('SIRIUS_REWRITE_COMPILER')
    compiler = Path(override) if override else cache.native_driver('restart-compiler', ENTRY, extra_modules=MODULES)
    with tempfile.TemporaryDirectory(prefix='rewrite-slots-') as tmp:
        root = Path(tmp)
        for path in MODULES:
            shutil.copyfile(path, root / path.name)
        shutil.copyfile(DRIVERS / 'slot_test_driver.sirius', root / 'Main.sirius')
        driver_c = root / 'driver.c'
        driver = executable_path(root / 'driver')
        generated = root / 'generated.c'
        program = executable_path(root / 'program')
        audited = root / 'runtime.o'
        execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audited)])
        run([compiler, '--compile-modules', root, 'Main', driver_c])
        compile_rewrite_c(cache.cc, driver_c, driver, RUNTIME_C)
        run([driver, generated])
        code = generated.read_text()
        original = generated.read_bytes()
        run([driver, generated])
        assert generated.read_bytes() == original
        functions = re.split(r'^static inline [^\n]+\bf\d+\([^\n]*\) \{\n', code, flags=re.M)
        assert len(functions) == 3, len(functions)
        # Both return edges transfer their parameter slot directly.
        check_layout(functions[1], [('v', 2), ('s', 2)], 2)
        check_layout(functions[2], [('v', 3), ('s', 3), ('a', 1), ('b', 2), ('d', 2), ('r', 1), ('r', 1), ('o', 1), ('o', 1), ('u', 1)], 1)
        compile_rewrite_c(cache.cc, generated, program, audited)
        result = run([program])
        assert normalize_newlines(result.stdout) == b'old\nnew\ntrue\nnew\n', result
    print('PASS dense C slots: sparse typed IR, all storage classes, parameters, two returns, deterministic C and ARC-audited native execution')


if __name__ == '__main__':
    main()
