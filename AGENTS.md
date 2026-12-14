# Sirius — project directives

## Scope and sources of truth

- Active development is the self-hosted compiler in `src/`.
  `LANGUAGE_DESIGN.md` is authoritative for intended language semantics,
  design goals and open decisions, not current implementation status.
- Inspect the active source and tests to establish actual behavior. Use
  `README.md` for orientation, `docs/LANGUAGE_SUBSET.md` for the supported
  subset, `docs/LANGUAGE_IMPLEMENTATION.md` for implementation details, and `TODO.md`
  for active priorities. Recover historical reuse notes from pre-removal revisions.
- The original compiler, runtime, interpreter, seed and historical test tools
  have been removed. Recover their source from the pre-removal revision if
  needed. Historical documentation and the old standard-library sources are
  porting references, not competing specifications. See `examples/README.md` for
  examples verified with the current compiler and those awaiting porting.

## Documentation and evidence

- **Design:** `LANGUAGE_DESIGN.md` specifies intended semantics and open
  decisions, not compiler status.
- **Supported subset:** `docs/LANGUAGE_SUBSET.md` describes implemented
  behavior and limitations, verified against source and tests.
- **Implementation:** `docs/LANGUAGE_IMPLEMENTATION.md` and focused technical
  references explain current mechanisms, invariants and tradeoffs.
- **Backlog:** `TODO.md` lists remaining work and promotion gates, not a
  chronological record of completed tasks.
- **Benchmarks:** `benchmarks/` retains workloads and reproducible measurement
  protocols; `tools/` contains the runners. Write machine-specific reports
  under `.build/` by default. Keep durable conclusions and their limitations,
  not stale timing tables; use Git history for historical evidence.
- Keep the README introductory. Update the canonical document rather than
  duplicating it elsewhere. Remove superseded descriptions and completed
  backlog items; retain relevant correctness contracts and reasons for
  rejected approaches.

## Language direction

Sirius is statically typed, compiled-first and functional-first, with Python-like
syntax (tab indentation, no block colons), structural typing and explicit local
state changes. Values are independent; `var` and updates cannot mutate caller
bindings. Parameters and loop bindings are immutable. Specialization is static.
Noncapturing functions and pure functional array callbacks are the v1 target;
I/O and other effects belong in sequential code (compile-time effects are also
permitted by the design). No user-facing `Any`, runtime reflection, general
pointers, capturing closures in v1, tracing GC or GPU target.

Target arrays have static rank, dynamic shape and CoW buffers. Explicit
`SoA[T]` is column-oriented; `Array[T]` is row-oriented. Preserve visible
gather/scatter costs and do not implicitly convert between them. Fusion, SIMD and parallelism preserve semantics; numerics
are strict by default, without a cross-platform bitwise guarantee. C externals
are trusted pure declarations, not an effect-system extension. Inline values, scope-based drop, inferred
borrowed/consumed parameters and copy diagnostics are the memory target;
current ARC and default array-of-struct storage are transitional. Explicit SoA
uses inline aggregates of ordinary independently counted array columns, including
managed and composite field values. Record-valued columns remain ordinary arrays,
not implicit recursive SoA. First-class column projection returns an owned ordinary
array sharing the existing buffer; keep it zero-copy and measure gather, scatter
and numerical kernel costs before promotion. Whole-column replacement must check
lengths before changing the receiver. Prefer
portable C11 auto-vectorization first; evaluate SIMDe only against a measured
baseline and preserve default numerical semantics. `Dict` has unordered
mapping semantics and content equality; `OrderedDict` is a deferred separate
collection. Do not promise deterministic traversal of ordinary dictionaries.
The target pipeline
is AST → typed HIR → specialization → typed MIR with explicit `dup`/`drop` → C11.
MIR interpretation is a longer-term design target, not a rewrite prerequisite.

## Working rules

- Be concise. Verify source, design and tests before acting; identify a concrete
  problem or benefit. Keep changes focused. Respect open decisions rather than
  resolving them accidentally. Report divergences from the design explicitly.
- Preserve evolutionary exhaustiveness in compiler matches: enumerate cases
  explicitly, or group explicitly selected alternatives into named subsets. Do
  not use `Parent - Handled` (including named aliases of such complements) as
  a catch-all: a newly added constructor must require a deliberate decision.
  Use complements only for intentional type-set algorithms, such as generic
  narrowing, where handling every remaining alternative is the contract.
- Maintain self-hosting: implement compiler logic in Sirius, Python only for
  tooling. Keep `bootstrap/compiler.c` independently reproducible. Regenerate
  it with `python tools/generate_bootstrap.py` when compiler sources change.
  Generated C links `runtime/sirius_rewrite_runtime.c`; the previous ABI is
  preserved during relocation, and legacy compatibility is not required.
- Correct first, fast second. Reuse algorithms and runtime code selectively;
  measure optimizations on relevant workloads and revert unsuccessful experiments.
  Do not require optimization analysis for correctness or prohibit legal copies.
- Test proportionately: valid/invalid programs, native C, managed ARC and CoW
  snapshots, and fixed-point builds when applicable. Run `python tools/test_all.py`.
  Do not require an interpreter for self-compilation.
- Summarize changes, validation, limitations and regressions without exaggeration.
  Deliver incremental Git patches and project ZIPs without `.git/` or `.build/`
  when modifying the project. Update status docs when capabilities change and
  flag when these directives need revision.
- “Go on” means continue the active task or select the next worthwhile task from
  `TODO.md`.
