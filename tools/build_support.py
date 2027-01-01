#!/usr/bin/env python
"""Shared, content-addressed C build cache for Sirius test runners.

The compiler seed, runtime object and compiled Sirius test drivers are stored in
.build/cache. Independent test fixtures still use isolated temporary directories.
"""
import argparse
import atexit
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable

from project_paths import ROOT, executable_path, normalize_newlines

BUILD = ROOT / '.build' / 'cache'
C_FLAGS = ('-std=c11', '-O0', '-Wall', '-Wextra', '-Werror', '-pedantic')
# Windows PE executables default to a small stack; self-hosting needs more.
# MSVC link.exe and MinGW GNU ld use different flags. Include the math library
# only where it is separate from the C runtime (not with the MSVC/UCRT target).
def link_flags(cc: str, *, stack_reserve_bytes: int = 16 * 1024 * 1024) -> tuple[str, ...]:
	if sys.platform != 'win32':
		return ('-lm',)
	target = execute([cc, '-dumpmachine']).stdout.strip().lower()
	if 'msvc' in target:
		return ('-Xlinker', f'/STACK:{stack_reserve_bytes}')
	if 'mingw' in target or 'windows-gnu' in target:
		return (f'-Wl,--stack,{stack_reserve_bytes}', '-lm', '-lshell32')
	raise RuntimeError(f'Unsupported Windows C compiler target: {target!r}')


def options(parser: argparse.ArgumentParser) -> None:
	parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1),
		help='parallel test cases (default: min(4, CPU count); 1 for debugging)')
	parser.add_argument('--rebuild', action='store_true',
		help='clear cached binaries/objects before building')


def validate_jobs(jobs: int) -> int:
	if jobs < 1:
		raise SystemExit('--jobs must be >= 1')
	return jobs


def copy_binary(source: Path, output: Path) -> Path:
	"""Publish a cached executable without copying it onto itself."""
	output.parent.mkdir(parents=True, exist_ok=True)
	if source.resolve() != output.resolve():
		shutil.copy2(source, output)
	return output


def resolve_executable(name: str | Path) -> Path:
	"""Resolve PATH names and explicit paths without changing the invoked basename."""
	found = shutil.which(os.fspath(name))
	if found is None:
		raise SystemExit(f'Executable not found or not executable: {name}')
	return Path(os.path.abspath(found))


def require_cc(requested: str | None = None) -> str:
	"""Explicit selection wins over CC; a bad selection never silently falls back."""
	requested = requested or os.environ.get('CC')
	if requested:
		return str(resolve_executable(requested))
	for name in ('gcc', 'clang', 'cc'):
		if shutil.which(name):
			return str(resolve_executable(name))
	raise SystemExit('A C11 compiler (gcc, clang or cc) is required')


# Only registered compiler executables have the Sirius CLI. Native test drivers
# can also take .c paths as inputs/outputs; never infer their protocol from a suffix.
_compilers: set[Path] = set()
_audited_compilers: set[Path] = set()
ARC_FLAGS = ('-DSIRIUS_ARC_AUDIT',)
ARC_REPORT = 'Sirius ARC audit: clean exit'
_override_cache: tempfile.TemporaryDirectory | None = None


def register_compiler(path: Path, *, audited: bool = False) -> Path:
	path = Path(path).absolute()
	_compilers.add(path.resolve())
	if audited:
		_audited_compilers.add(path.resolve())
	return path


def compiler_override() -> Path | None:
	name = os.environ.get('SIRIUS_COMPILER') or os.environ.get('SIRIUS_REWRITE_COMPILER')
	return register_compiler(resolve_executable(name), audited=os.environ.get('SIRIUS_COMPILER_AUDIT') == '1') if name else None


_OWNERSHIP_OPTIONS = ('--conservative-ownership', '--scope-drops', '--reuse-slots', '--combined-drops', '--combined-reuse')
_MODULE_OPTIONS = ('--compile-modules', *('--compile-modules' + option[1:] for option in _OWNERSHIP_OPTIONS))
_MODULE_SUFFIX = re.compile(r'\.module\.(?:(?:0|[1-9][0-9]*)|m1_(?:0|[1-9][0-9]*)(?:_(?:0|[1-9][0-9]*)){3})\.c\Z', re.ASCII)


