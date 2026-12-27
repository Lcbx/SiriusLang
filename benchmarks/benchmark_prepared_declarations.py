#!/usr/bin/env python3
"""Compare generic instantiation or ordinary annotated/inferred checking.

Uses GNU time for independent child RSS measurements. Both compilers must
support named generics. This is a compilation benchmark, not a native loop
benchmark; native execution is checked once per generated variant.
"""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_support import require_cc, link_flags
from project_paths import ROOT, executable_path, normalize_newlines


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ordinary_fixture(root, count, forwarding=False, body_steps=0, annotated_results=False):
    result = " -> i64" if annotated_results else ""
    if forwarding:
        library = ''.join(f'export def ordinary_{i}(x: i64){result}\n\treturn '
                          + (f'ordinary_{i+1}(x)' if i+1 < count else 'x') + '\n'
                          for i in range(count))
        (root / 'Library.sirius').write_text(library, encoding='utf-8')
        (root / 'Main.sirius').write_text('import Library alias L\ndef main() -> i64\n\tprint(L.ordinary_0(7))\n\treturn 0\n', encoding='utf-8')
        return b'7\n'
    if body_steps:
        body = '\tvar value = x\n' + ''.join(f'\tvalue += {j}\n' for j in range(1, body_steps + 1))
        library = ''.join(f'export def ordinary_{i}(x: i64){result}\n' + body + f'\treturn value + {i}\n' for i in range(count))
    else:
        library = ''.join(f'export def ordinary_{i}(x: i64){result}\n\treturn x + {i}\n' for i in range(count))
    (root / 'Library.sirius').write_text(library, encoding='utf-8')
    source = 'import Library alias L\ndef main() -> i64\n\tvar total = 0\n'
    source += ''.join(f'\ttotal += L.ordinary_{i}(1)\n' for i in range(count))
    source += '\tprint(total)\n\treturn 0\n'
    (root / 'Main.sirius').write_text(source, encoding='utf-8')
    return f'{count * (count + 1) // 2 + count * body_steps * (body_steps + 1) // 2}\n'.encode()



def dependency_fixture(root, count, fanout, body_steps=0, dependencies_first=False):
    """Independent roots with distinct unresolved ordinary callees.

    Callee-first is a no-retry control with identical function bodies. The
    functions are still inferred in both variants, unlike an annotated control.
    """
    roots, leaves = [], []
    for i in range(count):
        body = f'export def ordinary_{i}(x: i64)\n\tvar value = x\n'
        body += ''.join(f'\tvalue += {j}\n' for j in range(1, body_steps + 1))
        for j in range(fanout):
            target = f'leaf_{i}_{j}'
            body += f'\tvalue += {target}(x)\n'
            leaves.append(f'def {target}(x: i64)\n\treturn x + {j}\n')
        roots.append(body + '\treturn value\n')
    (root / 'Library.sirius').write_text(''.join(leaves + roots if dependencies_first else roots + leaves), encoding='utf-8')
    source = 'import Library alias L\ndef main() -> i64\n\tvar total = 0\n'
    source += ''.join(f'\ttotal += L.ordinary_{i}(1)\n' for i in range(count))
    (root / 'Main.sirius').write_text(source + '\tprint(total)\n\treturn 0\n', encoding='utf-8')
    return f'{count * (1 + body_steps * (body_steps + 1) // 2 + fanout * (fanout + 1) // 2)}\n'.encode()


def ordinary_modules_fixture(root, modules, count, annotated_results=False):
    result = " -> i64" if annotated_results else ""
    # Each module has private declarations and ordinary functions;
    # no late specialization requires retaining its prepared namespace.
    source = ''.join(f'import Library{m} alias L{m}\n' for m in range(modules))
    source += 'def main() -> i64\n\tvar total = 0\n'
    for m in range(modules):
        library = ''.join(f'rec Private{i}(value: i64)\n' for i in range(count))
        library += ''.join(f'export def ordinary_{i}(x: i64){result}\n\treturn Private{i}(x).value + {i}\n'
                           for i in range(count))
        (root / f'Library{m}.sirius').write_text(library, encoding='utf-8')
        source += ''.join(f'\ttotal += L{m}.ordinary_{i}(1)\n' for i in range(count))
    source += '\tprint(total)\n\treturn 0\n'
    (root / 'Main.sirius').write_text(source, encoding='utf-8')
    return f'{modules * count * (count + 1) // 2}\n'.encode()


