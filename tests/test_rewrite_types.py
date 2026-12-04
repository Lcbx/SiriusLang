#!/usr/bin/env python3
"""Check canonical optional descriptors, table validation and opaque type IDs."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from build_support import BuildCache, C_FLAGS, execute, require_cc
from project_paths import executable_path, normalize_newlines
from rewrite_paths import ENTRY, MODULES as REWRITE_MODULES, DRIVERS, RUNTIME, RUNTIME_C, compile_rewrite_c


def run(command):
	return subprocess.run(command, capture_output=True, timeout=60)


def main() -> None:
	cache = BuildCache(require_cc())
	override = os.environ.get('SIRIUS_REWRITE_COMPILER')
	compiler = Path(override) if override else cache.rewrite_driver('restart-compiler', ENTRY, extra_modules=REWRITE_MODULES)
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory)
		audit_runtime = root / 'audit-runtime.o'
		execute([cache.cc, *C_FLAGS, '-DSIRIUS_ARC_AUDIT', '-I', str(RUNTIME), '-c', str(RUNTIME_C), '-o', str(audit_runtime)])
		# Audit the rewrite's own generated code and runtime, not the legacy
		# seed's ownership implementation. R1 remains the default builder.
		for module in REWRITE_MODULES:
			shutil.copyfile(module, root / module.name)
		shutil.copyfile(DRIVERS / 'type_test_driver.sirius', root / 'Main.sirius')
		driver_c = root / 'driver.c'
		execute([str(compiler), '--compile-modules', str(root), 'Main', str(driver_c)])
		native = executable_path(root / 'driver')
		audited = executable_path(root / 'audited-driver')
		compile_rewrite_c(cache.cc, driver_c, native, RUNTIME_C)
		compile_rewrite_c(cache.cc, driver_c, audited, audit_runtime)
		# Audit canonical-type verification before checking generated programs.
		result = run([str(audited)])
		assert result.returncode == 0 and not result.stdout and not result.stderr, result
		outputs = []
		commands = [[str(native)], [str(audited)]]
		for index, command in enumerate(commands):
			generated = root / f'output{index}.c'
			result = run(command + [str(generated)])
			assert result.returncode == 0 and not result.stdout and not result.stderr, (index, result)
			outputs.append(generated.read_bytes())
			binary = executable_path(root / f'program{index}')
			compile_rewrite_c(cache.cc, generated, binary, audit_runtime)
			result = run([str(binary)])
			assert result.returncode == 0 and normalize_newlines(result.stdout) == b'97\n' and not result.stderr, (index, result)
		assert outputs[0] == outputs[1], 'audited driver changes generated C'
	print('PASS canonical optional types: interning, nesting, CoW snapshots, malformed tables, reordered IDs; native and ARC', flush=True)


if __name__ == '__main__':
	main()
