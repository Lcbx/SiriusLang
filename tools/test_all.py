#!/usr/bin/env python3
"""Run current compiler test drivers concurrently.

Use --match/--exclude to select tests. The historical --group rewrite alias is retained.
Failures are collected unless --fail-fast is requested.
"""
import argparse
from fnmatch import fnmatchcase
import locale
from pathlib import Path
import os
import signal
import subprocess
import sys
import tempfile
from time import perf_counter, sleep

from project_paths import ROOT
from build_support import BuildCache, require_cc, resolve_executable
from test_support import OWNERSHIP_ENV, add_ownership_option, require_assertions

GROUP_PATTERNS = {'rewrite': ('test_*',)}  # compatibility with existing invocations
GROUP_EXCLUDES = {'rewrite': ('test_test_all',)}


def select_scripts(root: Path, include=(), exclude=(), groups=()):
    def matches(path, patterns):
        return any(fnmatchcase(path.name, p) or fnmatchcase(path.stem, p) for p in patterns)
    directory = root.parent / 'tests' if root.name == 'tools' else root
    return [p for p in sorted(directory.glob('test_*.py'))
            if (not include or matches(p, include)) and not matches(p, exclude)
            and (not groups or any(matches(p, GROUP_PATTERNS[g])
                                   and not matches(p, GROUP_EXCLUDES[g]) for g in groups))]


def stop_process(process):
    """Stop a test and its compiler descendants."""
    if os.name == 'nt':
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


def run_scripts(scripts, root, timeout, jobs, *, env=None, fail_fast=False):
    """Run at most jobs subprocesses, grouping output by completed script."""
    pending = iter(scripts)
    running = {}
    failures = []
    exhausted = False
    try:
        while running or not exhausted:
            while not exhausted and len(running) < jobs and not (fail_fast and failures):
                path = next(pending, None)
                if path is None:
                    exhausted = True
                    break
                output = tempfile.TemporaryFile(mode='w+b')
                kwargs = {'cwd': root, 'env': env, 'stdout': output, 'stderr': subprocess.STDOUT}
                if os.name == 'nt':
                    kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
                else:
                    kwargs['start_new_session'] = True
                try:
                    process = subprocess.Popen([sys.executable, str(path)], **kwargs)
                except BaseException:
                    output.close()
                    raise
                running[process] = (path, output, perf_counter())
                print(f'START {path.name}', flush=True)
            if not running:
                break
            finished = []
            for process, (path, output, start) in running.items():
                code = process.poll()
                timed_out = code is None and timeout is not None and perf_counter() - start >= timeout
                if timed_out:
                    stop_process(process)
                if code is None and not timed_out:
                    continue
                elapsed = perf_counter() - start
                status = 'timeout' if timed_out else code
                output.seek(0)
                text = output.read().decode(locale.getpreferredencoding(False), errors='replace').replace('\r\n', '\n')
                output.close()
                print(f'\n========== {path.name} ==========')
                if text:
                    print(text, end='' if text.endswith('\n') else '\n')
                print(f'{"FAIL" if timed_out or code else "PASS"} {path.name} in {elapsed:.1f}s (status {status})', flush=True)
                if timed_out or code:
                    failures.append((path.name, status))
                finished.append(process)
            for process in finished:
                del running[process]
            if not finished:
                sleep(0.05)
    finally:
        for process, (_, output, _) in running.items():
            try:
                stop_process(process)
            finally:
                output.close()
    return failures


def main():
    require_assertions()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--cc', help='C compiler executable (default: CC or project selection)')
    add_ownership_option(parser)
    parser.add_argument('--audit-compiler', action='store_true', help='audit every selected compiler invocation (build current audited compiler unless overridden)')
    parser.add_argument('--compiler', help='existing Sirius compiler for source and driver compilation')
    parser.add_argument('--group', action='append', choices=tuple(GROUP_PATTERNS), default=[])
    parser.add_argument('--match', action='append', default=[])
    parser.add_argument('--exclude', action='append', default=[])
    parser.add_argument('--fail-fast', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1),
                        help='maximum concurrent test scripts (default: min(4, CPU count))')
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args()
    if args.timeout < 0:
        parser.error('--timeout must be >= 0')
    if args.jobs < 1:
        parser.error('--jobs must be >= 1')
    scripts = select_scripts(ROOT / 'tests', args.match, args.exclude, args.group)
    if not scripts:
        parser.error('no test scripts match the given filters')
    if args.list:
        for path in scripts:
            print(path.name)
        return
    env = os.environ.copy()
    # Only participating fixture matrices read this. Other scripts have their
    # own argument parsers and fixed comparisons must keep both sides.
    env.pop(OWNERSHIP_ENV, None)
    if args.ownership:
        env[OWNERSHIP_ENV] = ','.join(dict.fromkeys(args.ownership))
        print(f'Fixture ownership selection: {env[OWNERSHIP_ENV]}', flush=True)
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
    print(f'Concurrent test scripts: {args.jobs}', flush=True)
    failures = run_scripts(scripts, ROOT, args.timeout or None, args.jobs, env=env, fail_fast=args.fail_fast)
    if failures:
        print('FAILED:', failures)
        raise SystemExit(1)
    print(f'PASS all {len(scripts)} selected test scripts')


if __name__ == '__main__':
    main()
