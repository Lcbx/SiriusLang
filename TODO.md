# Development priorities

The active compiler is independently self-hosted on Linux. The original compiler has been removed. The [language design](LANGUAGE_DESIGN.md) defines intended semantics; the [supported subset](docs/LANGUAGE_SUBSET.md) records current behavior and [language implementation](docs/LANGUAGE_IMPLEMENTATION.md) describes the compiler and optimization policies. This is an active backlog, not a feature inventory or a running changelog. Earlier milestones and measurements remain in [the historical rewrite plan](docs/history/rewrite-plan.md) and the benchmark reports.

## Next: reduce remaining MIR allocation costs

The [array site profile](benchmarks/memory/array-sites.md) attributes 99% of the simultaneous generic-array payload peak to five constructor lineages. The [flow lifetime change](benchmarks/memory/mir-lifetimes.md) releases decoded rows after their borrow rewrite. The [body lifetime change](benchmarks/memory/mir-body-overlap.md) separates call signatures from bodies and replaces superseded functions in the owned module, reducing the next matched peak requested heap by 9.0% with unchanged CoW copy counts. The independent generic-payload maximum remains unchanged.

The [decoded-flow and remap measurements](benchmarks/memory/mir-flow-cow.md) reduce logical generic-array copying by 19.2% and the matched default heap peak by 16.5%. Exact-capacity construction reduced growth requests but not peak bytes; no capacity API was added.

The [pruning and loan predecessor investigation](benchmarks/memory/mir-loan-predecessors.md) removes per-instruction predecessor arrays from loan analysis, reducing i64 allocation requests by 34.7% in dense mode and 30.4% in combined mode, with a 1.17% combined peak reduction. Fusing pruning with coordinate remapping did not reduce peak heap and was reverted. The [loan worklist investigation](benchmarks/memory/mir-loan-walk.md) replaces the growing queue with direct predecessor walks and reusable deferred alternatives, reducing i64 resize request volume by 13.0% / 13.6% with negligible peak savings.

The [imported-member parser investigation](benchmarks/memory/parser-imported-cow.md) eliminates all 101 measured parser-node clones (16.89 MB logical copying), reducing total generic-array copying by 55.9% and dense peak heap by 2.70%. Combined peak is unchanged.

- [ ] Inspect the earlier specialization worklist in `lower_graph`, which still rebuilds all bodies even when no generic call is resolved. Investigate ways to eliminate the remaining pruning input/output overlap without adding a source-level capacity or truncation primitive solely for compiler memory. The remaining peak labels are `ir.prune` and `ir.expand_borrow_reads`; investigate transitive read-history storage (especially duplicated original/expanded rows) separately from combined-mode compaction and C-emission lifetimes. Avoid recomputation and preserve diagnostics.
- [ ] Assess lazy generic payload allocation independently of the immortal i64 empty-header comparison. Specialized i64 arrays already defer empty payloads. Both flags remain opt-in; do not make a generic sentinel a prerequisite for lazy payloads. The [empty-array measurements](benchmarks/memory/empty-arrays.md) establish allocation savings but mixed timing for the lazy policy.

## Correctness and promotion gates

Ownership optimization must remain optional for correctness. Keep the conservative and scope-only differential paths, exact ARC scans, native loan audit, independent occupancy checker and ordinary MemorySanitizer tests. Their remaining trust boundaries are documented in [implementation](docs/LANGUAGE_IMPLEMENTATION.md) and [runtime contracts](runtime/README.md).

- [ ] Complete native Windows fixed-point and ownership tests; run the [slot promotion benchmark](benchmarks/frames/README.md) with verified PE stack reservations. Linux evidence favors physical reuse (51–97% lower observed stack-write extent); dense remains default until the Windows gate is met. Do not couple promotion to combined lifetime cleanup.
- [ ] Extend lexical lifetime/last-use/borrow verification for any demonstrated remaining cases: multiple-definition loans, path-sensitive mutation, overwrites, consumes, loop/branch joins and early exits. Check transitive owners, nested aggregates and repeated operands. Preserve sparse initialization in ordinary (non-ARC) builds. The existing audit layers are complementary, not a proof against common-mode emitter or runtime-helper faults.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance evidence. Check scope-edge resets before considering scratch regions.
- [ ] Assess static literal pooling separately: descriptor ABI cost, extra heap word, native portability, ARC/loan correctness and actual timing/RSS. Ordinary heap strings remain default. See [measurements](benchmarks/static_literals/README.md).