def _owner_suffix(owner: str) -> str:
	"""Mirror the compiler's domain-separated, byte-framed owner identity."""
	encoded = owner.encode('utf-8')
	frame = b'sirius-module-file-v1;' + str(len(encoded)).encode() + b':' + encoded
	values = [1, 1, 1, 1]
	for byte in frame:
		for i, multiplier in enumerate((257, 263, 269, 271)):
			values[i] = (values[i] * multiplier + byte) % 2147483647
	return '.module.m1_' + '_'.join(map(str, values)) + '.c'


def _manifest_entries(output: Path, manifest: Path) -> list[tuple[str, Path]]:
	try:
		rows = manifest.read_text(encoding='utf-8').splitlines()
	except (OSError, UnicodeError) as error:
		raise RuntimeError(f'Cannot read compiler module manifest: {manifest}') from error
	owners, suffixes = set(), set()
	result = []
	for row in rows:
		parts = row.split('\t')
		if (len(parts) != 2 or not parts[0] or not _MODULE_SUFFIX.fullmatch(parts[1])
				or parts[0] in owners or parts[1] in suffixes):
			raise RuntimeError(f'Invalid compiler module manifest: {manifest}')
		owner, suffix = parts
		if suffix.startswith('.module.m1_') and suffix != _owner_suffix(owner):
			raise RuntimeError(f'Invalid compiler module manifest: {manifest}')
		owners.add(owner)
		suffixes.add(suffix)
		result.append((owner, Path(str(output) + suffix)))
	if not result:
		raise RuntimeError(f'Invalid compiler module manifest: {manifest}')
	return result


def _emits_c(args: list[str]) -> bool:
	if len(args) > 1 and args[1] == '--warnings-as-errors':
		args = [args[0], *args[2:]]
	if len(args) > 2 and args[1:3] == ['--split-modules', '--record-module-sources']:
		args = [args[0], *args[3:]]
	elif len(args) > 1 and args[1] in ('--split-dispatch', '--split-modules'):
		args = [args[0], *args[2:]]
	if len(args) > 1 and args[1] == '--static-literals':
		args = [args[0], *args[2:]]
	if len(args) > 1 and args[1] in ('--loan-audit', '--slot-audit', '--escape-report'):
		args = [args[0], *args[2:]]
	return ((len(args) == 3 and not args[1].startswith('--'))
		or (len(args) == 4 and args[1] in _OWNERSHIP_OPTIONS)
		or (len(args) == 5 and args[1] in _MODULE_OPTIONS))


def run_command(command, *, before_split_publish=None, **kwargs):
	"""Run a command; enforce fresh C output for registered Sirius compilations.

	Split-module emissions are staged and validated before publishing their
	manifest. The optional callback receives the staging path and manifest
	entries after validation, while the previous outputs are still in place.
	Other emissions retain subprocess.run's normal failure semantics.
	"""
	args = [os.fspath(arg) if isinstance(arg, os.PathLike) else str(arg) for arg in command]
	cwd = Path(kwargs.get('cwd') or Path.cwd()).resolve()
	executable = cwd / args[0]
	outputs = []
	if executable.resolve() in _compilers and _emits_c(args):
		output = cwd / args[-1]
		outputs = [output]
		split = '--split-dispatch' in args[1:3] or '--split-modules' in args[1:3]
		modules = '--split-modules' in args[1:3]
		if split:
			outputs += [Path(str(output) + '.shared.h'), Path(str(output) + '.dispatch.c')]
		if modules:
			outputs += [Path(str(output) + '.modules'), Path(str(output) + '.literals.c'),
				Path(str(output) + '.literal-meta'), Path(str(output) + '.literals.c.literal-meta'),
				Path(str(output) + '.function-meta'), Path(str(output) + '.dispatch-meta'),
				Path(str(output) + '.dispatch.c.dispatch-meta'),
				*(Path(str(output) + suffix + '.build-meta') for suffix in ('', '.shared.h', '.dispatch.c', '.literals.c'))]
		inputs = {(cwd / arg).resolve() for arg in args[:-1]}
		for path in outputs:
			if path.resolve() in inputs:
				raise ValueError(f'Compiler output aliases an input: {path}')
		if modules:
			# A module body can be named only after the compiler produces the
			# manifest. Reject possible input aliases before invoking the compiler.
			for path in inputs:
				name = str(path)
				prefix = str(output.resolve())
				if os.name == 'nt':
					name, prefix = name.casefold(), prefix.casefold()
				if name.startswith(prefix) and _MODULE_SUFFIX.fullmatch(name[len(prefix):].removesuffix('.literal-meta').removesuffix('.function-meta').removesuffix('.dispatch-meta').removesuffix('.build-meta')):
					raise ValueError(f'Compiler output aliases an input: {path}')
			with tempfile.TemporaryDirectory(prefix='.sirius-emission-', dir=output.parent) as tmp:
				staged = Path(tmp) / output.name
				staged_outputs = [staged, *(Path(str(staged) + str(path)[len(str(output)):])
					for path in outputs[1:])]
				staged_args = [*args[:-1], str(staged)]
				manifest = Path(str(staged) + '.modules')
				result = _run_checked_command(staged_args, kwargs, executable, staged_outputs, manifest)
				if result.returncode == 0:
					entries = _manifest_entries(staged, manifest)
					bodies = [path for _, path in entries]
					# Every manifest-listed body must publish its link-fact sidecars.
					metadata = [Path(str(path) + suffix) for path in bodies for suffix in ('.literal-meta', '.function-meta', '.dispatch-meta', '.build-meta')]
					if before_split_publish is not None:
						before_split_publish(staged, entries)
					# An absent manifest marks an interrupted publication as incomplete.
					Path(str(output) + '.modules').unlink(missing_ok=True)
					Path(str(output) + '.objects.json').unlink(missing_ok=True)
					for path in [*(p for p in staged_outputs if p != manifest), *bodies, *metadata, manifest]:
						suffix = str(path)[len(str(staged)):]
						os.replace(path, Path(str(output) + suffix))
				result.args = args
				return result
		if before_split_publish is not None:
			raise ValueError('Split publication callback requires a split module compile')
		for path in outputs:
			path.unlink(missing_ok=True)
	if before_split_publish is not None:
		raise ValueError('Split publication callback requires a registered compiler')
	return _run_checked_command(args, kwargs, executable, outputs, None)


