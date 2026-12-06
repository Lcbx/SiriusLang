# Development priorities

The active compiler is independently self-hosted on Linux. The original compiler has been removed. The [language design](LANGUAGE_DESIGN.md) defines intended semantics; the [supported subset](docs/LANGUAGE_SUBSET.md) records current behavior and [language implementation](docs/LANGUAGE_IMPLEMENTATION.md) describes the compiler and optimization policies. This is an active backlog, not a feature inventory or a running changelog. Earlier milestones remain in the historical rewrite plan in pre-removal revisions; measurements remain in the benchmark reports.

## Compiler memory: measured work and deferred investigations

The current allocation campaign has addressed the demonstrated body overlaps and major clone lineages. Prioritize language conformance and correctness gates unless new phase-specific evidence identifies a substantial remaining memory cost.

### Deferred opportunities (reopen with new evidence)

- Final combined-mode compaction lifetimes: investigate only if profiling attributes substantial overlap to this pass; preserve the original module returned on errors.
- Transitive borrow read histories (`ir.expand_borrow_reads`): original and expanded rows overlap, but recent loan work substantially reduced allocation churn with little peak benefit. Reopen if read-history attribution establishes a material cost.
- Lazy generic payload allocation: assess independently of the immortal i64 empty-header comparison. Specialized i64 arrays already defer empty payloads. Both flags remain opt-in; do not make a generic sentinel a prerequisite for lazy payloads. [Measurements](benchmarks/memory/empty-arrays.md) show allocation savings but mixed timing.

### Rejected or inconclusive experiments

- Fused pruning and arena-coordinate remapping increased peak heap by 0.64% despite fewer allocations. Reverted; do not revisit solely because `ir.prune` remains a peak label. A materially different compaction mechanism is needed. [Report](benchmarks/memory/mir-loan-predecessors.md).
- Exact-capacity decoded flows reduced growth requests but not peak bytes. No capacity API added. [Report](benchmarks/memory/mir-flow-cow.md).

Completed work and raw evidence: [array sites](benchmarks/memory/array-sites.md), [flow lifetimes](benchmarks/memory/mir-lifetimes.md), [body lifetimes](benchmarks/memory/mir-body-overlap.md), [flow CoW and final ID remap](benchmarks/memory/mir-flow-cow.md), [loan predecessors](benchmarks/memory/mir-loan-predecessors.md), [loan worklist](benchmarks/memory/mir-loan-walk.md), [parser imported-member CoW](benchmarks/memory/parser-imported-cow.md), [specialization worklist](benchmarks/memory/mir-specialization-worklist.md), [progressive C emission](benchmarks/memory/mir-emission-lifetimes.md).

## Correctness and promotion gates

Ownership optimization must remain optional for correctness. Keep the conservative and scope-only differential paths, exact ARC scans, native loan audit, independent occupancy checker and ordinary MemorySanitizer tests. Their remaining trust boundaries are documented in [implementation](docs/LANGUAGE_IMPLEMENTATION.md) and [runtime contracts](runtime/README.md).

- [ ] Complete native Windows fixed-point and ownership tests; run the [slot promotion benchmark](benchmarks/frames/README.md) with verified PE stack reservations. Linux evidence favors physical reuse (51–97% lower observed stack-write extent); dense remains default until the Windows gate is met. Do not couple promotion to combined lifetime cleanup.
- [ ] Extend lexical lifetime/last-use/borrow verification for any demonstrated remaining cases: multiple-definition loans, path-sensitive mutation, overwrites, consumes, loop/branch joins and early exits. Check transitive owners, nested aggregates and repeated operands. Preserve sparse initialization in ordinary (non-ARC) builds. The existing audit layers are complementary, not a proof against common-mode emitter or runtime-helper faults.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance evidence. Check scope-edge resets before considering scratch regions.
- [ ] Assess static literal pooling separately: descriptor ABI cost, extra heap word, native portability, ARC/loan correctness and actual timing/RSS. Ordinary heap strings remain default. See [measurements](benchmarks/static_literals/README.md).

## Observable language conformance

- [ ] Extend `Dict` to structural hashable keys and eventually safe library buffers. Preserve order-independent mapping equality and snapshot iteration; do not require insertion order. Re-run dictionary ownership benchmarks after representation changes.
- [ ] Defer `OrderedDict` until a concrete ordered-mapping use case and its equality/API decisions are settled (§6.5). Preserve insertion order across replacement, growth and CoW when implemented.
- [ ] Enforce valid UTF-8 at construction, slicing and input boundaries; expand `str` to all supported types. Keep byte/code-point semantics distinct. D22's `u8` API remains proposed.
- [ ] Reject composite equality that requires unsupported equality as new types are introduced. Direct whole-array equality is proposed (D15), not accepted; direct and nested `Dict` equality use the same mapping semantics.
- [ ] Finish practical specialization/result inference, symbol-table migration if still needed, comparison and output operations; verify actual source and tests before extending the compiler-authoring subset.
- [ ] Audit remaining syntax and core semantics: tab indentation/continuation, record spreading/deletion, computed fields, destructuring, methods, guaranteed self-tail recursion, union coercion and binder ordering, re-exports and compile-time constants. Extend general member calls and ordinary indexing with static bounds proofs.
- [ ] Resolve proposals before implementation: multiple assignment (D8), generic syntax (D26), refutable bindings and nested patterns, optional matching and newtypes (D4/D14). No escaping closures; scoped captures remain a proposal (D2).

