"""Shared regression subprocess handling, native runtime builds and assertion safety.

All standalone suites import this module before executing any assertions.
Compiler selection, build caching and fresh C output are provided by build_support.
"""
import argparse
import os
from pathlib import Path


def require_assertions():
    if not __debug__:
        raise SystemExit('Sirius regression tests require Python assertions; remove -O and PYTHONOPTIMIZE')


require_assertions()
from build_support import BuildCache, copy_binary, run_command


OWNERSHIP_FLAGS = {
    'default': '',
    'reuse-slots': '--reuse-slots',
    'conservative': '--conservative-ownership',
    'scope-drops': '--scope-drops',
    'combined-drops': '--combined-drops',
    'combined-reuse': '--combined-reuse',
}
OWNERSHIP_ENV = 'SIRIUS_TEST_OWNERSHIP_MODES'


def add_ownership_option(parser):
    parser.add_argument('--ownership', action='append', choices=OWNERSHIP_FLAGS,
                        help='select a fixture ownership mode (repeatable, default: suite matrix). '
                             'Fixed comparisons and audits still run.')


def ownership_modes(*defaults: str, args=None) -> tuple[str, ...]:
    """Resolve a standalone or runner-selected matrix to single-file compiler flags."""
    if args is None:
        parser = argparse.ArgumentParser()
        add_ownership_option(parser)
        args = parser.parse_args()
    names = args.ownership
    if names is None and OWNERSHIP_ENV in os.environ:
        names = os.environ[OWNERSHIP_ENV].split(',')
    if names is None:
        names = defaults or OWNERSHIP_FLAGS
    selected = tuple(dict.fromkeys(names))
    try:
        modes = tuple(OWNERSHIP_FLAGS[name] for name in selected)
    except KeyError as exc:
        raise SystemExit(f'Unknown test ownership mode: {exc.args[0]!r}') from None
    print('Fixture ownership modes: ' + ', '.join(selected), flush=True)
    return modes


def ownership_policies(*defaults: str) -> tuple[tuple[str, ...], ...]:
    """Compiler argument lists, including an empty argument list for default emission."""
    return tuple((mode,) if mode else () for mode in ownership_modes(*defaults))


def module_compile_flags(flags):
    """Keep audit options and translate the ownership flag for linked modules."""
    # Fixed comparisons may request a policy outside the selected matrix.
    policy = next((flag for flag in flags if flag in OWNERSHIP_FLAGS.values()), '')
    options = [flag for flag in flags if flag != policy]
    return [*options, '--compile-modules' + policy[1:]]


def run_list(command, *, timeout=60, check=False):
    """Standard captured native/translation result, keeping failure cases inspectable."""
    return run_command(command, capture_output=True, timeout=timeout, check=check)


def run_args(*command, timeout=60, check=False):
    return run_list(command, timeout=timeout, check=check)


def build_runtime(cc: str, output: Path, *flags: str) -> Path:
    """Reuse a content-addressed runtime variant; preserve test-local paths."""
    return copy_binary(BuildCache(cc).runtime(flags), output)
