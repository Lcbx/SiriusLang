# Sirius project directives

## Sources of truth

Active development is the self-hosted compiler in `src/`. Inspect its source and tests before describing behavior or making changes.

- [Design](docs/LANGUAGE_DESIGN.md) specifies intended semantics and decisions. Respect open decisions and report implementation divergences.
- [Supported subset](docs/LANGUAGE_SUBSET.md) documents current behavior. [Implementation](docs/LANGUAGE_IMPLEMENTATION.md) records mechanisms, invariants and tradeoffs.
- Keep the [README](README.md) introductory and [TODO](TODO.md) focused on remaining work. Update canonical docs and remove superseded descriptions while retaining correctness contracts and reasons for rejected approaches.
- Keep benchmark/profiling runners, workloads and protocols in `benchmarks/`; reserve `tools/` for build, test and audit infrastructure. Follow the [repository placement policy](benchmarks/README.md#repository-placement) and its runner inventory. Start one-off scripts, generated benchmark files and machine-specific reports in ignored `.build/<topic>/` or temporary directories, never the root or `tools/`. Use Git history for old measurements and pre-removal source. Historical examples and library modules are porting references. [Example status](examples/README.md)

## Language direction

Sirius is statically typed, compiled-first and functional-first, with tab-indented blocks, structural types and independent values. Local updates cannot mutate caller bindings. Parameters and loop bindings are immutable. Specialization is static. The v1 target uses noncapturing functions and pure array callbacks. I/O and other effects belong in sequential code, with compile-time effects permitted by design. Exclude user-facing `Any`, runtime reflection, general pointers, capturing closures in v1, tracing GC and GPU execution.

Arrays target static rank, dynamic shape and CoW. `Array[T]` stores rows and explicit `SoA[T]` stores independently counted ordinary columns, including managed and record-valued cells. Preserve visible gather/scatter and require explicit conversion. First-class projections share buffers with owned value semantics. Check length before replacing a whole column. Measure gather, scatter and kernels before promoting optimizations. Preserve default strict numerics and prefer portable C11 auto-vectorization. Assess SIMDe against a measured baseline. C externals are trusted pure declarations.

The memory target is inline values, scope-based drop, inferred borrowing/consumption and copy diagnostics. ARC and default AoS storage are transitional. `Dict` has content equality and unspecified traversal order. `OrderedDict` is deferred.

The target pipeline is AST → typed HIR → specialization → typed MIR with explicit `dup`/`drop` → C11. The interpreter uses verified typed MIR and canonical descriptors for scalars, strings, tagged values and recursive aggregates. Consult the subset for current coverage. Self-compilation must remain independent of interpretation.

## Working rules

- Identify a concrete problem or benefit. Keep changes focused. Prefer correctness to performance and reuse algorithms selectively. Measure optimizations and revert unsuccessful experiments. Legal copies must remain correct without optimization.
- Enumerate compiler match cases or group explicitly selected alternatives into named subsets. Do not use `Parent - Handled` or equivalent aliases as catch-alls. New constructors require a deliberate decision. Complements are for intentional set algorithms, such as generic narrowing.
- Implement compiler logic in Sirius and use Python for tooling. Regenerate the independently reproducible `bootstrap/compiler.c` with `python tools/generate_bootstrap.py` after compiler source changes. Emitted C links `runtime/sirius_rewrite_runtime.c`. Preserve the relocated ABI. Legacy compiler compatibility is unnecessary.
- Before adding a benchmark or profiler, extend an existing runner where practical; otherwise use `benchmark_<topic>.py` or `profile_<topic>.py`, index it and document its reproducible protocol. Update all imports and commands on moves, remove obsolete entry points and run `python tests/test_rewrite_layout.py`. Do not commit scratch probes, local reports or backup copies.
- Test proportionately with valid and invalid programs, native C, managed ARC, CoW snapshots and fixed points as applicable. For intermediate steps, run relevant focused tests; run `python tools/test_all.py` when a milestone is achieved.
- “Go on” means continue the active work or choose a worthwhile task from [TODO](TODO.md).
