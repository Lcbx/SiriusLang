# Development priorities

The compiler is independently self-hosted on Linux. See [design](LANGUAGE_DESIGN.md), [supported subset](docs/LANGUAGE_SUBSET.md) and [implementation](docs/LANGUAGE_IMPLEMENTATION.md) for semantics and current capabilities. This backlog lists remaining work, not completed milestones.

## Current priorities

- [ ] Investigate any reproducible self-compilation slowdown after ordinary checked-fact reuse. An initial matched comparison did not reproduce it; use larger samples and stage attribution before modifying the shared checker.
- [ ] Investigate obsolete declaration-location metadata or remaining template/source-graph retention only with new evidence of a material cost. Processed ordinary units are released during lowering; the loader still parses the complete graph first. Bounded resumption already avoids most repeated prefix checking; do not retain a stack of full body snapshots without a measured need. Avoid a second type checker or compile-time reflection as a workaround. See [specialization](docs/generics.md).

## Correctness and promotion gates

- [ ] Complete native Windows fixed-point and ownership tests; run the [slot promotion benchmark](benchmarks/frames/README.md#slot-reuse-promotion-assessment) with verified PE stack reservations. Dense remains default until the Windows gate is met; combined lifetime cleanup is independent.
- [ ] Extend lexical lifetime/last-use/borrow verification for demonstrated remaining cases: multiple-definition loans, path-sensitive mutation, overwrites, consumes, loop/branch joins, early exits and transitive owners. Preserve sparse initialization and independent ARC, loan, occupancy and ordinary MemorySanitizer checks.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance evidence. Check scope-edge resets before considering scratch regions.
- [ ] Assess static literal pooling separately: descriptor ABI cost, portability, ARC/loan correctness, timing and RSS. Ordinary heap strings remain default.

## Language conformance

- [ ] Extend `Dict` to structural hashable keys and eventually safe library buffers. Preserve order-independent mapping equality and snapshot iteration. Defer `OrderedDict` until concrete use cases and equality/API decisions are settled (§6.5).
- [ ] Enforce valid UTF-8 at construction, slicing and input boundaries; expand `str` to supported types. Keep byte/code-point semantics distinct; D22 remains proposed.
- [ ] Reject composite equality requiring unsupported equality as new types are introduced. Direct array equality remains open (D15).
- [ ] Audit tab indentation/continuation, record spreading/deletion, computed fields, destructuring, methods, self-tail recursion, union coercion and binder ordering, re-exports and compile-time constants. Extend general member calls and static bounds proofs.
- [ ] Resolve proposals before implementation: multiple assignment (D8), remaining generic syntax (D26), refutable bindings, nested patterns, optional matching and newtypes (D4/D14). No escaping closures; scoped captures remain a proposal (D2).

## Numerics, collections and execution

- [ ] Generalize canonical descriptors and separate logical operations from physical layout. Review enum identity, boxed recursion (D9), layout and per-column reference counts (D12/D13). Preserve explicit AoS/SoA distinction, independent column CoW, visible gather/scatter and equal-length invariant; historical automatic layout remains differential-only.
- [ ] Finish explicit `SoA[T]` elaboration as an inline record of ordinary column arrays while retaining logical type identity and equal-length checks. Row construction, gathering (checked/optional), scattering and append (including nested self-append) now use ordinary array/record MIR; legacy direct row forms are rejected by the verifier. Shared ownership, range/uniqueness and storage-path analysis preserve independent column CoW. Logical copies and lengths now use ordinary `CopyRecord` and physical `ArrayLength` paths; explicit SoA and ordinary record-array reductions use ordinary range-proven loops (the dedicated explicit reduction matcher was retired after matched vectorization/throughput measurements). Consuming i64/f64 array-field regions use ordinary aggregate decomposition and reconstruction for records and all SoA values; single-column replacement uses a closed single-array numeric extent proof or an ordinary saved-length comparison and diagnostic trap. The private native wrapper is retired. Remaining work: review logical descriptors, invariant enforcement and type elaboration for further simplification. Assess redundant scatter and successful optional-gather bounds checks, compound field reads and nested consuming extraction overhead. Preserve the checked whole-column replacement contract. The historical automatic-layout experiment is separate.
- [ ] Add integer widths, `f32`, contextual numeric literals, floating module constants, reduction-order semantics and float-key equivalence/hashing. Preserve wrapping, traps and strict FP flags. D16–D18 remain proposals.
- [ ] Extend array kernels beyond current rank-one and bounded single-block DAGs. Assess multidimensional shapes separately, floating division fusion and additional safe field-region patterns. Avoid arbitrary loop pattern recognizers.
- [ ] Prefer ordinary library transforms and general checked array/loop optimization. Extend verified zero-based i64/f64 array range facts to other trivial cells, nested cyclic bodies, cross-block index aliases and additional explicit SoA storage patterns only with measured benefit (numeric column bounds, multiple i64-column guards and single-location f64 guards already work); revisit multiple f64 guards or extending bounds to independent array receivers only with new evidence; extend guarded uniqueness beyond scalar/proven-access loops only with evidence, and assess N-ary broadcasting and callback fusion before retiring `map_intrinsic` or migrating `fma` into `Std.Numeric`; purity does not establish nontrapping behavior. Do not detach a shared receiver eagerly before an empty loop, a potential trap or an observable effect; preserve snapshots and retain a checked fallback. Assess further dynamic `Fn` transfer opportunities only against measured copy costs: repeated arguments and further callback specialization. Context-free generic function references, explicit type arguments and contextual inference through arbitrary indirect calls remain deferred.
- [ ] Extend C interop only with explicit ABI contracts: C-string conversion/lifetime and embedded NUL, opaque types, aggregate/borrowed-buffer layouts and package/link flags. All externals assumed pure (D33); arbitrary native code stays native-only.
- [ ] Implement reference MIR interpretation and compile-time execution. Keep typed verification/native semantics aligned; settle staging (D28), portable artifacts, module fingerprints, call adapters and FFI (D29–D33). Legacy artifact compatibility is not required.
- [ ] Port useful [examples](examples/README.md) and [library modules](stdlib/README.md) against current semantics.

## Evidence-gated allocation and ownership

The earlier compiler-memory campaign addressed major body overlaps and clone lineages. Reopen the following only with new attribution:

- Final combined-mode compaction lifetimes and transitive borrow read histories: investigate substantial remaining overlap, preserving error snapshots.
- Lazy generic payload allocation independently of the immortal i64 empty-header comparison. Both flags remain opt-in; specialized i64 arrays already defer empty payloads.
- Fused pruning/remapping, exact-capacity decoded flows, full logical-slot compaction and slot-name caches were rejected or inconclusive. Fewer allocations alone did not establish an improvement; require a different mechanism or new evidence.
- Escape reports are conservative and intraprocedural; absence of a flag is not a bounded-lifetime proof. Track callees, loop reset lifetimes and object sizes only for concrete targets.
- Before scratch/frame allocation compare allocation-eliminating alternatives, reserved bytes, RSS, timing and copy volume. Scratch churn may have little peak cost; shared accumulation is dominated by CoW. Prove bounded, nonescaping storage and that no live value or borrow crosses reset; handle managed-child drops before bulk reclamation. No implicit promotion or caller-region ABI changes initially (D21).
- Copy diagnostics, strictness, tracer, handles and pools follow D19/D20. No runtime record reference counts or general pointer semantics.

See [AGENTS.md](AGENTS.md), [tooling](docs/TOOLING.md) and [benchmark protocols](benchmarks/README.md). Measure like-for-like workloads; keep generated reports out of the active documentation. Regenerate the seed after compiler-source changes.