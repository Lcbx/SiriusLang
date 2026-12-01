# Sirius — project directives

## Scope and sources of truth

- Active development is the self-hosted compiler rewrite in `rewrite/src/`.
  `rewrite/LANGUAGE_DESIGN.md` is authoritative for intended language semantics,
  design goals and open decisions. Its Appendix B describes the original compiler,
  not rewrite implementation status.
- Inspect the active source and tests to establish actual behavior. Use
  `rewrite/README.md` for the supported subset, `rewrite/TODO.md` for active
  priorities, and `rewrite/reusable.md` for selective reuse of the original compiler.
- The original `src/`, `bootstrap/compiler.c`, root `LANGUAGE_DESIGN.md`,
  `ROADMAP.md`, `docs/`, and `rewrite/FEATURES.md` describe the bootstrap compiler
  or its historical design. They are references, not competing specifications.
  Do not pursue old roadmap items unless they serve the rewrite.

## Language direction

Sirius is statically typed, compiled-first and functional-first, with Python-like
syntax (tab indentation, no block colons), structural typing and explicit local
state changes. Values are independent; `var` and updates cannot mutate caller
bindings. Parameters and loop bindings are immutable. Specialization is static.
Noncapturing functions and pure functional array callbacks are the v1 target;
I/O and other effects belong in sequential code (compile-time effects are also
permitted by the design). No user-facing `Any`, runtime reflection, general
pointers, capturing closures in v1, tracing GC or GPU target.

Target arrays have static rank, dynamic shape, CoW buffers and default SoA
layout for records. Fusion, SIMD and parallelism preserve semantics; numerics
are deterministic by default. Inline values, scope-based drop, inferred
borrowed/consumed parameters and copy diagnostics are the memory target;
current ARC and array-of-struct storage are transitional. The target pipeline
is AST → typed HIR → specialization → typed MIR with explicit `dup`/`drop` → C11.
MIR interpretation is a longer-term design target, not a rewrite prerequisite.

## Working rules

- Be concise. Verify source, design and tests before acting; identify a concrete
  problem or benefit. Keep changes focused. Respect open decisions rather than
  resolving them accidentally. Report divergences from the design explicitly.
- Maintain self-hosting: implement compiler logic in Sirius, Python only for
  tooling. Keep the rewrite buildable by the original compiler until it has its
  own independently reproducible C seed. Regenerate the relevant committed
  bootstrap when its generating sources change; rewrite-only changes do not
  regenerate the original seed. Do not cut over the original bootstrap implicitly.
  Rewrite-emitted C links only `rewrite/runtime/`; keep that runtime and its ABI
  independent of the legacy compiler and runtime.
- Correct first, fast second. Reuse algorithms and runtime code selectively;
  measure optimizations on relevant workloads and revert unsuccessful experiments.
  Do not require optimization analysis for correctness or prohibit legal copies.
- Test proportionately: valid/invalid programs, native C, managed ARC and CoW
  snapshots, and fixed-point builds when applicable. Use the original compiler
  or its interpreter as a reference only for matching semantics. Do not require
  a rewrite interpreter for the self-compilation milestone.
- Summarize changes, validation, limitations and regressions without exaggeration.
  Deliver incremental Git patches and project ZIPs without `.git/` or `.build/`
  when modifying the project. Update status docs when capabilities change and
  flag when these directives need revision.
- “Go on” means continue the active task or select the next worthwhile task from
  `rewrite/TODO.md`.
