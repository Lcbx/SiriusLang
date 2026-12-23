# Development priorities

See the [design](docs/LANGUAGE_DESIGN.md), [supported subset](docs/LANGUAGE_SUBSET.md) and [implementation](docs/LANGUAGE_IMPLEMENTATION.md) for semantics and current behavior.

## Correctness and promotion gates

- [ ] Extend independent borrowed-lifetime verification where concrete counterexamples identify uncovered owner overwrites, consumes, CFG joins or transitive loan chains.
- [ ] Keep combined scope/last-use cleanup experimental pending independent correctness and performance checks. Verify remaining scope-edge resets before considering scratch allocation. Preserve sparse initialization and independent ARC, loan, occupancy and MSan checks.

## Language conformance

- [ ] Extend `Dict` to structural hashable keys and eventually safe library buffers. Preserve content equality and snapshot iteration. Defer `OrderedDict` until concrete use cases and equality/API decisions (D23).
- [ ] Enforce valid UTF-8 at input and construction boundaries and extend `str` to supported values (D22).
- [ ] Implement direct array equality (D15), preserving recursive rejection of function-valued composites.
- [ ] Implement record spreading/deletion, computed fields, destructuring, multiple assignment (D8), self-tail recursion, remaining union coercions and source re-exports. Extend dot calls to imported extensions and function-valued fields with ambiguity checks. Verify tab continuation and binder ordering with concrete failures.
- [ ] Resolve remaining type-expression syntax (D26), refutable bindings, nested patterns, optional matching and newtypes (D4/D14). Keep the active v1 callback target noncapturing.
- [ ] Port useful [examples](examples/README.md) and [library modules](stdlib/README.md).

## Numerics, collections and execution

- [ ] Extend layout descriptors and boxed recursion (D9, D12–D13). Preserve explicit row/column semantics, independent column CoW and length checks.
- [ ] Extend measured array optimizations: cross-block extent facts and call summaries, scatter checks, index proofs, and balanced take/restore of inline field paths. Keep checked fallbacks and avoid eagerly detaching before effects, traps or empty loops.
- [ ] Add integer widths, `f32`, contextual numeric literals, floating module constants (C2), reduction-order semantics and float-key equivalence/hashing. Preserve wrapping, traps and strict FP.
- [ ] Extend rank-one kernels and bounded DAGs with evidence. Assess ranked shapes separately. Prefer ordinary library loops. Check N-ary broadcasting and fusion before retiring `map_intrinsic` or migrating `fma`. Keep callback transfer and guard extensions evidence-driven.
- [ ] Strengthen interpreter validation and differential tests for CoW and ARC-sensitive programs. Keep compiled-library artifacts and native/interpreter adapters deferred (D29–D32).
- [ ] Extend C interop with explicit lifetime, NUL, handle, aggregate, buffer and build/link contracts (D33). Complete effect plumbing under M1 and callbacks in side track F below.

## Standard library I/O migration (D33)

> **First target after M1: whole-file I/O in `Std.Filesystem`.** Keep open,
> read or write, and close inside one native call. This lets the library
> own platform code before Sirius needs a public file handle.

- [ ] **Define the string ABI.** Build on M1's ordered `extern C impure def`
  calls. Specify borrowed bytes and length for inputs, an owned optional
  string result, and cleanup on failure. Use runtime allocation and ARC
  helpers so library C stays independent of private string layouts.
- [ ] **Port whole-file operations.** Use module-level `inline C` for POSIX
  and Windows adapters. Preserve `read_text` returning `Optional[string]`
  and `write_text` returning `bool`. Test present empty files, arbitrary
  bytes including NUL, invalid paths, wide Windows paths, replacement,
  short transfers and close failures.
- [ ] **Preserve interpretation and self-hosting.** Decide how interpreted
  library calls reach host I/O. The interpreter ignores inline C and rejects
  foreign calls when reached. Keep dedicated MIR operations until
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

M0 through M5 are the critical path. Use shared MIR primitives and generated task-entry adapters. M3 provides sequential semantics with one running task.

- [ ] M0, decisions (design only): close the D35 items the first release
  needs: the `with ... as` syntax; `spawn` takes a named function and a
  context record only (lambda syntax and closure forms stay open); channel
  capacity is a required argument (no default arguments); tasks return a
  value (no unit type); no `select`, timeouts or `for` over channels. Fix the
  task stack-size and overflow policy, the Windows thread backend (Win32
  threads or winpthreads behind one runtime interface) and the MIR
  instruction set: scope open and close, spawn, join, and channel new, send,
  recv, try_send, try_recv and close. Exit: D34 and D35 are Accepted and
  the design matches.
- [ ] M1, `impure` externals and effect plumbing: `extern C impure def`
  carries a `ForeignCall` effect bit, and the MIR purity graph rejects direct
  and transitive use in `Fn` and `map_intrinsic`. MIR function summaries now
  propagate direct effects through calls and recursive cycles. Complete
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
  blocking externals for the scheduler (D34). Coordinate handle lifetimes
  with the standard library I/O migration.

Risks: optimizer passes that assume pure calls (the M1 audit is the defence);
differential tests share MIR transformations, so a bad concurrency lowering
passes on both paths (ThreadSanitizer and stress tests cover it); a thread
per task is costly with many blocked tasks and the stack policy is
unresolved, both acceptable for the first release.

## Compile-time execution plan (D28)

Replace bootstrap integer initializers with the shared MIR interpreter. Keep constant tests passing throughout. C0 through C6 are the critical path. C7 waits for package design (D32).

- [ ] C0, decisions (design only): move the 11.1 rules from Proposed to
  Accepted, in particular declaration placement and scoping (rules 6 to 9),
  resolution freezing (12 to 14), lexical `compiler_arguments()` (21) and reconciling
  the proposed `Dict` gate (18) with unordered traversal. Choose the assertion form (rule 24) and the module-level
  statement grammar. Fix the minimum D32 surface: how a build supplies
  `compiler_arguments()` for the entry package (a CLI option beside the
  existing `--`). Manifest effect grants stay deferred to C7. Write a short
  design note choosing how the evaluator drives control flow (MIR with yield
  points, or compiler-driven control flow with only expressions interpreted);
  this is the main architectural risk. Measure first whether static data
  matching runtime buffer layout or startup materialization is cheaper (C3).
  Exit: D28 items are Accepted and the design matches.
- [ ] C1, embeddable interpreter: make the interpreter callable from the
  checker as a library, not only as a CLI. It must run from synthetic roots
  (a module-body fragment or a function) in a partial program and return
  results in a form the compiler can read. Inline C blocks are skipped and
  foreign calls are rejected when reached. Replace the fixed 128-call and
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
  constant across importers, enforce the size cap (rule 20) and keep
  `Dict` constants deferred until rule 18 is resolved (D23). Make the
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
