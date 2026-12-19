# Development priorities

The compiler is independently self-hosted on Linux and Windows with MinGW GCC. See [design](LANGUAGE_DESIGN.md), [supported subset](docs/LANGUAGE_SUBSET.md) and [implementation](docs/LANGUAGE_IMPLEMENTATION.md) for semantics and current capabilities. This backlog tracks remaining work; the evidence-gated section records paused investigations rather than active tasks.

## Correctness and promotion gates

- [ ] Complete native Windows ownership tests and run the [slot promotion benchmark](benchmarks/frames/README.md#slot-reuse-promotion-assessment) with verified PE stack reservations. Dense remains default until the Windows gate is met; combined lifetime cleanup is independent.
- [ ] Extend independent borrowed-lifetime verification for genuinely untested path-sensitive owner overwrite/consume combinations and transitive owner chains, with concrete counterexample fixtures. The existing loan and occupancy regressions already cover joins, backedges, physical loan-cell reuse, lexical exits, bad projections and ordered-operand faults; do not treat these as missing infrastructure. Preserve sparse initialization and independent ARC, loan, occupancy and ordinary MemorySanitizer checks.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance evidence. Check scope-edge resets before considering scratch regions.
- [ ] Assess static literal pooling separately: descriptor ABI cost, portability, ARC/loan correctness, timing and RSS. Ordinary heap strings remain default.

## Language conformance

- [ ] Extend module-level constant initializers to include type cardinality. This is superseded by general initializers (C2 of the [compile-time execution plan](#compile-time-execution-plan-d28)); add no further special cases. Consider checked explicit integer-to-enum conversion separately when there is a concrete use case; consider shared immutable enum value arrays only with evidence.
- [ ] Extend `Dict` to structural hashable keys and eventually safe library buffers. Preserve order-independent mapping equality and snapshot iteration. Defer `OrderedDict` until concrete use cases and equality/API decisions are settled (§6.5).
- [ ] Enforce valid UTF-8 at construction, slicing and input boundaries; expand `str` to supported types. Keep byte/code-point semantics distinct; D22 remains proposed.
- [ ] Decide and implement direct array equality only after resolving D15. Function-valued composites already reject equality recursively; preserve that check when adding new type categories.
- [ ] Implement the remaining surface gaps: record spreading/deletion and computed fields, destructuring, self-tail recursion, supported union coercions, and source re-exports. Local first-parameter `this` method calls and compound `.=` are already implemented; extend member calls to imported extension methods and function-valued fields while retaining ambiguity checks. Test tab continuation and binder ordering against concrete failing cases, and extend static bounds proofs. Module constants are tracked separately above.
- [ ] Resolve proposals before implementation: multiple assignment (D8), general type expressions and compound set-expression bindings outside existing match patterns (D26), refutable bindings, nested patterns, optional matching and newtypes (D4/D14). Explicit generic arguments and generic subset matching/narrowing are already implemented. No escaping closures; scoped captures remain a proposal (D2).

## Numerics, collections and execution

- [ ] Resolve and implement concurrency proposals D5, D34 and D35: structured task scopes, channels, move-or-freeze transfers and scheduling, with shared native/interpreter semantics. Preserve deterministic pure scopes, explicit channel close and the progress rules; keep implicit parallel transformations' flat-only restriction separate. Resolve open API and representation details before treating them as guarantees. Follow the [concurrency implementation plan](#concurrency-implementation-plan-d5-d34-d35).
- [ ] Generalize canonical descriptors beyond the implemented explicit `SoA[T]` logical/physical split. Review enum identity, boxed recursion (D9), remaining layout contracts and per-column reference counts (D12/D13). Preserve explicit AoS/SoA distinction, independent column CoW, visible gather/scatter and equal-length invariant.
- [ ] Assess general array/aggregate optimizations only with measured benefit: cross-block extent facts and call summaries, redundant scatter checks, conditional bounds beyond single-entry true fallthrough chains, richer equivalent-index proofs, and consuming extraction/restoration beyond the current straight-line balanced paths and consecutive leaf updates. Keep the shared inline-field path and writeback helpers aligned with the restoration proof; review remaining paired growth-path matching before adding more isolated patterns.
- [ ] Add integer widths, `f32`, contextual numeric literals, floating module constants (through C2 of the [compile-time execution plan](#compile-time-execution-plan-d28)), reduction-order semantics and float-key equivalence/hashing. Preserve wrapping, traps and strict FP flags. D16–D18 remain proposals.
- [ ] Extend array kernels beyond current rank-one and bounded single-block DAGs. Assess multidimensional shapes separately, floating division fusion and additional safe field-region patterns. Avoid arbitrary loop pattern recognizers.
- [ ] Prefer ordinary library transforms and general checked array/loop optimization. Extend verified zero-based i64/f64 array range facts to other trivial cells, nested cyclic bodies, cross-block index aliases and additional explicit SoA storage patterns only with measured benefit (numeric column bounds, multiple i64-column guards and single-location f64 guards already work); revisit multiple f64 guards or extending bounds to independent array receivers only with new evidence; extend guarded uniqueness beyond scalar/proven-access loops only with evidence, and assess N-ary broadcasting and callback fusion before retiring `map_intrinsic` or migrating `fma` into `Std.Numeric`; purity does not establish nontrapping behavior. Do not detach a shared receiver eagerly before an empty loop, a potential trap or an observable effect; preserve snapshots and retain a checked fallback. Assess further dynamic `Fn` transfer opportunities only against measured copy costs: repeated arguments and further callback specialization. Context-free generic function references and contextual inference through arbitrary indirect calls remain deferred.
- [ ] Extend C interop only with explicit ABI contracts: C-string conversion/lifetime and embedded NUL, opaque types, aggregate/borrowed-buffer layouts and package/link flags. All externals assumed pure (D33); arbitrary native code stays native-only. Impure externals, opaque handles and callbacks are sequenced in the [concurrency implementation plan](#concurrency-implementation-plan-d5-d34-d35) (M1 and side track F).
- [ ] Strengthen MIR interpreter validation and address known semantic limits, including exact array-capacity overflow checks. Differential-test additional collection CoW and ARC-sensitive programs against native C. Single-file and linked-module interpretation already covers scalar `i64`/`bool`/`f64`, strings, named function values, enums, optionals, tagged unions, recursively nested records, ordinary arrays, explicit SoA and dictionaries (including indexing, updates, iteration, snapshots, numeric broadcasting and named scalar maps), as well as control flow, direct/recursive and indirect calls, arguments, text file I/O and traps. Native C blocks and `extern C def` declarations are native-only (D33). The interpreter executes the same prepared MIR as default native compilation and reuses canonical type descriptors and ordinary Sirius CoW arrays. Compile-time execution and staging (D28) remain future work, tracked in the [compile-time execution plan](#compile-time-execution-plan-d28); do not extend the bootstrap constant path. Compiled-library artifacts, packed generic AST bundles, registration and native/interpreted call adapters are deferred (D29–D32), not interpreter completion prerequisites. Legacy artifact compatibility is not required.
- [ ] Port useful [examples](examples/README.md) and [library modules](stdlib/README.md) against current semantics.

## Concurrency implementation plan (D5, D34, D35)

Tasks and channels are MIR primitives backed by the C runtime, so native code
and the interpreter share semantics. The runtime starts tasks through
compiler-generated entry adapters; the user-facing FFI callback ABI and opaque
handles are therefore off the critical path, while `impure` effect plumbing is
on it. Critical path: M0, M1, M2, M3, M4, M5. After M3 the language is
semantically complete with one running task; only M5 needs atomic reference
counts. Compiler changes are written in Sirius itself: regenerate the seed
after each.

- [ ] M0, decisions (design only): close the D35 items the first release
  needs: the `with ... as` syntax; `spawn` takes a named function and a
  context record only (lambda syntax and closure forms stay open); channel
  capacity is a required argument (no default arguments); tasks return a
  value (no unit type); no `select`, timeouts or `for` over channels. Fix the
  task stack-size and overflow policy, the Windows thread backend (Win32
  threads or winpthreads behind one runtime interface) and the MIR
  instruction set: scope open and close, spawn, join, and channel new, send,
  recv, try_send, try_recv and close. Exit: D34 and D35 are Accepted and
  LANGUAGE_DESIGN.md matches.
- [ ] M1, `impure` externals and effect plumbing: parse `extern C impure def`
  and add an effect bit to function and foreign-call MIR instructions.
  Inference is transitive; conversion to `Fn`, `map_intrinsic` and
  compile-time evaluation reject it, naming the first impure call. Add one
  `is_effectful(instr)` predicate and audit every MIR pass (callback
  specialization, buffer reuse, anything that drops, hoists, merges or
  reorders calls) to treat effectful instructions as barriers. Extend
  `tests/test_rewrite_ffi.py`: call order kept, unused call kept, rejection
  cases, a `clock_ms` example. Exit: that predicate is the only place purity
  is decided; channel operations reuse it in M2. Update the C interop bullet
  above once externals are no longer all assumed pure.
- [ ] M2, runtime and MIR primitives with one running task: add the M0
  instructions (all effectful for now), verifier and C emitter support, and
  a per-site entry adapter specialized on function, context type and result
  type. Each task is an OS thread and threads pass a single baton, so exactly
  one task runs at a time: non-atomic RC stays valid, tasks get real stacks
  with guard pages, and M5 widens the same structure. The run queue is
  deterministic FIFO with scheduling points exactly as in §8.7. Linux needs
  `-pthread` through the native build command; verify PE stack reservations
  for task stacks on Windows as in the slot promotion gate. Channels are
  refcounted runtime objects with a ring buffer reusing the `S_Array`
  copy/drop callbacks; capacity 0 is rendezvous, and unbounded is supported;
  close, send and receive follow §8.6; a send retains (CoW) or moves; freeze
  is a no-op while one thread runs. `Task[R]` is a generational handle in a
  per-scope table (stale handles trap) and scope close waits for children.
  An empty run queue with blocked tasks and no timers traps, naming the
  blocked operations. Add a concurrency suite (`test_rewrite_concurrency.py`)
  using temporary test-only open/close intrinsics to cover the §8.6 producer/consumer,
  rendezvous, close races, deadlock, FIFO order.
- [ ] M3, surface language: add `with ... as` to the lexer and parser;
  `with` accepts only scope values. The scope handle is a non-escaping type
  using the D2 escape-flag machinery (reject store, return, capture, send).
  Close the scope on every exit (`return`, `break`, `continue`, end of
  block), handled like scope-based drop. Effect inference: spawn and join
  are pure iff the callee is pure (every `Fn` is); a scope is pure iff all
  spawned functions are pure and it uses no channel. Pure scopes lower to
  sequential calls with no runtime (spawn calls the function, join returns
  the stored result): this is the reference semantics, gives deterministic
  trap order and works inside `Fn` bodies. Add `Std.Concurrency` (`Chan[T]`,
  `Task[R]`, scope); `Chan` rejects equality and hashing like function-valued
  composites. Tests: the §8.6 examples, `both[A, B]` inside `map`, escape
  rejections, each exit path, a stale `Task` handle.
- [ ] M4, interpreter parity and seeded scheduling: implement the M2
  primitives in the MIR interpreter (inline C stays native-only). Use one
  seeded scheduler policy shared by interpreter and runtime (for example
  `--sched-seed`) so equal seeds give equal interleavings and differential
  tests cover effectful programs. First check whether the interpreter
  recurses on the host stack per Sirius call (the depth guard hints at it);
  if so, tasks need an explicit frame stack before this milestone.
- [ ] M5, parallelism: audit the runtime for global mutable state
  (allocator, output buffering, trap path, hash seeds). Freeze: per-buffer
  shared flag, atomic RC only on frozen buffers, one-way mark (O(1) flat,
  proportional nested); move-or-freeze at send and spawn by the
  consumed/borrowed convention; `Shared[T]` as the explicit form. The baton
  count becomes hardware parallelism or a setting; blocked tasks release
  their slot and native calls count as running. Pure scopes may run in
  parallel, recording each task's trap and reporting the first in spawn order
  once earlier tasks finish (extends D4 and §7.6). Tests: ThreadSanitizer on
  the generated C alongside the existing MemorySanitizer checks, pure-scope
  results equal for budgets 1 to N, channel stress.
- [ ] M6, diagnostics and follow-ups: send and spawn freeze/copy diagnostics
  (§8.4 format), long-wait reports, benchmarks. Later, separate decisions:
  `select`, timeouts, cancellation, channel iteration, a lightweight-thread
  backend.
- [ ] Side track F, FFI extensions (any time after M1; not required by
  M2 to M5): opaque handle types (no equality, hashing or formatting), a
  callback ABI through generated `s_ffi_` adapters, and a way to declare
  blocking externals for the scheduler (D34). Completes D33.

Risks: optimizer passes that assume pure calls (the M1 audit is the defence);
differential tests share MIR transformations, so a bad concurrency lowering
passes on both paths (ThreadSanitizer and stress tests cover it); a thread
per task is costly with many blocked tasks and the stack policy is
unresolved, both acceptable for the first release.

## Compile-time execution plan (D28)

Module bodies execute in the MIR interpreter and register declarations for
whole-module resolution (§11, rules in 11.1). Today only the bootstrap `i64`
constant subset exists, and the interpreter is a separate CLI mode that runs a
complete verified program from `main`. Critical path: C0 to C6; C7 waits for
D32. The plan replaces the bootstrap constant path (no second evaluator), so
existing constant tests must keep passing at each step. Compiler changes are
written in Sirius itself: regenerate the seed after each.

- [ ] C0, decisions (design only): move the 11.1 rules from Proposed to
  Accepted, in particular declaration placement and scoping (rules 6 to 9),
  resolution freezing (12 to 14), lexical `compiler_arguments()` (21) and the
  `Dict` gate (18). Choose the assertion form (rule 24) and the module-level
  statement grammar. Fix the minimum D32 surface: how a build supplies
  `compiler_arguments()` for the entry package (a CLI option beside the
  existing `--`). Manifest effect grants stay deferred to C7. Write a short
  design note choosing how the evaluator drives control flow (MIR with yield
  points, or compiler-driven control flow with only expressions interpreted);
  this is the main architectural risk. Measure first whether static data
  matching runtime buffer layout or startup materialization is cheaper (C3).
  Exit: D28 items are Accepted and LANGUAGE_DESIGN.md matches.
- [ ] C1, embeddable interpreter: make the interpreter callable from the
  checker as a library, not only as a CLI. It must run from synthetic roots
  (a module-body fragment or a function) in a partial program and return
  results in a form the compiler can read. Reject `inline C` and `extern C`
  at call time, not at load, and skip `inline C` blocks, so modules that
  merely contain native code stay evaluable. Replace the fixed 128-call and
  1,000,000-step guards with configurable fuel, depth and memory budgets. A
  trap becomes a structured error with a Sirius call stack, which needs
  source locations on MIR instructions; check what exists and add what is
  missing. First check whether the interpreter recurses on the host stack per
  Sirius call; if so, deep budgets need an explicit frame stack (shared with
  concurrency M4). Exit: interpreter tests for budgets, trap reports and
  native-block rejection at call.
- [ ] C2, general constant initializers (replaces the bootstrap evaluator):
  check and evaluate `let` initializers through C1, starting with `i64`,
  `f64`, `bool` and `string`. Lower results to IR constants (bit-exact `f64`,
  strings with embedded NUL). Calls to earlier-defined pure functions work;
  forward references fail with the rule 12 diagnostic. Audit the result
  resolver: concrete results are cached by declaration and canonical argument
  types and are resolved eagerly before module body checking, which assumes an
  immutable environment. Make resolution lazy for functions run during
  evaluation, finalize it after the module completes, and key caches on the
  environment (rule 14). Resolve `let A = B | C` (union alias) against
  integer bit-or by name resolution at evaluation. Tests: existing constant
  suites unchanged, arithmetic initializers, a call to an earlier function, a
  forward-reference error, a late-overload freeze error (rule 13).
- [ ] C3, aggregate constants and static data: records, enums, unions,
  optionals, arrays (specialized integer and generic AoS storage), `SoA` and
  function references. Emit static data with an immortal reference count so
  no ARC operations occur and mutation copies (CoW), or materialize at
  startup if C0's measurement favors it. Keep the emitter aligned with the
  runtime buffer header, capacity and element layout. Emit one symbol per
  constant across importers, enforce the size cap (rule 20) and reject `Dict`
  constants until runtime iteration is insertion-ordered (D23). Make the
  ARC, loan and occupancy verifiers treat constants as shared and immortal.
  Tests: native versus interpreter reads, mutation of a copy, MemorySanitizer
  runs.
- [ ] C4, statements and conditional declarations: parse module-level `if`,
  `for`, `while`, `var`, assignment and expression statements, and make a
  declaration inside a loop a parse error (rule 6). Implement the staged
  evaluator chosen in C0: check each statement just before it runs, check
  blocks on first entry, register declarations monotonically with overload
  keyed uniqueness (rules 8 and 9), and keep module `var` out of functions
  (rule 10). Add `compiler_arguments()` and its plumbing through the single
  and module CLIs. Record the resolutions made by functions that run at
  compile time for the freeze check. Lowering and linking take synthetic
  evaluation roots as well as `main`; unselected declarations are parsed but
  not checked; `--check-modules` accepts arguments. Tests: the §11 `dot`
  example, branch scoping, duplicate registration, loop declaration parse
  error, a type error in an inactive branch accepted, a late registration
  freeze error.
- [ ] C5, context rules, limits and diagnostics: infer compile-evaluability
  transitively (no `arguments()`, file I/O or `extern C` call) with the
  first-call-in-chain error at the point of use (rule 22), reusing the
  concurrency M1 `is_effectful` predicate for impure calls. Enforce that
  `compiler_arguments()` appears only in module-level code (rule 21). Add the
  assertion form from C0, the floating-point whitelist (rule 19), default
  limits and their diagnostics (rule 27), and stop module and dependents on
  failure (rule 26). Tests: each rejected operation, limit breach reports,
  a trap with its call stack.
- [ ] C6, interfaces and incremental builds: define interface content as
  exported declarations plus exported constant values (rule 28) and include
  arguments, dependency interface hashes and effect inputs in the D31
  fingerprints and the cache key (rule 29). Add the divergent-signature lint
  (rule 30). Generic AST bundles must carry the selected declarations and the
  constant values they reference; keep this to design until separate
  compilation (D29 to D32) starts. Add the differential test that every
  compile-evaluable function agrees between interpreter and native (rule 32).
- [ ] C7, effects and packages (after D32): manifest grants made by the
  consuming package per dependency, `read_text` rooted in the package
  directory with content hashing, and denial of self-granted effects. Audit
  resource exhaustion by dependencies, and define REPL and hot-reload
  re-evaluation of module bodies (§12).

Risks: the staged checker touches the cached result resolver and the
eager function-result step, so C2 and C4 are where regressions will appear;
the interpreter is an unoptimized reference, so measure a 64K-entry table
before promising table generation, with compiled-library registration
(D29 to D32) as the later speed escape; static data couples the emitter to
the runtime buffer layout; native and interpreter share MIR transformations,
so a bad transformation passes the differential tests on both paths.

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
