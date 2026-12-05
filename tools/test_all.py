#!/usr/bin/env python3
"""Run current compiler test drivers in deterministic order.

Use --match/--exclude to select tests. The historical --group rewrite alias is retained.
Failures are collected unless --fail-fast is requested.
"""
import argparse
from fnmatch import fnmatchcase
from pathlib import Path
import os
import signal
import subprocess
import sys
from time import perf_counter

from project_paths import ROOT
from build_support import BuildCache, require_cc, resolve_executable
from test_support import require_assertions

GROUP_PATTERNS = {'rewrite': ('test_rewrite_*',)}  # compatibility with existing invocations


def select_scripts(root: Path, include=(), exclude=(), groups=()):
    def matches(path, patterns):
        return any(fnmatchcase(path.name, p) or fnmatchcase(path.stem, p) for p in patterns)
    directory = root.parent / 'tests' if root.name == 'tools' else root
    return [p for p in sorted(directory.glob('test_*.py'))
            if (not include or matches(p, include)) and not matches(p, exclude)
            and (not groups or any(matches(p, GROUP_PATTERNS[g]) for g in groups))]


def run_script(path: Path, root: Path, timeout: float | None, *,
	arguments: tuple[str, ...] = (), env: dict[str, str] | None = None) -> tuple[int | None, bool]:
	"""Run a test with a bounded lifetime, including its compiler subprocesses."""
	kwargs = {'cwd': root}
	if env is not None:
		kwargs['env'] = env
	if os.name == 'nt':
		kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
	else:
		kwargs['start_new_session'] = True
	process = subprocess.Popen([sys.executable, str(path), *arguments], **kwargs)
	try:
		return process.wait(timeout=timeout), False
	except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
		if os.name == 'nt':
			# Killing only Python can leave its C compiler/linker running.
			result = subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)],
				capture_output=True, check=False)
			if result.returncode and process.poll() is None:
				process.kill()
		else:
			try:
				os.killpg(process.pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
		process.wait()
		if isinstance(error, KeyboardInterrupt):
			raise
		return None, True


def main():
    require_assertions()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
    parser.add_argument('--audit-compiler', action='store_true', help='audit every selected compiler invocation (build current audited compiler unless overridden)')
    parser.add_argument('--compiler', help='existing Sirius compiler for source and driver compilation')
    parser.add_argument('--group', action='append', choices=tuple(GROUP_PATTERNS), default=[])
    parser.add_argument('--match', action='append', default=[])
    parser.add_argument('--exclude', action='append', default=[])
    parser.add_argument('--fail-fast', action='store_true')
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args()
    if args.timeout < 0:
        parser.error('--timeout must be >= 0')
    scripts = select_scripts(ROOT / 'tests', args.match, args.exclude, args.group)
    if not scripts:
        parser.error('no test scripts match the given filters')
    if args.list:
        for path in scripts:
            print(path.name)
        return
    env = os.environ.copy()
    env['CC'] = require_cc(args.cc)
    selected = args.compiler or env.get('SIRIUS_COMPILER') or env.get('SIRIUS_REWRITE_COMPILER')
    if args.audit_compiler:
        env['SIRIUS_COMPILER_AUDIT'] = '1'
        if not selected:
            print('Building ARC-audited compiler from the independent seed', flush=True)
            selected = str(BuildCache(env['CC'], audit_compiler=True).rewrite_compiler())
    if selected:
        env['SIRIUS_COMPILER'] = str(resolve_executable(selected))
        env.pop('SIRIUS_REWRITE_COMPILER', None)
    if env.get('SIRIUS_COMPILER_AUDIT') == '1' and not selected:
        parser.error('SIRIUS_COMPILER_AUDIT requires a compiler override or --audit-compiler')
    print(f"Compiler ARC audit: {'enabled' if env.get('SIRIUS_COMPILER_AUDIT') == '1' else 'disabled'}", flush=True)
    print(f"C compiler: {env['CC']}", flush=True)
    print(f"Sirius compiler: {env.get('SIRIUS_COMPILER', 'current sources')} (bootstrap suite always independent)", flush=True)
    failures = []
    for path in scripts:
        print(f'\n========== {path.name} ==========', flush=True)
        start = perf_counter()
        code, timed_out = run_script(path, ROOT, args.timeout or None, env=env)
        elapsed = perf_counter() - start
        status = 'timeout' if timed_out else code
        print(f'{"FAIL" if timed_out or code else "PASS"} {path.name} in {elapsed:.1f}s (status {status})', flush=True)
        if timed_out or code:
            failures.append((path.name, status))
            if args.fail_fast:
                break
    if failures:
        print('FAILED:', failures)
        raise SystemExit(1)
    print(f'PASS all {len(scripts)} selected test scripts')


if __name__ == '__main__':
    main()
