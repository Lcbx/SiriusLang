"""Shared regression subprocess handling, native runtime builds and assertion safety.

All standalone suites import this module before executing any assertions.
Compiler selection, build caching and fresh C output are provided by build_support.
"""
from pathlib import Path


def require_assertions():
    if not __debug__:
        raise SystemExit('Sirius regression tests require Python assertions; remove -O and PYTHONOPTIMIZE')


require_assertions()
from build_support import BuildCache, copy_binary, run_command


def run_list(command, *, timeout=60, check=False):
    """Standard captured native/translation result, keeping failure cases inspectable."""
    return run_command(command, capture_output=True, timeout=timeout, check=check)


def run_args(*command, timeout=60, check=False):
    return run_list(command, timeout=timeout, check=check)


def build_runtime(cc: str, output: Path, *flags: str) -> Path:
    """Reuse a content-addressed runtime variant; preserve test-local paths."""
    return copy_binary(BuildCache(cc).runtime(flags), output)