def _run_checked_command(args, kwargs, executable, outputs, manifest):
	audited = executable.resolve() in _audited_compilers
	if audited:
		# Require positive evidence of a clean audit, even for expected compiler
		# diagnostics. A plain override, crash, panic or audit failure cannot pass.
		if not kwargs.get('capture_output') and kwargs.get('stderr') != subprocess.PIPE:
			raise ValueError('Audited compiler commands must capture stderr')
		env = dict(kwargs.get('env') if kwargs.get('env') is not None else os.environ)
		env['SIRIUS_ARC_AUDIT_REPORT'] = '1'
		kwargs['env'] = env
		check = kwargs.pop('check', False)
	result = subprocess.run(args, **kwargs)
	if audited:
		stderr = result.stderr
		marker = ARC_REPORT if isinstance(stderr, str) else ARC_REPORT.encode()
		lines = stderr.splitlines(keepends=True)
		# Interpretation returns the interpreted main() value
		# through the process exit status, including values outside 0/1/2.
		# Do not relax the status contract for ordinary compiler commands.
		interpreting = (len(args) >= 3 and args[1] in ('--interpret', '--interpret-modules')
			or len(args) >= 4 and args[1] == '--warnings-as-errors' and args[2] in ('--interpret', '--interpret-modules'))
		exit_max = 0xffffffff if sys.platform == 'win32' else 255
		allowed_exit = result.returncode in (0, 1, 2) or (interpreting and 0 <= result.returncode <= exit_max)
		if (not allowed_exit or not lines
			or lines[-1].rstrip() != marker or any(line.rstrip() == marker for line in lines[:-1])):
			raise RuntimeError(f'Compiler ARC audit did not complete cleanly (exit {result.returncode}): '
				f'{" ".join(args)}\n{stderr!r}')
		# Keep existing exact diagnostic assertions independent of instrumentation.
		result.stderr = stderr[:len(stderr) - len(lines[-1])]
		if check:
			result.check_returncode()
	if result.returncode == 0:
		for path in outputs:
			if not path.is_file() or path.stat().st_size == 0:
				raise RuntimeError(f'Compiler reported success without producing nonempty C: {path}')
		if manifest is not None:
			for _, path in _manifest_entries(outputs[0], manifest):
				if not path.is_file() or path.stat().st_size == 0:
					raise RuntimeError(f'Compiler reported success without producing nonempty C: {path}')
				for suffix in ('.literal-meta', '.function-meta', '.dispatch-meta', '.build-meta'):
					metadata = Path(str(path) + suffix)
					if not metadata.is_file() or metadata.stat().st_size == 0:
						raise RuntimeError(f'Compiler reported success without producing nonempty C: {metadata}')
	return result


