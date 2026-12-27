#!/usr/bin/env python3
"""Compare slot analysis on one unchanged source graph and matched native hosts."""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

MODES = ('default', 'reuse-slots', 'combined-drops', 'combined-reuse')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline', type=Path, required=True)
    p.add_argument('--candidate', type=Path, required=True)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--entry', default='main')
    p.add_argument('--repeats', type=int, default=5)
    p.add_argument('--mode', action='append', choices=MODES)
    p.add_argument('--label', default='', help='native toolchain and optimization flags')
    p.add_argument('--gnu-time', type=Path, help='optional GNU time binary for per-process peak RSS in KiB')
    p.add_argument('--json', type=Path, required=True)
    args = p.parse_args()
    if args.repeats < 1:
        p.error('repeats must be positive')
    modes = tuple(dict.fromkeys(args.mode or MODES))
    compilers = {'baseline': args.baseline.resolve(), 'candidate': args.candidate.resolve()}
    source = args.source.resolve()
    report = {'platform': platform.platform(), 'label': args.label, 'entry': args.entry,
              'binaries': {k: digest(v) for k, v in compilers.items()},
              'sources': {str(s.relative_to(source)): digest(s) for s in sorted(source.rglob('*.sirius'))},
              'references': {}, 'runs': [], 'medians': {}}
    with tempfile.TemporaryDirectory(prefix='sirius-slot-analysis-') as td:
        out = Path(td) / 'out.c'
        rss = Path(td) / 'rss'
        # Serial runs; reverse host and policy order every round.
        for rep in range(args.repeats):
            for name in (tuple(compilers) if rep % 2 == 0 else tuple(reversed(compilers))):
                for mode in (modes if rep % 2 == 0 else tuple(reversed(modes))):
                    option = '--compile-modules' + ('' if mode == 'default' else '-' + mode)
                    command = [str(compilers[name]), option, str(source), args.entry, str(out)]
                    if args.gnu_time:
                        command = [str(args.gnu_time.resolve()), '-f', '%M', '-o', str(rss), *command]
                    out.unlink(missing_ok=True)
                    start = time.perf_counter()
                    result = subprocess.run(command, capture_output=True, timeout=300, check=True)
                    elapsed = time.perf_counter() - start
                    if result.stdout or result.stderr:
                        raise RuntimeError(f'unexpected compiler diagnostics: {result}')
                    sha = digest(out)
                    if sha != report['references'].setdefault(mode, sha):
                        raise RuntimeError(f'generated C differs: {name}, {mode}')
                    row = {'rep': rep, 'compiler': name, 'mode': mode, 'seconds': elapsed, 'sha256': sha}
                    if args.gnu_time:
                        row['peak_rss_kib'] = int(rss.read_text().strip())
                    report['runs'].append(row)
                    print(name, mode, f'{elapsed:.4f}s', flush=True)
    for name in compilers:
        report['medians'][name] = {}
        for mode in modes:
            rows = [r for r in report['runs'] if r['compiler'] == name and r['mode'] == mode]
            median = {'seconds': statistics.median(r['seconds'] for r in rows)}
            if args.gnu_time:
                median['peak_rss_kib'] = statistics.median(r['peak_rss_kib'] for r in rows)
            report['medians'][name][mode] = median
            print(name, mode, median, flush=True)
    args.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
