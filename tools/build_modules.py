#!/usr/bin/env python3
"""Build a Sirius module graph using cached split C objects."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from build_support import (ARC_FLAGS, BuildCache, artifact_lock, link_flags,
                           register_compiler, require_cc, resolve_executable, run_command,
                           _manifest_entries)
from project_paths import ROOT


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def emission_inputs(root: Path, generated: Path) -> tuple[dict[str, str], dict[str, str]]:
    manifest = Path(str(generated) + '.modules')
    bodies = _manifest_entries(generated, manifest)
    sources = {}
    for owner, _ in bodies:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*', owner):
            raise RuntimeError('Invalid module name in compiler manifest')
        source = root.joinpath(*owner.split('.')).with_suffix('.sirius')
        sources[str(source)] = digest(source)
    literals = Path(str(generated) + '.literals.c')
    module_bodies = [path for _, path in bodies]
    units = [generated, Path(str(generated) + '.shared.h'), Path(str(generated) + '.dispatch.c'),
             literals, manifest, *module_bodies,
             *(Path(str(path) + '.literal-meta') for path in (generated, literals, *module_bodies)),
             *(Path(str(path) + '.function-meta') for path in (generated, *module_bodies)),
		     *(Path(str(path) + '.dispatch-meta') for path in (generated, Path(str(generated) + '.dispatch.c'), *module_bodies)),
             *(Path(str(path) + '.build-meta') for path in (generated, Path(str(generated) + '.shared.h'), Path(str(generated) + '.dispatch.c'), literals, *module_bodies))]
    return sources, {str(path): digest(path) for path in units}


def emission_config(compiler: Path, root: Path, entry: str, flags: list[str]) -> dict:
    environment = [(key, value) for key, value in os.environ.items() if key != 'CODEX_TOOL_CALL_ID']
    return {'version': 1, 'compiler': str(compiler.resolve()), 'compiler_sha256': digest(compiler),
            'root': str(root), 'entry': entry, 'flags': flags,
            'environment_sha256': hashlib.sha256(repr(sorted(environment)).encode()).hexdigest()}


def emission_is_current(record_path: Path, config: dict, root: Path, generated: Path) -> bool:
    try:
        record = json.loads(record_path.read_text(encoding='utf-8'))
        if record['config'] != config:
            return False
        sources, units = emission_inputs(root, generated)
        return record['sources'] == sources and record['units'] == units
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return False


def record_emission(record_path: Path, config: dict, root: Path, generated: Path) -> None:
    sources, units = emission_inputs(root, generated)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         prefix='.sirius-emission-record-', dir=record_path.parent,
                                         delete=False) as temporary:
            temporary_path = Path(temporary.name)
            json.dump({'config': config, 'sources': sources, 'units': units}, temporary, indent=2)
            temporary.write('\n')
        os.replace(temporary_path, record_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def check_link_metadata(compiler: Path, generated: Path, kind: str, audit: bool = False, static: bool = False) -> None:
    manifest = Path(str(generated) + '.modules')
    bodies = _manifest_entries(generated, manifest)
    units = [generated, *(path for _, path in bodies)]
    if kind == 'literal':
        units.append(Path(str(generated) + '.literals.c'))
    if kind == 'build':
        units.extend(Path(str(generated) + suffix) for suffix in ('.shared.h', '.dispatch.c', '.literals.c'))
    with tempfile.TemporaryDirectory(prefix='.sirius-literal-check-', dir=generated.parent) as tmp:
        path_list = Path(tmp) / 'paths'
        with path_list.open('wb') as stream:
            stream.write(b'sirius-literal-paths-v1\n')
            for unit in units:
                path = os.fsencode(str(unit) if kind == 'dispatch' else str(unit) + f'.{kind}-meta')
                stream.write(str(len(path)).encode('ascii') + b':' + path)
            stream.write(b'!')
        result = run_command([compiler, *(['--static-literals'] if kind == 'build' and static else []),
                              *(['--loan-audit'] if kind in ('build', 'dispatch') and audit else []),
                              f'--check-{kind}-metadata', path_list],
                             capture_output=True, timeout=600)
        if result.returncode:
            raise RuntimeError(f'{kind.capitalize()} metadata check failed:\n{result.stderr.decode("utf-8", errors="replace")}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root', type=Path)
    parser.add_argument('entry')
    parser.add_argument('output', type=Path)
    parser.add_argument('--compiler', help='existing Sirius compiler; default builds current sources')
    parser.add_argument('--cc', help='C compiler (default: CC or project selection)')
    parser.add_argument('--work-dir', type=Path, help='split output directory (default: .build/modules/<identity>)')
    parser.add_argument('--static-literals', action='store_true')
    parser.add_argument('--loan-audit', action='store_true')
    parser.add_argument('--cflag', action='append', default=[], help='extra C compiler flag; use --cflag=FLAG')
    parser.add_argument('--ldflag', action='append', default=[], help='extra linker flag; use --ldflag=FLAG')
    args = parser.parse_args()
    root = args.source_root.resolve()
    output = args.output.resolve()
    identity = hashlib.sha256(f'{root}\0{args.entry}\0{output}'.encode()).hexdigest()
    work = (args.work_dir or ROOT / '.build' / 'modules' / identity).resolve()
    work.mkdir(parents=True, exist_ok=True)
    generated = work / 'generated.c'
    if output in {generated, Path(str(generated) + '.shared.h'), Path(str(generated) + '.dispatch.c'),
                  Path(str(generated) + '.literals.c'), Path(str(generated) + '.modules'),
                  Path(str(generated) + '.literal-meta'), Path(str(generated) + '.literals.c.literal-meta'),
                  Path(str(generated) + '.function-meta'),
                  Path(str(generated) + '.dispatch-meta'), Path(str(generated) + '.dispatch.c.dispatch-meta'),
                  *(Path(str(generated) + suffix + '.build-meta') for suffix in ('', '.shared.h', '.dispatch.c', '.literals.c')),
                  Path(str(generated) + '.objects.json'), Path(str(generated) + '.emission.json')}:
        parser.error('output aliases a generated split input')
    if output.name.startswith(generated.name + '.module.') or output.suffix.lower() == '.sirius':
        parser.error('output aliases a source or module body')
    cache = BuildCache(require_cc(args.cc))
    compiler = register_compiler(resolve_executable(args.compiler)) if args.compiler else cache.rewrite_compiler()
    compiler_flags = (['--static-literals'] if args.static_literals else []) + (['--loan-audit'] if args.loan_audit else [])
    flags = ((*(['-DSIRIUS_STATIC_STRINGS'] if args.static_literals else []),
              *(ARC_FLAGS if args.loan_audit else ()), *args.cflag))
    output.parent.mkdir(parents=True, exist_ok=True)
    with artifact_lock(work / '.build.lock'):
        record = Path(str(generated) + '.emission.json')
        config = emission_config(compiler, root, args.entry, compiler_flags)
        reused_emission = emission_is_current(record, config, root, generated)
        if not reused_emission:
            run_command([compiler, '--split-modules', *compiler_flags, '--compile-modules', root, args.entry, generated],
                        capture_output=True, check=True, timeout=600)
            record_emission(record, config, root, generated)
        check_link_metadata(compiler, generated, 'build', args.loan_audit, args.static_literals)
        check_link_metadata(compiler, generated, 'literal')
        check_link_metadata(compiler, generated, 'function')
        check_link_metadata(compiler, generated, 'dispatch', args.loan_audit)
        objects, reused = cache.split_module_objects(generated, extra_flags=flags)
        runtime = cache.runtime(flags)
        with tempfile.TemporaryDirectory(prefix='.sirius-link-', dir=output.parent) as tmp:
            binary = Path(tmp) / output.name
            run_command([cache.cc, *objects.values(), runtime, *link_flags(cache.cc), *args.ldflag, '-o', binary],
                        capture_output=True, check=True, timeout=600)
            os.replace(binary, output)
    print(f'Built {output}; reused {len(reused)} of {len(objects)} native objects; '
          f'{"reused" if reused_emission else "generated"} whole-graph C')
    print(f'Inputs: {generated}.objects.json')


if __name__ == '__main__':
    main()
