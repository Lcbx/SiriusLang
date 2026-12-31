"""Locations and ordered source list for the native-only rewrite compiler.

BuildCache.rewrite_driver stages these modules by basename in its temporary
module root, so preserve their source identities while reorganizing folders.
"""
from project_paths import ROOT

REWRITE = ROOT
SOURCE = REWRITE / 'src'
DRIVERS = REWRITE / 'tests' / 'drivers'
BENCHMARKS = REWRITE / 'benchmarks'
ENTRY = SOURCE / 'main.sirius'
MODULES = tuple(SOURCE / name for name in (
    'lexer.sirius', 'parser.sirius', 'semantic.sirius', 'ir.sirius',
    'lower.sirius', 'emit_c.sirius', 'modules.sirius', 'module_fingerprints.sirius', 'escape.sirius', 'mir_interpret.sirius',
    'types.sirius', 'identity.sirius', 'function_symbols.sirius', 'literal_symbols.sirius', 'link_metadata.sirius', 'link_requirements.sirius', 'mir_flow.sirius', 'mir_cfg.sirius',
    'mir_ownership_analysis.sirius', 'mir_verify.sirius', 'mir_rewrite.sirius',
    'mir_kernel.sirius', 'mir_ownership.sirius', 'mir_regions.sirius',
    'mir_callbacks.sirius', 'mir_columns.sirius', 'mir_ranges.sirius',
    'mir_layout.sirius', 'mir_audit.sirius', 'mir_pipeline.sirius'))

# The independent seed and all rewrite-built drivers use this runtime.
BOOTSTRAP = REWRITE / 'bootstrap' / 'compiler.c'
RUNTIME = REWRITE / 'runtime'
RUNTIME_C = RUNTIME / 'sirius_rewrite_runtime.c'


def compile_rewrite_c(cc, source, output, runtime):
    from build_support import compile_c
    compile_c(cc, source, output, runtime, runtime_dir=RUNTIME)
