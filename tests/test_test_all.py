#!/usr/bin/env python3
"""Exercise scheduling, failure handling and timeouts with small subprocesses."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from test_all import run_scripts


def script(root, name, body):
    path = root / (name + '.py')
    path.write_text(body, encoding='utf-8')
    return path


def run(scripts, root, timeout, jobs, **kwargs):
    output = StringIO()
    with redirect_stdout(output):
        failures = run_scripts(scripts, root, timeout, jobs, **kwargs)
    return failures, output.getvalue()


def main():
    with tempfile.TemporaryDirectory(prefix='sirius-test-all-') as tmp:
        root = Path(tmp)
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
    print('PASS test runner: concurrency, grouped output, fail-fast, timeouts and process cleanup')


if __name__ == '__main__':
    main()