## Architecture for arrays, numerics and execution

- [ ] Generalize canonical type descriptors and separate logical operations from physical layout. Comparison capabilities and C storage-family selection have shared classifiers. `CArrayLayout` now carries element identity, current array ABI family and managed-cell requirements; constructors and rewraps share cell ABI emission. The opt-in grouped primitive-column SoA prototype uses the existing opaque handle and ARC ABI, and has differential/self-hosting coverage. It removes record padding. Single-observation adjacent field reads now copy only the selected cell, cutting the measured scan workload time by 47–49%; full-row gathers remain for escaping or multiply observed records. The newer span-based scalar access is faster than AoS on the matched scan benchmark; this does not establish a default-policy or general throughput benefit. [Grouped baseline](benchmarks/memory/soa-grouped.md), [field-read measurements](benchmarks/memory/soa-column-reads.md). Borrowed contiguous byte spans now support typed fixed-size loads without alignment assumptions. The standalone C numerical benchmark establishes a scalar/auto-vectorized reference; Sirius does not yet lower whole loops to kernels. [Kernel evidence](benchmarks/numerics/README.md). Next investigate hoisting read-only span acquisition for a narrowly proven modular reduction, then direct column updates and independent column CoW; independently counted columns require a separate call/slot/ARC representation contract. Review enum identity, boxed recursion (D9), layout and per-column reference counts (D12/D13) before broadening representation.
- [ ] Add integer widths, floating-point types, strict explicit conversions and correctly rounded decimal parsing. Preserve wrapping, traps, explicit FMA and deterministic reductions; no fast-math default. Revisit collection equality identity shortcuts before supporting non-reflexive floating-point values (NaN). D16–D18 remain proposals.
- [ ] Static rank/dynamic shape, array projections and default SoA for records: prioritize SIMD-ready flat primitive access, direct field updates and independent column CoW; then first-class projections, nested/managed columns and gathers. Grouped experimental columns are not the target ABI. Migrate dictionaries to safe Sirius-native buffer primitives when prerequisites exist.
- [ ] Noncapturing first-class functions, contextual specialization and pure callbacks; then correct unfused `map`, `filter`, `generate`, reductions, broadcasting and library numerics. Make SIMD across elements a primary SoA objective. Establish scalar elementwise kernels, prove bounds and independence, then compare C auto-vectorization against optional SIMDe/explicit intrinsics (addition, dot, particle integration, masks and snapshot updates). Fuse kernels without changing traps or floating-point semantics; parallelism follows reference tests. Thread confinement, flat parallel types and frozen `Shared[T]` depend on D5.
- [ ] Implement the reference MIR interpreter and compile-time execution. Keep typed HIR/MIR verification and native semantics aligned; settle staging (D28), portable artifacts, module fingerprints, call adapters and FFI (D29–D33) before committing to a portable ABI. The original artifact formats are not a compatibility goal.
- [ ] Port useful examples and `Std` library modules only against current semantics. See [example index](examples/README.md) and [library status](stdlib/README.md).

## Evidence-gated allocation and ownership work

- [ ] Improve escape analysis only with a concrete target. Current `--escape-report` is conservative, intraprocedural, flow/field-insensitive; a flag-free site is not a proof of bounded lifetime. Track callees, loop reset lifetimes and per-object size/lifetime only as needed.
- [ ] Before frame/scratch allocation, compare allocation-eliminating alternatives, reserved region bytes, RSS, timings and ownership/copy volume. The [backing memory measurements](benchmarks/memory/README.md) show scratch churn with tiny peak live memory; shared accumulation is dominated by CoW, not an allocator issue. Start only with proven bounded, nonescaping trivial-element storage; handle managed-child drops before bulk reclamation. Prove no live value or borrow crosses a reset. Keep unproven/escaping buffers on heap; no implicit promotion or caller-region ABI changes initially. Region syntax remains uncommitted (D21).
- [ ] Profile additional ownership transfers, field-sensitive updates, scalar scheduling or buffer reuse only after identifying a missed case. Avoid speculative caches or full logical-slot compaction; prior experiments are recorded in [frame reports](benchmarks/frames/README.md), [ownership reports](benchmarks/ownership/README.md) and [rejected slot-name caches](benchmarks/computed_strings/slot-name-experiments/README.md).
- [ ] Copy diagnostics, strictness, tracer, handles and pools follow the design's open decisions (D19/D20). No runtime record reference counts or general pointer semantics.

## Validation and working rules

See [AGENTS.md](AGENTS.md) for contributor rules and [tooling](docs/TOOLING.md) for commands. Check current code and tests before treating a checklist entry as outstanding. Maintain the self-hosting fixed point and regenerate the seed after compiler-source changes. Compare matched workloads and report regressions, allocation volume versus peak bytes, and observed timings separately. Preserve raw evidence in benchmark reports, not in this backlog. Move completed work out of TODO once its implementation/status and evidence are recorded.