def fixture(root, instances, unused, calls_per_instance=1, infer_result=False):
    # These unused templates have nontrivial signatures but no emitted bodies.
    # Replay of a module's preparation scales with the whole declaration set.
    library = '''rec Private(offset: i64)
export def measure(animal) -> i64
\treturn animal.value + Private(1).offset
export def identity[T](value: T) -> T
\treturn value
'''
    if infer_result:
        library = library.replace('def measure(animal) -> i64', 'def measure(animal)')
    library += ''.join(f'def unused{i}[T](value: T) -> Array[T]\n\treturn Array[T]().append(value)\n' for i in range(unused))
    (root / 'Library.sirius').write_text(library, encoding='utf-8')
    source = 'import Library alias L\n'
    source += ''.join(f'rec Animal{i}(value: i64, extra{i}: i64)\n' for i in range(instances))
    source += 'def main() -> i64\n\tvar total = 0\n'
    source += ''.join(f'\ttotal += L.measure(L.identity(Animal{i}({i}, 0)))\n'
                      for _ in range(calls_per_instance) for i in range(instances))
    source += '\tprint(total)\n\treturn 0\n'
    (root / 'Main.sirius').write_text(source, encoding='utf-8')
    return f'{calls_per_instance * instances * (instances + 1) // 2}\n'.encode()


