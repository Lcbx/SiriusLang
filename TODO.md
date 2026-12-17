# Development priorities

The compiler is independently self-hosted on Linux and Windows with MinGW GCC. See [design](LANGUAGE_DESIGN.md), [supported subset](docs/LANGUAGE_SUBSET.md) and [implementation](docs/LANGUAGE_IMPLEMENTATION.md) for semantics and current capabilities. This backlog tracks remaining work; the evidence-gated section records paused investigations rather than active tasks.

## Correctness and promotion gates

- [ ] Complete native Windows ownership tests and run the [slot promotion benchmark](benchmarks/frames/README.md#slot-reuse-promotion-assessment) with verified PE stack reservations. Dense remains default until the Windows gate is met; combined lifetime cleanup is independent.
- [ ] Complete native Windows validation of UTF-8 command-line arguments. The runtime now obtains UTF-16 arguments from the Windows API and converts them strictly to UTF-8 with fresh owned `arguments()` results; the regression checks Unicode source roots, C output paths, empty/quoted arguments, trailing backslashes and non-BMP characters, and passes on Linux. Run it on Windows/MinGW to verify argument boundaries and compiler paths before closing this gate.
- [ ] Extend independent borrowed-lifetime verification for genuinely untested path-sensitive owner overwrite/consume combinations and transitive owner chains, with concrete counterexample fixtures. The existing loan and occupancy regressions already cover joins, backedges, physical loan-cell reuse, lexical exits, bad projections and ordered-operand faults; do not treat these as missing infrastructure. Preserve sparse initialization and independent ARC, loan, occupancy and ordinary MemorySanitizer checks.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance evidence. Check scope-edge resets before considering scratch regions.
- [ ] Assess static literal pooling separately: descriptor ABI cost, portability, ARC/loan correctness, timing and RSS. Ordinary heap strings remain default.

## Language conformance

- [ ] Extend module-level constant initializers to include type cardinality. Consider checked explicit integer-to-enum conversion separately when there is a concrete use case; consider shared immutable enum value arrays only with evidence.
- [ ] Extend `Dict` to structural hashable keys and eventually safe library buffers. Preserve order-independent mapping equality and snapshot iteration. Defer `OrderedDict` until concrete use cases and equality/API decisions are settled (§6.5).
- [ ] Enforce valid UTF-8 at construction, slicing and input boundaries; expand `str` to supported types. Keep byte/code-point semantics distinct; D22 remains proposed.
- [ ] Decide and implement direct array equality only after resolving D15. Function-valued composites already reject equality recursively; preserve that check when adding new type categories.
- [ ] Implement the remaining surface gaps: record spreading/deletion and computed fields, destructuring, self-tail recursion, supported union coercions, and source re-exports. Local first-parameter `this` method calls and compound `.=` are already implemented; extend member calls to imported extension methods and function-valued fields while retaining ambiguity checks. Test tab continuation and binder ordering against concrete failing cases, and extend static bounds proofs. Module constants are tracked separately above.
- [ ] Resolve proposals before implementation: multiple assignment (D8), general type expressions and compound set-expression bindings outside existing match patterns (D26), refutable bindings, nested patterns, optional matching and newtypes (D4/D14). Explicit generic arguments and generic subset matching/narrowing are already implemented. No escaping closures; scoped captures remain a proposal (D2).

## Numerics, collections and execution

- [ ] Resolve and implement concurrency proposals D5, D34 and D35: structured task scopes, channels, move-or-freeze transfers and scheduling, with shared native/interpreter semantics. Preserve deterministic pure scopes, explicit channel close and the progress rules; keep implicit parallel transformations' flat-only restriction separate. Resolve open API and representation details before treating them as guarantees.
- [ ] Generalize canonical descriptors beyond the implemented explicit `SoA[T]` logical/physical split. Review enum identity, boxed recursion (D9), remaining layout contracts and per-column reference counts (D12/D13). Preserve explicit AoS/SoA distinction, independent column CoW, visible gather/scatter and equal-length invariant.
- [ ] Assess general array/aggregate optimizations only with measured benefit: cross-block extent facts and call summaries, redundant scatter checks, conditional bounds beyond single-entry true fallthrough chains, richer equivalent-index proofs, and consuming extraction/restoration beyond the current straight-line balanced paths and consecutive leaf updates. Keep the shared inline-field path and writeback helpers aligned with the restoration proof; review remaining paired growth-path matching before adding more isolated patterns.
- [ ] Add integer widths, `f32`, contextual numeric literals, floating module constants, reduction-order semantics and float-key equivalence/hashing. Preserve wrapping, traps and strict FP flags. D16–D18 remain proposals.
- [ ] Extend array kernels beyond current rank-one and bounded single-block DAGs. Assess multidimensional shapes separately, floating division fusion and additional safe field-region patterns. Avoid arbitrary loop pattern recognizers.
- [ ] Prefer ordinary library transforms and general checked array/loop optimization. Extend verified zero-based i64/f64 array range facts to other trivial cells, nested cyclic bodies, cross-block index aliases and additional explicit SoA storage patterns only with measured benefit (numeric column bounds, multiple i64-column guards and single-location f64 guards already work); revisit multiple f64 guards or extending bounds to independent array receivers only with new evidence; extend guarded uniqueness beyond scalar/proven-access loops only with evidence, and assess N-ary broadcasting and callback fusion before retiring `map_intrinsic` or migrating `fma` into `Std.Numeric`; purity does not establish nontrapping behavior. Do not detach a shared receiver eagerly before an empty loop, a potential trap or an observable effect; preserve snapshots and retain a checked fallback. Assess further dynamic `Fn` transfer opportunities only against measured copy costs: repeated arguments and further callback specialization. Context-free generic function references and contextual inference through arbitrary indirect calls remain deferred.
- [ ] Extend C interop only with explicit ABI contracts: C-string conversion/lifetime and embedded NUL, opaque types, aggregate/borrowed-buffer layouts and package/link flags. All externals assumed pure (D33); arbitrary native code stays native-only.
- [ ] Strengthen MIR interpreter validation and address known semantic limits, including exact array-capacity overflow checks. Differential-test additional collection CoW and ARC-sensitive programs against native C. Single-file and linked-module interpretation already covers scalar `i64`/`bool`/`f64`, strings, named function values, enums, optionals, tagged unions, recursively nested records, ordinary arrays, explicit SoA and dictionaries (including indexing, updates, iteration, snapshots, numeric broadcasting and named scalar maps), as well as control flow, direct/recursive and indirect calls, arguments, text file I/O and traps. Native C blocks and `extern C def` declarations are native-only (D33). The interpreter executes the same prepared MIR as default native compilation and reuses canonical type descriptors and ordinary Sirius CoW arrays. Compile-time execution and staging (D28) remain future work; do not introduce module-constant special cases. Compiled-library artifacts, packed generic AST bundles, registration and native/interpreted call adapters are deferred (D29–D32), not interpreter completion prerequisites. Legacy artifact compatibility is not required.
- [ ] Port useful [examples](examples/README.md) and [library modules](stdlib/README.md) against current semantics.

## Evidence-gated compiler and allocation investigations

Do not treat the following as active implementation tasks. Reopen them only
when new profiling or a reproducible correctness failure identifies a target:

- Generic subset provenance: specialization conservatively rejects conflicting
  parent origins with the same structural descriptor across a linked graph.
  Revisit alias-specific origins only if a real program requires them; do not
  confuse this with the separately open type-expression work (D26).
- Cross-boundary MIR fact reuse: effects and exact type expectations already
  share an exhaustive decoder dispatch, with per-body verification/layout reuse.
  A diagnostic-only static definition scan did not establish a speedup and was
  reverted. Avoid retaining multiple decoded module generations or using stale facts.
- Ownership-demand solver seed/copy-edge caching: the dependency-driven solver
  already preserves exact conventions, diagnostics and independent verification.
  A per-visit copy-edge array experiment reduced propagation entries but slowed
  optimized execution; only revisit if repeated local scans regain a measured cost.
- Declaration-location metadata and template/source-graph retention: processed
  ordinary units are released during lowering, and bounded resumption avoids
  most repeated prefix checks. The loader still parses the whole source graph;
  avoid full body snapshot stacks or a second checker without evidence.
- Ordinary checked-fact reuse: the earlier matched comparison did not reproduce
  a slowdown; change the shared checker only for a newly reproduced regression.
- Addendum attribution: `.=` and f-string adoption showed no material regression.
  A bitset word-initialization experiment did not improve optimized compilation;
  do not revive it without new evidence. No addendum-specific optimization is
  currently required.

The earlier compiler-memory campaign addressed major body overlaps and clone lineages. Reopen the following only with new attribution:

- Final combined-mode compaction lifetimes and transitive borrow read histories: investigate substantial remaining overlap, preserving error snapshots.
- Lazy generic payload allocation independently of the immortal i64 empty-header comparison. Both flags remain opt-in; specialized i64 arrays already defer empty payloads.
- Fused pruning/remapping, exact-capacity decoded flows, full logical-slot compaction and slot-name caches were rejected or inconclusive. Fewer allocations alone did not establish an improvement; require a different mechanism or new evidence.
- Escape reports are conservative and intraprocedural; absence of a flag is not a bounded-lifetime proof. Track callees, loop reset lifetimes and object sizes only for concrete targets.
- Before scratch/frame allocation compare allocation-eliminating alternatives, reserved bytes, RSS, timing and copy volume. Scratch churn may have little peak cost; shared accumulation is dominated by CoW. Prove bounded, nonescaping storage and that no live value or borrow crosses reset; handle managed-child drops before bulk reclamation. No implicit promotion or caller-region ABI changes initially (D21).
- Copy diagnostics, strictness, tracer, handles and pools follow D19/D20. No runtime record reference counts or general pointer semantics.

See [AGENTS.md](AGENTS.md), [tooling](docs/TOOLING.md) and [benchmark protocols](benchmarks/README.md). Measure like-for-like workloads; keep generated reports out of the active documentation. Regenerate the seed after compiler-source changes.