## Observable language conformance

- [ ] Implement insertion-ordered dictionaries, including replacement, growth, managed entries and iteration snapshots. Re-run dictionary ownership benchmarks after representation changes.
- [ ] Enforce valid UTF-8 at construction, slicing and input boundaries; expand `str` to all supported types. Keep byte/code-point semantics distinct. D22's `u8` API remains proposed.
- [ ] Reject composite equality that requires unsupported equality. Direct whole-array equality is proposed (D15), not accepted.
- [ ] Finish practical specialization/result inference, symbol-table migration if still needed, comparison and output operations; verify actual source and tests before extending the compiler-authoring subset.
- [ ] Audit remaining syntax and core semantics: tab indentation/continuation, record spreading/deletion, computed fields, destructuring, methods, guaranteed self-tail recursion, union coercion and binder ordering, re-exports and compile-time constants. Extend general member calls and ordinary indexing with static bounds proofs.
- [ ] Resolve proposals before implementation: multiple assignment (D8), generic syntax (D26), refutable bindings and nested patterns, optional matching and newtypes (D4/D14). No escaping closures; scoped captures remain a proposal (D2).

## Architecture for arrays, numerics and execution

- [ ] Generalize canonical type descriptors and separate logical operations from physical layout. Review enum identity, boxed recursion (D9), layout and per-column reference counts (D12/D13) before representation changes.
- [ ] Add integer widths, floating-point types, strict explicit conversions and correctly rounded decimal parsing. Preserve wrapping, traps, explicit FMA and deterministic reductions; no fast-math default. D16–D18 remain proposals.
- [ ] Static rank/dynamic shape, array projections and default SoA for records: start with flat primitive columns, then nested columns and gathers. Migrate dictionaries to safe Sirius-native buffer primitives when prerequisites exist.
- [ ] Noncapturing first-class functions, contextual specialization and pure callbacks; then correct unfused `map`, `filter`, `generate`, reductions, broadcasting and library numerics. Evaluate fusion, SIMD and parallelism after semantics and reference tests are established. Thread confinement, flat parallel types and frozen `Shared[T]` depend on D5.
- [ ] Implement the reference MIR interpreter and compile-time execution. Keep typed HIR/MIR verification and native semantics aligned; settle staging (D28), portable artifacts, module fingerprints, call adapters and FFI (D29–D33) before committing to a portable ABI. The original artifact formats are not a compatibility goal.
- [ ] Port useful examples and `Std` library modules only against current semantics. See [example index](examples/README.md) and [library status](stdlib/README.md).

## Evidence-gated allocation and ownership work

- [ ] Improve escape analysis only with a concrete target. Current `--escape-report` is conservative, intraprocedural, flow/field-insensitive; a flag-free site is not a proof of bounded lifetime. Track callees, loop reset lifetimes and per-object size/lifetime only as needed.
- [ ] Before frame/scratch allocation, compare allocation-eliminating alternatives, reserved region bytes, RSS, timings and ownership/copy volume. The [backing memory measurements](benchmarks/memory/README.md) show scratch churn with tiny peak live memory; shared accumulation is dominated by CoW, not an allocator issue. Start only with proven bounded, nonescaping trivial-element storage; handle managed-child drops before bulk reclamation. Prove no live value or borrow crosses a reset. Keep unproven/escaping buffers on heap; no implicit promotion or caller-region ABI changes initially. Region syntax remains uncommitted (D21).
- [ ] Profile additional ownership transfers, field-sensitive updates, scalar scheduling or buffer reuse only after identifying a missed case. Avoid speculative caches or full logical-slot compaction; prior experiments are recorded in [frame reports](benchmarks/frames/README.md), [ownership reports](benchmarks/ownership/README.md) and [rejected slot-name caches](benchmarks/computed_strings/slot-name-experiments/README.md).
- [ ] Copy diagnostics, strictness, tracer, handles and pools follow the design's open decisions (D19/D20). No runtime record reference counts or general pointer semantics.

## Validation and working rules

See [AGENTS.md](AGENTS.md) for contributor rules and [tooling](docs/TOOLING.md) for commands. Check current code and tests before treating a checklist entry as outstanding. Maintain the self-hosting fixed point and regenerate the seed after compiler-source changes. Compare matched workloads and report regressions, allocation volume versus peak bytes, and observed timings separately. Preserve raw evidence in benchmark reports, not in this backlog. Move completed work out of TODO once its implementation/status and evidence are recorded.