def execute(command: list[str], *, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
	result = run_command(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
	if result.returncode:
		status = f'{result.returncode} (0x{result.returncode & 0xffffffff:08X})'
		raise RuntimeError(f'Exit code {status}: {" ".join(map(str, command))}\n{result.stdout}{result.stderr}')
	return result


def override_cache_dir() -> Path:
	# Overrides can be wrappers with changing dependencies or instrumentation.
	# Do not reuse persistent driver artifacts across separate test processes.
	global _override_cache
	if _override_cache is None:
		_override_cache = tempfile.TemporaryDirectory(prefix='sirius-override-drivers-')
		atexit.register(_override_cache.cleanup)
	return Path(_override_cache.name)


@contextmanager
def artifact_lock(path: Path):
	"""Hold an OS-released, per-key lock across processes, including on failure."""
	with path.open('a+b') as handle:
		if sys.platform == 'win32':
			import msvcrt
			while True:
				try:
					handle.seek(0)
					msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
					break
				except OSError as error:
					if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
						raise
					time.sleep(0.05)
			try:
				yield
			finally:
				handle.seek(0)
				msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
		else:
			import fcntl
			fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
			try:
				yield
			finally:
				fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class BuildCache:
	def __init__(self, cc: str, rebuild: bool = False, *, audit_compiler: bool = False, optimize: bool = False):
		self.cc = cc = require_cc(cc)
		self.rebuild = rebuild
		self.audit_compiler = audit_compiler
		self.compiler_flags = (('-O2',) if optimize else ()) + (ARC_FLAGS if audit_compiler else ())
		if rebuild:
			shutil.rmtree(BUILD, ignore_errors=True)
		identity = execute([cc, '--version']).stdout.splitlines()[0]
		stat = Path(cc).stat()
		self.toolchain = f'{cc}|{Path(cc).resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{identity}|{sys.platform}'

	def _artifact(self, category: str, inputs: tuple[bytes, ...], filename: str,
		build: Callable[[Path, Path], None], *, cache_dir: Path = BUILD,
		verify_digest: bool = False) -> Path:
		hash_value = hashlib.sha256()
		for value in (self.toolchain.encode(), category.encode(), repr((C_FLAGS, link_flags(self.cc))).encode(),
			Path(__file__).read_bytes(), (ROOT / 'tools/project_paths.py').read_bytes(), *inputs):
			hash_value.update(len(value).to_bytes(8, 'big'))
			hash_value.update(value)
		folder = cache_dir / category / hash_value.hexdigest()
		artifact = folder / filename
		if not verify_digest and artifact.is_file():
			return artifact
		folder.parent.mkdir(parents=True, exist_ok=True)
		with artifact_lock(folder.parent / (folder.name + '.lock')):
			digest_file = folder / (filename + '.sha256')
			def valid() -> bool:
				if not artifact.is_file():
					return False
				if not verify_digest:
					return True
				try:
					return digest_file.read_text(encoding='ascii') == hashlib.sha256(artifact.read_bytes()).hexdigest() + '\n'
				except (OSError, UnicodeError):
					return False
			if valid():
				return artifact
			with tempfile.TemporaryDirectory(prefix='building-', dir=folder.parent) as tmp:
				staging = Path(tmp) / 'result'
				staging.mkdir()
				build(staging / filename, staging)
				if not (staging / filename).is_file():
					raise RuntimeError(f'Build produced no artifact: {filename}')
				if verify_digest:
					(staging / digest_file.name).write_text(
						hashlib.sha256((staging / filename).read_bytes()).hexdigest() + '\n', encoding='ascii')
					# Both replacements happen under the same key lock. An interrupted
					# publication leaves a mismatch that the next reader rebuilds.
					folder.mkdir(exist_ok=True)
					os.replace(staging / filename, artifact)
					os.replace(staging / digest_file.name, digest_file)
					return artifact
				try:
					staging.rename(folder)
				except OSError:
					# An older runner without locks may have published first.
					if not artifact.is_file():
						raise
		return artifact

	def _headers(self, directory: Path = ROOT / 'runtime') -> tuple[bytes, ...]:
		return tuple(path.name.encode() + b'\0' + path.read_bytes()
			for path in sorted(directory.glob('*.h')))

	def runtime(self, extra_flags: tuple[str, ...] = ()) -> Path:
		directory = ROOT / 'runtime'
		source = directory / 'sirius_rewrite_runtime.c'
		inputs = (source.read_bytes(), repr(extra_flags).encode(), *self._headers(directory))
		def build(output: Path, _: Path) -> None:
			execute([self.cc, *C_FLAGS, *extra_flags, '-I', str(directory), '-c', str(source), '-o', str(output)])
		return self._artifact('runtime', inputs, source.with_suffix('.o').name, build)

	def split_module_objects(self, generated: Path, *, extra_flags: tuple[str, ...] = (),
		include_dirs: tuple[Path, ...] = ()) -> tuple[dict[str, Path], set[str]]:
		"""Compile exactly the current split manifest, caching preprocessed inputs.

		The compiler sees the same preprocessed bytes that are keyed, so a header
		change between dependency discovery and compilation cannot poison a key.
		Callers serialize emission, object planning and publication for this output.
		"""
		generated = Path(generated).absolute()
		manifest = Path(str(generated) + '.modules')
		output = Path(str(generated) + '.objects.json')
		# A previous record must not describe a newly emitted or failed build.
		output.unlink(missing_ok=True)
		bodies = _manifest_entries(generated, manifest)
		units = [('entry', generated), ('dispatch', Path(str(generated) + '.dispatch.c')),
			('literals', Path(str(generated) + '.literals.c')),
			*(('module:' + owner, path) for owner, path in bodies)]
		includes = (ROOT / 'runtime', ROOT / 'tools', *(Path(path).absolute() for path in include_dirs))
		flags = (*C_FLAGS, *extra_flags, *(item for directory in includes for item in ('-I', str(directory))))
		target = execute([self.cc, '-dumpmachine']).stdout.strip()
		# This session identifier changes per tool invocation and is not visible
		# to the C toolchain as a build input.
		env_inputs = [(key, value) for key, value in os.environ.items() if key != 'CODEX_TOOL_CALL_ID']
		environment = hashlib.sha256(repr(sorted(env_inputs)).encode()).digest()
		runtime_inputs = ((ROOT / 'runtime/sirius_rewrite_runtime.c').read_bytes(), *self._headers())
		runtime_abi = hashlib.sha256(b''.join(hashlib.sha256(part).digest() for part in runtime_inputs)).hexdigest()
		objects, reused, unit_records = {}, set(), []
		for name, source in units:
			if not source.is_file() or source.stat().st_size == 0:
				raise RuntimeError(f'Missing split module unit: {source}')
			preprocessed = run_command([self.cc, *flags, '-E', '-x', 'c', source],
				capture_output=True, check=True, timeout=600).stdout
			# GCC/Clang line markers identify files actually opened by the
			# preprocessor. Hash their exact bytes as well as the preprocessed
			# result, which also captures macros and conditional include choices.
			files = {source.resolve()}
			for marker in re.findall(rb'^#\s+\d+\s+"([^"\r\n]+)"', preprocessed, re.MULTILINE):
				path = Path(os.fsdecode(marker).replace('\\\\', '\\'))
				if not path.is_absolute():
					path = source.parent / path
				if path.is_file():
					files.add(path.resolve())
			file_inputs = [(str(path), hashlib.sha256(path.read_bytes()).hexdigest())
				for path in sorted(files, key=str)]
			built = False
			def build(output: Path, _: Path) -> None:
				nonlocal built
				built = True
				run_command([self.cc, *flags, '-x', 'cpp-output', '-c', '-', '-o', output],
					input=preprocessed, capture_output=True, check=True, timeout=600)
			inputs = (b'sirius-split-object-v1', str(source).encode(), repr(flags).encode(),
				target.encode(), environment, runtime_abi.encode(), repr(file_inputs).encode(), preprocessed)
			obj = self._artifact('split-object', inputs, 'unit.o', build, verify_digest=True)
			objects[name] = obj
			if not built:
				reused.add(name)
			unit_records.append({'name': name, 'source': str(source),
				'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
				'preprocessed_sha256': hashlib.sha256(preprocessed).hexdigest(),
				'files': file_inputs, 'object': str(obj), 'object_sha256': hashlib.sha256(obj.read_bytes()).hexdigest()})
		record = {'version': 1, 'toolchain': self.toolchain, 'target': target, 'flags': flags,
			'environment_sha256': environment.hex(),
			'runtime_abi_sha256': runtime_abi, 'units': unit_records}
		temporary_path = None
		try:
			with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
					prefix='.sirius-objects-', dir=output.parent, delete=False) as temporary:
				temporary_path = Path(temporary.name)
				json.dump(record, temporary, indent=2)
				temporary.write('\n')
			os.replace(temporary_path, output)
		finally:
			if temporary_path is not None:
				temporary_path.unlink(missing_ok=True)
		return objects, reused

	def rewrite_seed(self) -> Path:
		"""Build the checked-in compiler seed."""
		directory = ROOT / 'runtime'
		source = ROOT / 'bootstrap/compiler.c'
		runtime = self.runtime(self.compiler_flags)
		def build(output: Path, _: Path) -> None:
			compile_c(self.cc, source, output, runtime, runtime_dir=directory, extra_flags=self.compiler_flags)
		return register_compiler(self._artifact('rewrite-seed', (source.read_bytes(), runtime.parent.name.encode()),
			executable_path(Path('program')).name, build), audited=self.audit_compiler)

	def rewrite_compiler(self) -> Path:
		"""Compile the current rewrite source graph with its own committed seed."""
		root = ROOT / 'src'
		seed = self.rewrite_seed()
		runtime = self.runtime(self.compiler_flags)
		inputs = (seed.parent.name.encode(), runtime.parent.name.encode(),
			*(str(path.relative_to(root)).encode() + b'\0' + path.read_bytes()
				for path in sorted(root.rglob('*.sirius'))))
		def build(output: Path, folder: Path) -> None:
			generated = folder / 'generated.c'
			execute([str(seed), '--compile-modules', str(root), 'main', str(generated)])
			compile_c(self.cc, generated, output, runtime, runtime_dir=ROOT / 'runtime', extra_flags=self.compiler_flags)
		return register_compiler(self._artifact('rewrite-compiler', inputs, executable_path(Path('program')).name, build), audited=self.audit_compiler)

	def rewrite_driver(self, category: str, source: Path, *, extra_modules: tuple[Path, ...] = (),
		runtime_flags: tuple[str, ...] = (), extra_flags: tuple[str, ...] = (),
		translation_timeout: float | None = None) -> Path:
		"""Build a rewrite test entry using current rewrite code and runtime only."""
		override = compiler_override()
		compiler = override or self.rewrite_compiler()
		if source.resolve() == (ROOT / 'src/main.sirius').resolve() and not runtime_flags and not extra_flags:
			return compiler
		names = ['main.sirius', *(path.name.casefold() for path in extra_modules)]
		if len(names) != len(set(names)):
			raise ValueError(f'Duplicate staged module names: {names}')
		runtime = self.runtime(runtime_flags)
		compiler_key = (str(compiler).encode() + b'\0' + hashlib.sha256(compiler.read_bytes()).digest()
			if override else compiler.parent.name.encode())
		inputs = (source.name.encode(), source.read_bytes(), compiler_key,
			runtime.parent.name.encode(), repr(extra_flags).encode(),
			*(path.name.encode() + b'\0' + path.read_bytes() for path in extra_modules))
		def build(output: Path, folder: Path) -> None:
			root = folder / 'modules'
			root.mkdir()
			for module in extra_modules:
				shutil.copyfile(module, root / module.name)
			shutil.copyfile(source, root / 'Main.sirius')
			generated = folder / 'generated.c'
			execute([str(compiler), '--compile-modules', str(root), 'Main', str(generated)], timeout=translation_timeout)
			compile_c(self.cc, generated, output, runtime, runtime_dir=ROOT / 'runtime', extra_flags=extra_flags)
		return self._artifact('rewrite-driver-' + category, inputs, executable_path(Path('program')).name, build,
			cache_dir=override_cache_dir() if override else BUILD)


def compile_c(cc: str, source: Path, output: Path, runtime: Path, *, runtime_dir: Path = ROOT / 'runtime', extra_flags: tuple[str, ...] = ()) -> None:
	"""Link a C source file against the Sirius runtime with strict C11 flags."""
	# The MIR C emitter declares generic static-inline helpers, some unused by
	# a particular specialization. Clang warns about these under -Wall.
	extra = ('-Wno-unused-function',) if 'clang' in Path(cc).name else ()
	execute([cc, *C_FLAGS, *extra, *extra_flags, '-I', str(runtime_dir),
		str(source), str(runtime), *link_flags(cc), '-o', str(output)])


