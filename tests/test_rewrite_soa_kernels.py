#!/usr/bin/env python3
"""Check scalar and auto-vectorized C kernel references over ordinary array buffers."""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import require_cc
from project_paths import ROOT
from test_support import run_command


def main():
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / 'kernels.json'
        # Includes an odd column length and a non-vector-multiple tail.
        run_command([sys.executable, str(ROOT / 'benchmarks/benchmark_soa_kernels.py'),
                     '--cc', require_cc(), '--size', '67', '--passes', '3',
                     '--repeats', '1', '--json', str(report)], check=True, timeout=120)
        result = json.loads(report.read_text())
        assert len(result['variants']) == 2
        assert all(set(v['layouts']) == {'aos', 'soa'} for v in result['variants'])
        print('PASS scalar and vector kernel reference, odd column lengths and tails')


if __name__ == '__main__':
    main()
