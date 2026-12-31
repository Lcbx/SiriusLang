# Development priorities

See the [design](docs/LANGUAGE_DESIGN.md), [supported subset](docs/LANGUAGE_SUBSET.md) and [implementation](docs/LANGUAGE_IMPLEMENTATION.md) for semantics and current behavior.

## Prioritized roadmap

The order below guides task selection; stated prerequisites take precedence over item numbers. Detailed plans and remaining work follow; correctness gates apply throughout. Verify current behavior before starting a task, and keep the design and supported subset aligned with accepted decisions and implementation.

### Decide or fix now (1–6)

- [ ] **1. Per-module C emission and caching.** Follow the [module resource plan](#module-resource-plan) to emit and cache one C file per module plus shared link units. Verify incremental builds against clean builds (D29–D32).
- [ ] **2. Source locations and diagnostics.** Carry source spans through AST and MIR, including origins of generated instructions; report both definition and use sites for generic errors. Reuse the locations and Sirius call frames for interpreter diagnostics (C1).
- [ ] **3. Integer division.** Implement accepted D7: float-only `/`, floor integer `//` and matching `%`. Migrate compiler code and tests; cover negative operands, zero and overflow traps in native and interpreted execution.
- [ ] **4. Unit, call statements and effects.** Implement `{}` as a result type, calls returning `{}` as statements, and `_ = expression` as an explicit discard, rejecting `let _`, `var _` and reads of `_`. Implement exported `impure` contracts and the other [effect boundaries](docs/LANGUAGE_DESIGN.md#55-evaluation-lambdas-and-callbacks), including builtin effects, recursive and generic cases and no impure `Fn` values (M1). Migrate affected compiler code and examples; test discarded values, effects, traps and compile-time restrictions.
- [ ] **5. Library results and file I/O.** Implement generic records and unions and a library `Result[T, E]`; use `match` for failures and defer dedicated refutable union bindings (D4/D14). The chosen structured-result filesystem API and its migration are in the [I/O plan](#standard-library-io-migration-d33) (items 12–13); retain bootstrap builtins until parity and self-hosting are verified.
- [ ] **6. Incremental facts and interfaces.** Implement the documented conservative invalidation contract: propagate cross-function facts from callee to caller through recursive cycles, include purity and other D31 facts in interface fingerprints, and track generic and overload bodies available to dependents. `module_fingerprints` supplies experimental exact, whole-graph fallback inputs and collision-checked candidates; capture and validate complete build contexts and represent verified interface facts before using them for reuse. Do not rely on cached resolutions until all inputs are represented.

### Make it pleasant and safe (7–10)

- [ ] **7. License.** Choose and add the project license.
- [ ] **8. Standard library boundary.** Assess which compiler builtins and runtime operations can move to ordinary Sirius or library C without losing semantics, diagnostics or measured performance.
- [ ] **9. Basic gaps.** Add math externals, printing of arrays and records, and a stack overflow error; preserve existing formatting and trap contracts. Math externals are native-only until item 11.
- [ ] **10. Independent random testing.** Generate valid and invalid programs or operations and check them against an independent semantic model. Native/interpreter differential tests alone cannot detect shared MIR transformation errors.

### Shrink the core and iterate faster (11–18)

- [ ] **11. String ABI and native calls from the interpreter.** Define adapters for borrowed bytes and lengths and runtime-owned results. Enable calls from the interpreter to externals in compiled modules and libraries via explicit ABI adapters, with correct ownership and effect ordering. Raise or replace the current 128-frame and 1,000,000-step-per-call limits (see C1 for configurable budgets). Runtime native calls do not permit native execution at compile time (C0).
- [ ] **12. Library file I/O.** Move file operations to the standard library, following the [I/O migration plan](#standard-library-io-migration-d33), after items 4, 5 and 11 and the `u8` part of item 13. Keep the built-in operations until interpreted programs can reach the library externals and binary round trips are available. Preserve self-hosting.
- [ ] **13. Numeric types.** Decide and implement `f32` and `u8`, with explicit layout, conversion, overflow and shift contracts, contextual numeric literals and native/interpreter parity. `u8` is a prerequisite for binary file I/O in item 12.
- [ ] **14. Incremental checking.** Skip re-checking unchanged modules when their dependency interfaces and other relevant build inputs are unchanged. Reuse only valid facts under the rules from items 1 and 6.
- [ ] **15. Version-tagged library bundles and static linking.** Follow the [module resource plan](#module-resource-plan) to ship generated C and interface metadata, the AST of exported generics and reachable declarations, and any overload bodies that dependents may inline. Implement compatibility-version checks, dependency tracking and registration (D29–D33). Precompiled concrete implementations may accelerate interpretation, but new generic instantiations (including library `Dict`) still need specialization and interpretation from AST or MIR.
- [ ] **16. Specialization limits.** Raise or remove the current 128-instance limits for generic result resolution and reachable specialization; retain useful resource-exhaustion diagnostics. Measure on the compiler and library `Dict` workloads.
- [ ] **17. Library `Dict` prerequisites.** Implement the accepted newtype and overload design (6.3–6.5, D14/D28), preserving content equality and snapshot iteration.
  - [ ] After generic records and unions (item 5), implement explicit generic `newtype` declarations with nominal identity, private fields and home-module field access; preserve structural identity of singleton unions.
  - [ ] Implement pure, explicitly typed, type-bound overloads for the fixed operator set and `len`/`str`, with automatic type-home visibility, overlap checks, contextual literals and static resolution. Handle structural fallbacks, derived comparisons and recursive custom equality/formatting. Test invalid ownership, signatures, overlap and ambiguity, imports and re-exports, and native/interpreter parity.
  - [ ] Implement checked indexing overloads and functional nested write-back, evaluating paths once and preserving snapshots and trap order: plain writes evaluate the right-hand side before the final checked write, while compound writes read the selected value before the right-hand side. Test missing keys and out-of-bounds indices with effectful or trapping right-hand sides. Plain indexing and optional writes remain outside the overload set.
  - [ ] Move-based field and element write-back (`o.d = f(o.d)`, `rows[!i] = f(rows[!i])`) when uniquely owned. It copies today, so loops over it are quadratic. Exit: nested writes scale linearly.
  - [ ] Design the snapshot iteration protocol and structural hashing/key-equivalence API and boundary. Enforce transitive key ineligibility for custom equality, with NaN and signed-zero normalization and consistent hashes.
  - [ ] Dot calls to imported functions, `{k: v}` literals, `Dict[K,V]()` and prelude availability (D24).
- [ ] **18. Migrate `Dict` to the library.** Support `d[!k] = v` with functional write-back. Start with key, value and index arrays; raw buffers are not required. Use a newtype with custom content equality independent of insertion order. Preserve existing key equivalence, CoW and iteration semantics. Benchmark compiler time and memory before and after the migration, because the compiler itself uses `Dict`, and keep nested writes linear.

### Later (19–23)

- [ ] **19. Copy diagnostics and string accumulation.** Add copy warnings (D19/D20) and fix quadratic string `+=`; measure copying, allocation and runtime before and after.
- [ ] **20. Compile-time execution.** Follow the [compile-time execution plan](#compile-time-execution-plan-d28) after settling caching, library bundle and native external-call implications.
- [ ] **21. Concurrency.** Follow the [concurrency implementation plan](#concurrency-implementation-plan-d5-d34-d35) after item 4; retain the sequential reference semantics and effect ordering.
- [ ] **22. Library numeric performance.** Let fusion see through record and newtype field operands, and inline non-recursive operator overloads before fusion, preserving trap order; today neither field operands nor wrapper calls fuse. Verify a wrapped-array expression produces one kernel. Then define a borrowed array view ABI (D33) and measure library SIMD kernels against portable C11 auto-vectorization; assess SIMDe where useful.
- [ ] **23. IntFlags.** Add a library implementation over `|` and `&` overloads after item 17.

### Side track, any time (24)

- [ ] **24. Tree-sitter.** Add grammar support and tests against representative Sirius syntax.

## Correctness and promotion gates

- [ ] Extend independent borrowed-lifetime verification where concrete counterexamples identify uncovered owner overwrites, consumes, CFG joins or transitive loan chains.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance checks. Verify remaining scope-edge resets before considering scratch allocation. Preserve sparse initialization and independent ARC, loan, occupancy and MSan checks.

## Additional language conformance

- [ ] Defer `OrderedDict` until concrete use cases and equality/API decisions (D23). Consider safe library buffers only after the array-based `Dict` migration (items 17–18).
- [ ] Enforce valid UTF-8 at input and construction boundaries and extend `str` to supported values (D22). Binary file data moves to `Array[u8]` first (see the I/O migration plan).
- [ ] Implement computed record fields, multiple assignment (D8), self-tail recursion, remaining union coercions and source re-exports. Improve contextual typing of record fields followed by spreads. Extend dot calls to imported extensions (needed by item 17) and function-valued fields with ambiguity checks. Verify tab continuation and binder ordering with concrete failures.
- [ ] Resolve remaining type-expression syntax (D26) and implement optional matching (D14); nested patterns and dedicated refutable union bindings remain deferred. Coordinate generic unions with item 5 and newtypes with item 17. Keep the active v1 callback target noncapturing.
- [ ] Port useful [examples](examples/README.md) and [library modules](stdlib/README.md).

## Additional numerics, collections and execution

- [ ] Extend layout descriptors and boxed recursion (D9, D12–D13). Preserve explicit row/column semantics, independent column CoW and length checks.
- [ ] Extend measured array optimizations: cross-block extent facts and call summaries, scatter checks, index proofs, and balanced take/restore of inline field paths (the write-back case comes first, in item 17). Keep checked fallbacks and avoid eagerly detaching before effects, traps or empty loops.
- [ ] Extend integer widths beyond `u8` as needed, floating module constants (C2), reduction-order semantics and float-key equivalence/hashing (coordinate with items 13 and 17). Preserve wrapping, traps and strict FP.
- [ ] Extend rank-one kernels and bounded DAGs with evidence. Assess ranked shapes separately. Prefer ordinary library loops. Check N-ary broadcasting and fusion before retiring `map_intrinsic` or migrating `fma`. Keep callback transfer and guard extensions evidence-driven.
- [ ] Strengthen interpreter validation and differential tests for CoW and ARC-sensitive programs alongside items 10, 11 and 15.
- [ ] Extend C interop with explicit lifetime, NUL, handle, aggregate, buffer and build/link contracts (D33). Complete effect plumbing under M1 and callbacks in side track F below.

## Module resource plan

Start with `--split-modules` and whole-graph preparation. First make an
unrelated private edit leave other modules' C and header inputs unchanged.
Independent emission and reuse of cached C depend on item 6. Skipping
unchanged checks belongs to item 14.

The longer-term goal is to compile Sirius libraries separately and link their
concrete implementations into a program using the existing C toolchain. The
Sirius compiler performs interface and resource reconciliation; the C compiler
and platform linker handle native objects, archives and executable formats.
Static linkage of Sirius library code does not require a fully static C runtime
or system libraries; any fully static executable mode needs separate toolchain
support and an explicit choice. Item 1 covers split emission and caching;
library artifacts and consumption belong to item 15. D31 compatibility versions
reject mismatches without backward compatibility; interface and ABI formats,
D32 package tooling and D33 native build/link contracts remain open.

- [x] **Protect split outputs.** [Build support](tools/build_support.py) stages
  split-module builds in a fresh directory, validates outputs and publishes the
  manifest last. It leaves unlisted bodies alone and rejects incomplete
  builds even when old bodies exist. Callers must serialize builds and readers
  of the same output set. Direct compiler invocations retain their own output
  handling.
- [ ] **Extend resource dependencies.** The [C emitter](src/emit_c.sirius)
  records function prototype, literal, map, numeric intrinsic, rewrap and
  dispatch declaration uses while emitting each function, including unfused
  fallbacks. Map helpers depend on their target's prototype; nested rewraps
  depend on child conversions. Per-unit type roots include function slots and
  prototype signatures, with descriptor dependencies closed in layout order.
  Storage and index helpers are selected conservatively by the resulting C
  storage families; native C retains graph-wide access to them.
  Definitions remain separate so mutual recursion needs no definition ordering.
  Model the remaining shared and entry/dispatch resources explicitly.
- [ ] **Place resources per translation unit.** Start from each owner's
  functions, including specializations and outlined kernels. Compute the
  transitive dependencies and emit each declaration or local helper once
  in deterministic dependency order. Layouts, ARC scanners, ownership,
  equality, collection and rewrap helpers, dispatch declarations and floating
  point requirements now leave the shared header. Entry and dispatch use their
  own dependency sets, except that native C retains graph-wide visibility.
  Preserve strict numerics and identical layouts across units while extending
  the model to the remaining shared facilities.
- [x] **Plan shared definitions.** Entry, dispatch and literal units use
  their own dependencies. Dispatcher definitions are shared per signature and
  transfer pattern, loan state is shared, and each literal is registered once.
  The entry unit keeps `inline C` blocks in graph order with foreign wrappers
  and their graph-wide declarations, preserving cross-module static references
  and prototype checks until a native visibility contract is agreed.
- [ ] **Cache native objects.** [The split builder](tools/build_modules.py)
  records each unit, opened input files, preprocessed bytes, runtime inputs,
  target, toolchain and flags in a versioned object manifest and links only
  that build's units. Cached split objects are checked against stored digests
  under their per-key locks before reuse. Body filenames and audit identities
  are stable across graph order. Extend cache validation and remove or track remaining
  graph-dependent emission before relying on independently prepared units.
- [ ] **Emit modules independently.** With item 6, track implementation and
  imported interface fingerprints separately. Record specialization requests,
  inferred conventions and optimization inputs, including callback budgets.
  Invalidate affected callers through recursive cycles. Before linking,
  reconcile exact type and function origins, handles and literal bytes across
  all units. `function_symbols.reconcile_link` checks in-memory function/type
  identities, signatures, borrow conventions, supplied effects and function
  requirements. `literal_symbols` extracts requirements from assigned MIR
  bodies and checks literal bytes, identities, requirements and definitions.
  `function_symbols.reconcile_static_link` combines these checks for paired
  units and a literal pool. `reconcile_static_dispatch_link` additionally
  checks MIR invocation requirements, signature/transfer variants, and loan
  audit agreement. `reconcile_static_dispatch_targets` also checks each
  dispatcher's declared cases against address-taken targets in assigned MIR,
  reconciling its function graph and requiring target definitions. The emitter
  derives its dispatcher definitions and cases from a shared in-memory plan
  that can supply this check. Split builds emit versioned literal definitions
  and per-unit requirements as sidecars; the split builder reconciles these
  before invoking the native linker. Split units also emit versioned function
  facts (descriptor and origin graphs, ABI facts and direct dependencies),
  which the builder reconciles before native compilation and linking. Split
  units also persist invocation requirements and address-taken targets; the
  dispatcher persists definitions and cases. The builder checks their
  signatures, transfer variants, loan-audit agreement and case coverage
  against function facts. Per-unit build facts also check static-literal and
  loan-audit modes, including the shared header and literal pool. Wire remaining
  checks to emitted metadata and the linker, including target, runtime and
  other ABI-affecting build inputs; reject missing or duplicate definitions.
- [ ] **Verify reuse at each stage.** Extend [incremental builds](tests/test_split_incremental.py)
  and [split dispatch](tests/test_split_dispatch.py) with import reordering,
  private type changes, first use of `f64`, changed signatures and callback
  targets. Assert which objects rebuild and compare output, traps, CoW
  snapshots and ARC/loan audits with clean builds. Check bootstrap fixed
  points and run `python tools/test_all.py` at milestones.

### Static Sirius libraries (item 15)

- [ ] **Define the artifact and compatibility contract.** Design a versioned
  bundle containing generated C for concrete implementations and the
  interfaces and metadata needed to consume them. Decide whether and how to
  additionally distribute precompiled objects or archives; validate target,
  toolchain, runtime and ABI compatibility before reusing them. Record exact
  dependency identities, origins, layouts, conventions, effects, flags and
  fingerprints. Version formats and contracts by compatibility, independently
  of compiler releases; reject mismatches without compatibility readers. Cache
  keys separately track output-affecting compiler changes and regenerate on a
  miss. Define dependency resolution, diagnostics and the interface format.
- [ ] **Carry specialization inputs.** Bundle exported generic definitions,
  reachable declaration context and overload bodies available for downstream
  specialization or inlining. Resolve concrete instance requests across library
  boundaries, including callback targets and inferred conventions. Define
  instance ownership and deduplication so precompiled instances and instances
  generated by consumers cannot introduce conflicting definitions. Preserve
  interpreter access to AST or MIR for new instances; compiled-call
  registration and interpreter adapters remain coordinated with item 11.
- [ ] **Reconcile link-owned resources.** Extend persisted unit metadata and
  Sirius reconciliation to cover concrete definitions and dependencies,
  type and function identities, handles, literals, dispatch signatures and
  transfer patterns, ABI, runtime and build options. Decide ownership and
  initialization of entry, dispatch, literals, loan state and runtime across
  application and library units; emit or register each required shared
  definition exactly once. Reject missing, duplicate or conflicting definitions
  and incompatible metadata before the native link. Resolve the `inline C`
  visibility contract for independently built libraries: the current
  graph-wide block ordering and cross-module static references cannot simply be
  assumed across independently compiled translation units.
- [ ] **Build and consume libraries.** Add a library build path that produces
  a bundle without a program entry point, then let an application import its
  interfaces, request specializations and combine its units with the library's
  concrete implementations. Compile generated C as needed, or reuse compatible
  objects, and pass the selected objects or archives and one runtime to the
  configured C compiler driver for the final link. Record and propagate native
  dependencies, ordering and required compile/link options under the D33
  contract; report unsupported toolchains or options clearly. Preserve the
  existing output staging and cache safety rules, and include all selected
  library and native inputs in invalidation. Build orchestration may start in
  Python tooling; compiler logic remains in Sirius.
- [ ] **Verify separately compiled libraries.** Build a library and an
  application independently, then compare its output, traps, CoW snapshots and
  ARC/loan audits with a clean source-graph build. Cover multiple libraries,
  transitive and native dependencies, generic instances requested by different
  consumers, shared literals and dispatchers, and supported `inline C` cases.
  Exercise private and interface edits, changed flags or runtime, stale and
  missing artifacts, incompatible target or ABI, unresolved and duplicate
  definitions, version mismatches, and failed links preserving the previous
  executable. Verify the generated-C path on supported C toolchains and precompiled-object reuse only
  on compatible targets; check bootstrap fixed points and run
  `python tools/test_all.py` at milestones.

## Standard library I/O migration (D33)

> **Item 12, after items 4, 5 and 11, `u8` from item 13 and the relevant M1 effect plumbing: whole-file I/O in `Std.Filesystem`.** Keep open,
> read or write, and close inside one native call. This lets the library
> own platform code before Sirius needs a public file handle.

- [ ] **Define the string ABI** (item 11). Build on M1's ordered `extern C impure def`
  calls. Specify borrowed bytes and length for inputs, owned results and error
  reporting, UTF-8 validation of native results, and cleanup on failure. Use
  runtime allocation and ARC helpers so library C stays independent of private
  string layouts.
- [ ] **Port whole-file operations.** Implement the accepted
  [filesystem API](docs/LANGUAGE_DESIGN.md#10-standard-library): text reads
  and writes return `Result[string, FilesystemError]` and
  `Result[{}, FilesystemError]`; binary operations use `Array[u8]` (after item
  13). Errors carry a portable category, operation and path and optional
  native domain and code, captured by the same operation. Use module-level
  `inline C` for POSIX and Windows adapters. Test present empty files, embedded
  NUL data, invalid paths, wide Windows paths, replacement, short transfers
  and close failures. A successful write includes successful close; failure
  may leave a partially changed file. Atomic replacement is separate.
  Text reads report invalid UTF-8; before enforcing this, move arbitrary-byte
  round trips to the binary API. Current builtins still return `Optional[string]`
  and `bool` and accept arbitrary bytes in strings.
- [ ] **Preserve interpretation and self-hosting.** Decide how interpreted
  library calls reach host I/O (item 11). Currently the interpreter ignores
  inline C and rejects foreign calls when reached. Keep dedicated MIR operations until
  native and interpreted tests agree on bytes, errors and effect order.
  Migrate the CLI, module loader and interpreter host calls. Verify library
  resolution from a clean bootstrap, ARC audits and compiler fixed points
  before retiring builtin names, lowering and redundant runtime code.
- [ ] **Extend the library.** Port [directory traversal](stdlib/Std/Filesystem.sirius)
  once directory entries can cross the ABI safely. The directory and error
  helpers exist only in C. Preserve sorted names and avoid following directory
  symlinks. Capture native errors per operation. Evaluate `Std.IO` for
  `print` and `eprint`, preserving formatting, streams and newlines.
- [ ] **Design streaming separately.** Use side track F for opaque handles.
  Define aliasing, explicit close, use after close, partial reads and writes,
  and buffer lifetimes before exposing open, read, write and close.

## Concurrency implementation plan (D5, D34, D35)

Item 21 follows item 4; M1 effect plumbing is also needed earlier for library I/O. M0 through M5 are the concurrency critical path. Use shared MIR primitives and generated task-entry adapters. M3 provides sequential semantics with one running task.

- [ ] M0, decisions (design only): specify the remaining D34 and D35 details
  for the first-release direction: `with ... as`, named functions with an
  explicit context record, required channel capacity, and `Task[{}]` for
  tasks with no useful result; defer `select`, timeouts, channel iteration and
  closure forms. Fix the
  task stack-size and overflow policy, the Windows thread backend (Win32
  threads or winpthreads behind one runtime interface) and the MIR
  instruction set: scope open and close, spawn, join, and channel new, send,
  recv, try_send, try_recv and close. Exit: D34 and D35 are Accepted and
  the design matches.
- [ ] M1, `impure` externals and effect plumbing: `extern C impure def`
  carries a `ForeignCall` effect bit, and the MIR purity graph rejects direct
  and transitive use in `Fn` and `map_intrinsic`. MIR function summaries now
  propagate direct effects through calls and recursive cycles. Implement the
  accepted surface rules in item 4 before completing this milestone. Complete
  compile-time restrictions (when compile-time evaluation is implemented),
  with diagnostics naming the first impure call. Use the direct
  `is_effectful(instr)` predicate for purity decisions and continue auditing
  MIR passes that drop, hoist, merge or reorder instructions. Effectful
  operations and calls must retain their execution and relative order;
  verified total scalar field reads of stable owned records may cross them.
  Callback specialization follows purity verification; numeric region
  outlining, fusion, unique-array loops and cell restoration exclude calls.
  Ownership and layout preserve calls; scalar projection scheduling moves
  only total reads. FFI regressions cover call order across kernels, callback
  specialization, loops, short-circuiting, traps and CoW under ownership
  policies and fusion variants, plus unused calls and purity rejection;
  add a `clock_ms` example. Exit: the shared predicate and function summaries
  decide purity consistently; channel operations reuse them in M2.
- [ ] M2, runtime and MIR primitives with one running task: add the M0
  instructions (all effectful for now), verifier and C emitter support, and
  a per-site entry adapter specialized on function, context type and result
  type. Each task is an OS thread and threads pass a single baton, so exactly
  one task runs at a time: non-atomic RC stays valid, tasks get real stacks
  with guard pages, and M5 widens the same structure. The run queue is
  deterministic FIFO with scheduling points exactly as in §8.7. Linux needs
  `-pthread` through the native build command; verify PE stack reservations
  for task stacks on Windows as in the slot promotion benchmark. Channels are
  refcounted runtime objects with a ring buffer reusing the `S_Array`
  copy/drop callbacks; capacity 0 is rendezvous, and unbounded is supported;
  close, send and receive follow §8.6; a send retains (CoW) or moves; freeze
  is a no-op while one thread runs. `Task[R]` is a generational handle in a
  per-scope table (stale handles trap) and scope close waits for children.
  An empty run queue with blocked tasks and no timers traps, naming the
  blocked operations. Add a concurrency suite (`test_concurrency.py`)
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
  composites. Tests: the first-release §8.6 examples, named pure tasks inside
  `map`, escape rejections, each exit path, a stale `Task` handle and discarded
  spawn handles still joined at scope exit. Test generic `both[A, B]` only when
  function-value spawn is designed and implemented.
- [ ] M4, interpreter parity and seeded scheduling: implement the M2
  primitives in the MIR interpreter (native calls use item 11's adapters). Use one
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
  blocking externals for the scheduler (D34). Coordinate handle lifetimes
  with the standard library I/O migration.

Risks: optimizer passes that assume pure calls (the M1 audit is the defence);
differential tests share MIR transformations, so a bad concurrency lowering
passes on both paths (ThreadSanitizer and stress tests cover it); a thread
per task is costly with many blocked tasks and the stack policy is
unresolved, both acceptable for the first release.

## Compile-time execution plan (D28)

Item 20 follows decisions about caching, library bundles and native externals (items 1, 6, 11, 14 and 15). Replace bootstrap integer initializers with the shared MIR interpreter. Keep constant tests passing throughout. C0 through C6 are the critical path. C7 waits for package design (D32).

- [ ] C0, decisions (design only): move the 11.1 rules from Proposed to
  Accepted, in particular declaration placement and scoping (rules 6 to 9),
  resolution freezing (12 to 14), lexical `compiler_arguments()` (21) and the
  reproducible compile-time `Dict` traversal policy (18). Choose the assertion form (rule 24) and the module-level
  statement grammar. Fix the minimum D32 surface: how a build supplies
  `compiler_arguments()` for the entry package (a CLI option beside the
  existing `--`). Manifest effect grants stay deferred to C7. Write a short
  design note choosing how the evaluator drives control flow (MIR with yield
  points, or compiler-driven control flow with only expressions interpreted);
  this is the main architectural risk. Measure first whether static data
  matching runtime buffer layout or startup materialization is cheaper (C3).
  Preserve the compile-time ban on native externals: interpreter support at
  runtime does not grant compile-time access.
  Exit: D28 items are Accepted and the design matches.
- [ ] C1, embeddable interpreter: make the interpreter callable from the
  checker as a library, not only as a CLI. It must run from synthetic roots
  (a module-body fragment or a function) in a partial program and return
  results in a form the compiler can read. For compile-time execution, apply
  the native-call restrictions decided in C0, separately from runtime
  interpreter adapters in item 11. Reuse item 11's resource-limit work to
  provide configurable fuel, depth and memory budgets. A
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
  constant across importers, enforce the size cap (rule 20) and keep
  `Dict` constants deferred until rule 18 is resolved (D23). Make the
  ARC, loan and occupancy verifiers treat constants as shared and immortal.
  Tests: native versus interpreter reads, mutation of a copy, MemorySanitizer
  runs.
- [ ] C4, statements and conditional declarations: parse module-level `if`,
  `for`, `while`, `var`, assignment and permitted call statements, and make a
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
  transitively (no file I/O or `extern C` call) with the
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
  (rule 30). Extend the generic AST bundles from item 15 to carry the selected
  declarations and constant values they reference. Test interpreter/native
  agreement for specified results and permitted outcomes for order-dependent
  results and traps (rule 32).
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
