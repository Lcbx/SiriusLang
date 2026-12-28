#!/usr/bin/env python3
"""Exercise fixture selection, scheduling, failure handling and timeouts."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import test_all
from test_support import OWNERSHIP_ENV


def script(root, name, body):
    path = root / (name + '.py')
    path.write_text(body, encoding='utf-8')
    return path


def run(scripts, root, timeout, jobs, **kwargs):
    output = StringIO()
    with redirect_stdout(output):
        failures = test_all.run_scripts(scripts, root, timeout, jobs, **kwargs)
    return failures, output.getvalue()


def check_ownership_selection(root):
    # Exercise the real child process boundary without compiling a native fixture.
    tests = root / 'tests'
    tests.mkdir()
    probe = script(tests, 'test_matrix', f'''import sys
sys.path.insert(0, {str(Path(test_all.__file__).parent)!r})
from test_support import ownership_policies
print(repr(ownership_policies()))
''')
    script(tests, 'test_fixed', 'import sys\nassert len(sys.argv) == 1\n')
    runner_test = script(tests, 'test_test_all', 'import sys\nassert len(sys.argv) == 1\n')
    assert set(test_all.select_scripts(tests, groups=('rewrite',))) == set(tests.glob('test_*.py')) - {runner_test}
    assert test_all.select_scripts(tests, include=('test_matrix',)) == [probe]
    assert probe not in test_all.select_scripts(tests, exclude=('test_matrix*',))

    def invoke(*options):
        output = StringIO()
        argv = ['test_all.py', '--cc', sys.executable, *options]
        with patch.object(test_all, 'ROOT', root), patch.object(sys, 'argv', argv):
            with redirect_stdout(output):
                test_all.main()
        return output.getvalue()

    with patch.dict(os.environ, {OWNERSHIP_ENV: 'scope-drops'}):
        full = invoke()
        assert ("((), ('--reuse-slots',), ('--conservative-ownership',), ('--scope-drops',), "
                "('--combined-drops',), ('--combined-reuse',))") in full, full
        selected = invoke('--ownership', 'conservative', '--ownership', 'default',
                          '--ownership', 'conservative')
        assert "(('--conservative-ownership',), ())" in selected, selected
        assert 'PASS test_fixed.py' in selected
        direct = subprocess.run([sys.executable, probe, '--ownership', 'combined-reuse'],
                                check=True, capture_output=True, text=True)
        assert "(('--combined-reuse',),)" in direct.stdout, direct


def main():
    with tempfile.TemporaryDirectory(prefix='sirius-test-all-') as tmp:
        root = Path(tmp)
        check_ownership_selection(root)
        # A barrier ensures both children must actually be running together.
        body = '''import pathlib, sys, time
root = pathlib.Path(__file__).parent
name = pathlib.Path(__file__).stem
(root / (name + '.started')).touch()
deadline = time.monotonic() + 5
while len(list(root.glob('parallel*.started'))) < 2:
    if time.monotonic() > deadline:
        sys.exit(7)
    time.sleep(0.01)
print('output from ' + name)
'''
        parallel = [script(root, 'parallel1', body), script(root, 'parallel2', body)]
        failures, output = run(parallel, root, 10, 2)
        assert not failures, (failures, output)
        for path in parallel:
            assert f'output from {path.stem}' in output and f'PASS {path.name}' in output

        failure = script(root, 'failure', "from pathlib import Path\nPath(__file__).with_suffix('.started').touch()\nprint('intentional failure')\nraise SystemExit(3)\n")
        slow = script(root, 'slow', "from pathlib import Path\nimport time\nwhile not Path(__file__).with_name('failure.started').exists():\n    time.sleep(0.01)\ntime.sleep(0.5)\n")
        never = script(root, 'never', "from pathlib import Path\nPath(__file__).with_suffix('.ran').touch()\n")
        failures, output = run([failure, slow, never], root, 5, 2, fail_fast=True)
        assert failures == [('failure.py', 3)] and 'PASS slow.py' in output
        assert not never.with_suffix('.ran').exists()
        failures, _ = run([failure, never], root, 5, 1)
        assert failures == [('failure.py', 3)] and never.with_suffix('.ran').exists()

        marker = root / 'descendant-finished'
        started = root / 'descendant-started'
        child = ("import time; from pathlib import Path; Path(%r).touch(); "
                 "time.sleep(2); Path(%r).touch()" % (str(started), str(marker)))
        timeout = script(root, 'timeout',
                         'import subprocess, sys, time\nsubprocess.Popen([sys.executable, "-c", %r])\ntime.sleep(10)\n' % child)
        failures, _ = run([timeout], root, 1, 1)
        assert failures == [('timeout.py', 'timeout')] and started.exists()
        time.sleep(2.1)
        assert not marker.exists(), 'timeout left a descendant running'

    runner = Path(__file__).resolve().parents[1] / 'tools/test_all.py'
    result = subprocess.run([sys.executable, str(runner), '--list', '--jobs', '0'], capture_output=True)
    assert result.returncode != 0 and b'--jobs must be >= 1' in result.stderr
    result = subprocess.run([sys.executable, str(runner), '--list', '--ownership', 'bogus'], capture_output=True)
    assert result.returncode != 0 and b'--ownership' in result.stderr and b'bogus' in result.stderr
    print('PASS test runner: ownership selection, concurrency, grouped output, fail-fast, timeouts and process cleanup')


if __name__ == '__main__':
    main()