def checked_run(command):
    result = subprocess.run([str(x) for x in command], capture_output=True, timeout=180)
    if result.returncode:
        raise RuntimeError((command, result.returncode, result.stdout, result.stderr))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference', type=Path, required=True)
    p.add_argument('--compiler', type=Path, required=True)
    p.add_argument('--cc', default='clang')
    p.add_argument('--profile-reference', type=Path, help='optional reference compiler built with memory and ownership profiling')
    p.add_argument('--profile-compiler', type=Path, help='optional candidate compiler built with the same profiling flags')
    p.add_argument('--instances', type=int, default=48, help='two specializations per record type')
    p.add_argument('--unused', type=int, default=80)
    p.add_argument('--calls-per-instance', type=int, default=1,
                   help='repeat calls without increasing the specialization count')
    p.add_argument('--infer-result', action='store_true', help='omit the blind template result annotation')
    p.add_argument('--ordinary-functions', type=int, default=0,
                   help='instead benchmark this many ordinary functions')
    p.add_argument('--ordinary-modules', type=int, default=1,
                   help='spread ordinary functions (per module) across independent modules with private records')
    p.add_argument('--body-steps', type=int, default=0, help='extra arithmetic statements in each independent ordinary function')
    p.add_argument('--annotated-results', action='store_true',
                   help='explicit i64 results in the ordinary fixture (no result inference)')
    p.add_argument('--forwarding', action='store_true', help='make the ordinary functions a forward dependency chain')
    p.add_argument('--dependency-fanout', type=int, default=0,
                   help='distinct inferred callees per ordinary root')
    p.add_argument('--dependencies-first', action='store_true',
                   help='declare callees first (no-retry control for --dependency-fanout)')
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--fixture-dir', type=Path, help='save generated source files in a new directory')
    p.add_argument('--json', type=Path, required=True)
    a = p.parse_args()
    if not 1 <= a.instances <= 64 or a.unused < 0 or a.repeats < 1 or a.calls_per_instance < 1 or a.ordinary_functions < 0:
        p.error('invalid dimensions (128-specialization limit)')
    if a.ordinary_modules < 1 or (a.ordinary_modules != 1 and (not a.ordinary_functions or a.forwarding)):
        p.error('--ordinary-modules > 1 requires independent ordinary functions')
    if a.annotated_results and not a.ordinary_functions:
        p.error('--annotated-results requires --ordinary-functions')
    if a.forwarding and not a.ordinary_functions:
        p.error('--forwarding requires --ordinary-functions')
    if a.body_steps < 0 or (a.body_steps and (not a.ordinary_functions or a.ordinary_modules != 1 or a.forwarding)):
        p.error('--body-steps requires independent ordinary functions in one module')
    if a.dependency_fanout < 0 or (a.dependency_fanout and (not a.ordinary_functions or a.ordinary_modules != 1 or a.forwarding or a.annotated_results)):
        p.error('--dependency-fanout requires inferred ordinary roots in one module')
    if a.dependencies_first and not a.dependency_fanout:
        p.error('--dependencies-first requires --dependency-fanout')
    if bool(a.profile_reference) != bool(a.profile_compiler):
        p.error('supply both profiled compilers or neither')
    if a.fixture_dir and a.fixture_dir.exists():
        p.error('--fixture-dir must be a new directory')
    cc = require_cc(a.cc)
    compilers = [a.reference.resolve(), a.compiler.resolve()]
    report = dict(schema=1, platform=platform.platform(), cc=checked_run([cc, '--version']).stdout.decode().splitlines()[0], instances=a.instances, unused_templates=a.unused, calls_per_instance=a.calls_per_instance, infer_result=a.infer_result, ordinary_functions=a.ordinary_functions, ordinary_modules=a.ordinary_modules, forwarding=a.forwarding, body_steps=a.body_steps, annotated_results=a.annotated_results, dependency_fanout=a.dependency_fanout, dependencies_first=a.dependencies_first, repeats=a.repeats, rows=[])
    with tempfile.TemporaryDirectory(prefix='declaration-replay-') as td:
        root = Path(td)
        if a.ordinary_modules > 1:
            expected = ordinary_modules_fixture(root, a.ordinary_modules, a.ordinary_functions, a.annotated_results)
        elif a.dependency_fanout:
            expected = dependency_fixture(root, a.ordinary_functions, a.dependency_fanout, a.body_steps, a.dependencies_first)
        elif a.ordinary_functions:
            expected = ordinary_fixture(root, a.ordinary_functions, a.forwarding, a.body_steps, a.annotated_results)
        else:
            expected = fixture(root, a.instances, a.unused, a.calls_per_instance, a.infer_result)
        report['sources'] = {path.name: digest(path) for path in sorted(root.glob('*.sirius'))}
        if a.fixture_dir:
            a.fixture_dir.mkdir(parents=True)
            for path in root.glob('*.sirius'):
                (a.fixture_dir / path.name).write_bytes(path.read_bytes())
        for name, compiler in zip(('reference', 'prepared'), compilers):
            report['rows'].append(dict(variant=name, compiler_sha256=digest(compiler), seconds=[], cpu_seconds=[], peak_rss_kib=[]))
        for i in range(a.repeats + 1):
            for index in ((0, 1) if i % 2 == 0 else (1, 0)):
                row = report['rows'][index]
                generated = root / (row['variant'] + '.c')
                generated.unlink(missing_ok=True)
                timing = root / 'timing.txt'
                checked_run(['/usr/bin/time', '-f', '%e %U %S %M', '-o', timing, compilers[index], '--compile-modules', root, 'Main', generated])
                sha = digest(generated)
                assert row.get('generated_sha256', sha) == sha, 'nondeterministic output'
                row['generated_sha256'] = sha
                if i:
                    seconds, user, system, rss = timing.read_text().split()
                    row['seconds'].append(float(seconds))
                    row['cpu_seconds'].append(float(user) + float(system))
                    row['peak_rss_kib'].append(int(rss))
        for row in report['rows']:
            generated = root / (row['variant'] + '.c')
            binary = executable_path(root / row['variant'])
            runtime = ROOT / 'runtime'
            checked_run([cc, '-std=c11', '-O0', '-I', runtime, generated, runtime / 'sirius_rewrite_runtime.c', *link_flags(cc), '-o', binary])
            assert normalize_newlines(checked_run([binary]).stdout) == expected
            row['median_seconds'] = statistics.median(row['seconds'])
            row['median_cpu_seconds'] = statistics.median(row['cpu_seconds'])
            row['median_peak_rss_kib'] = statistics.median(row['peak_rss_kib'])
            print(row['variant'], row['median_seconds'], row['median_peak_rss_kib'])
        report['identical_generated_c'] = report['rows'][0]['generated_sha256'] == report['rows'][1]['generated_sha256']
        if a.profile_reference:
            from benchmark_memory import parse_memory
            from benchmark_ownership import parse_profile
            for row, compiler in zip(report['rows'], (a.profile_reference, a.profile_compiler)):
                generated = root / 'profile.c'
                result = checked_run([compiler.resolve(), '--compile-modules', root, 'Main', generated])
                assert not result.stdout and digest(generated) == row['generated_sha256']
                memory, ownership = parse_memory(result.stderr)
                counts = parse_profile(ownership)
                assert sum(m['allocs'] for k, m in memory['kinds'].items() if not k.startswith('map_')) == counts['alloc_calls']
                row['profile'] = dict(compiler_sha256=digest(compiler), memory=memory, ownership=counts)
    a.json.parent.mkdir(parents=True, exist_ok=True)
    a.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
