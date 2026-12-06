# Rewrite development plan

The rewrite compiles its own Sirius sources to C11 and rebuilds itself
reproducibly. A system C compiler and the rewrite-owned C runtime remain build
dependencies; Python handles test/build orchestration only.

- [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) defines the intended language. This
  plan orders work for the active rewrite, not for compatibility with the
  original compiler; the design's general M0–M6 milestones do not require an
  interpreter before the rewrite can self-compile.
- [Implemented language subset](docs/LANGUAGE_SUBSET.md) records current behavior;
  [README.md](README.md) is the repository overview. Completed checklist items
  describe implemented subsets, not necessarily full design conformance.
- The removed original compiler is documented in [historical feature notes](docs/history/FEATURES.md); it is not a list of prerequisites for self-compilation.

## Current subset

The independent rewrite C seed now compiles the complete current source
graph without the original compiler. The rewrite is the default build and
test target. The executable subset accepts:

- typed functions with one `main() -> i64`, forward and mutually recursive
  calls, scalar/string expressions, `Optional[T]` over executable payloads,
  interpolation and local control flow;
- records with scalar/string, previously declared record and array-valued
  fields: constructors, field reads, direct updates on mutable bindings, copies
  and calls;
- `Array[i64]`, `Array[string]` and arrays of records with managed fields:
  literals, iteration, checked reads and CoW updates, including recursive
  field/index updates and recursive `Array[T]` layouts for supported scalars
  and records;
- acyclic source-module linking of exported functions, records, enums and tagged
  unions (including qualified constructors and match arms), with generic
  specialization for explicit results and a bounded inferred subset. General
  result inference and re-exports are unimplemented.

Everything above executes as native C. Per-function flat IR carries checked
types and call targets, and the verifier checks all bodies, including unused
functions.

## Independent self-compilation (implemented on Linux)

- The rewrite compiles the complete source graph rooted at
  [main.sirius](src/main.sirius), without using the original compiler for any
  module.
- Successive rewrite-built compilers emit identical C for that graph under the
  same options, and the generated C compiles with the project's strict C11
  checks.
- Rewrite-built compilers pass the rewrite tests, including native execution,
  invalid programs, ARC auditing and CoW snapshots.
- A separate rewrite C seed reproduces that fixed point without the original
  compiler or its MIR runner.

## Current priority order (2026-12-05)

Independent native bootstrap and the default compiler cutover are complete on
Linux. P0 and the Linux portion of P3 are done; P1 (ownership correctness) is
next, followed by P2 and remaining cross-platform checks. The original compiler
has been removed; previous revisions provide historical source references. The milestones
below retain detailed requirements and historical evidence.

### P0 — Finish nested updates and the measured parser bottleneck (6A)

1. Done: generalized MIR `FieldUpdateTake` to `FieldUpdate` and renamed the
   lowering-only helper to `FieldUpdatePattern`. `FieldUpdateKind` explicitly
   distinguishes append and dictionary insertion; the unused append key must
   be `-1` but no longer selects the operation. Existing `OperandOwnership`,
   field-path verification, last-use eligibility, loan stability, remapping
   and typed emission are shared. The record remains owned; its collection
   field is moved, updated and restored within one instruction. Indexed
   replacement addresses the array field directly.
2. Done: `FieldReplace` supports checked replacement in field-only record
   paths rooted at mutable bindings, including outer writeback of updated
   inline array elements and compound assignment. Lowering removes only
   proven redundant path reads/writebacks and preserves earlier checked reads
   and RHS evaluation order. The emitter reuses ordinary checked array-set
   helpers at the field address; the record remains owned. The index is not
   consumed; the managed value may transfer at position two. Unrecognized
   paths retain the original lowering. The focused fixture drops from eight
   clones to two (both real snapshots), with 16 -> 4 copied elements.
   [Measurements](benchmarks/ownership/README.md#checked-field-replacement-december-4).
3. Done: remove all three manual parser arena detachments using `FieldReplace`.
   Keep the semantic checker's distinct resolved arena and original syntax
   snapshot. In interpolation, read `state.source` at each use instead of
   maintaining a loan from the original parser state. In expression parsing,
   capture the Array/Dict distinction before advancing the token index.
   Matched compiler copy counts are unchanged; 19,084 allocations and
   372,197 retain/release pairs disappear. Parser arena/scope fingerprints
   and invalid-input diagnostics are preserved.
   [Measurements](benchmarks/ownership/README.md#direct-parser-fixups-and-short-source-loans).
4. Done (bounded P0): the follow-up retain/release trace corrected the earlier
   attribution to `match choice`: the remaining fixture clone comes from the
   preceding `Choice.Left(Left(total))` constructor. `named_primary` commits
   recognized two-part calls instead of retaining a speculative arena snapshot;
   ambiguous three-part prefixes keep their fallback. The 1–256 block parser
   regression has zero CoW clones and copied elements, with unchanged arena
   and scope fingerprints. Malformed committed calls now retain their actual
   syntax diagnostics. Matched compiler generic-array copy volume falls from
   205,704,432 to 34,252,512 bytes; the node append site falls from 1,134 to
   81 clones. This does not prove linear scaling for every grammar path.
   [Measurements](benchmarks/ownership/README.md#committed-qualified-primary-parsing).
   Defer remaining parser and flow copies until evidence warrants revisiting;
   independent bootstrap/cutover was completed next; proceed to P1 ownership correctness.

Exit: focused ARC/CoW and invalid-MIR tests, parser/semantic regressions,
matched clone/copy/time/RSS measurements, and a reproducible native fixed point.
Do not expand this phase into speculative ownership opcode or storage changes.

### Test infrastructure hardening (before P1)

- Done: reject disabled Python assertions, resolve executable names through
  PATH, require fresh nonempty emitted C, and require matching lexer goldens.
- Done: common C compiler selection (`--cc`/`CC`), common Sirius compiler
  override (`--compiler`/`SIRIUS_COMPILER`) for source and driver compilation,
  with independent clean-tree bootstrap and process-local override drivers.
- Done: shared regression command helpers and cached runtime object variants,
  keyed by toolchain, recipe, sources, headers and flags. Regression checks
  for the Python tooling itself cover negative cases and driver selection.
- Done: opt-in compiler-process credit/leak auditing through `--audit-compiler`
  and the common override path. Audited seed/current compiler generations
  have separate cache entries; every compiler subprocess must attest a clean
  audit exit even when rejecting input. Fault-injection tests cover leaks,
  credit/root mismatches, panic and unaudited overrides. Clang audited
  self-compilation reaches the committed byte-identical fixed point at
  generation 2 after indexing the audit ledger by address. The original
  linear-ledger full-graph probe was interrupted at 94 seconds; a subsequent
  isolated hash-ledger seed run completed in 4.81 seconds (one observation,
  not a repeated benchmark). All 61 regression scripts pass with the
  audited compiler on Linux/Clang, including focused reruns after correcting
  two uncaptured compiler call sites. The dedicated compiler-audit test also
  passes on Linux/GCC.
- Remaining: systematic optimization/sanitizer configurations, further harness
  and historical-name cleanup, and unified benchmark metadata and output
  validation. Keep these changes focused
  on reproducible correctness; do not make a new framework a prerequisite.

### P1 — Close ownership correctness gaps (6A, 8A)

- Done (credit/leak layer): the current committed seed and its rebuilt compiler
  pass audited full self-compilation on Linux/Clang, with the same C fixed
  point. The historical credit mismatch no longer reproduces on this graph;
  no language ownership change was required for this check.
- Done (heap-edge layer): type-specialized scans enumerate array elements and
  dictionary keys/values recursively through inline records, optionals and
  unions. CoW clones and runtime-built string arrays preserve coverage. The
  optional function-boundary checkpoint interval allows sampled compiler
  self-compilation; exhaustive small tests detect duplicate child edges with
  missing credits, missing registrations and verify exact counts with explicit
  roots across array/dictionary clones. These checks only establish the heap
  edge lower bound when roots are not supplied.
- Done (physical-root layer, sampled): typed physical storage ranges enumerate
  owned frame roots and reuse the recursive heap cell scanners. Borrowed cells
  are excluded, shared physical slots counted once, and sparse audit cells
  initialized empty. Exact reconciliation at function entry/return covers
  transferred arguments and returns. Seven fixtures pass at every boundary
  in conservative, default, scope-drop and reused-slot modes; omission and
  duplication of root ranges fail only the exact check. Sampled Linux/Clang
  compiler self-compilation reaches the native fixed point. Remaining: broader
  exact-audit coverage and Windows. Ordinary sparse initialization now has
  an independent opt-in MSan regression and full compiler checks (below).
  The audit does not prove correctness between checkpoints.
- Done (MIR checkpoint layer): independently sampled exact scans run before
  prepared MIR instructions, including split CFG edges and after call results
  have been stored. Twelve fixtures (including lexical exits,
  transitive borrowing, consuming updates and snapshots) pass interval 1
  and interval 7 in all four emission modes. A deliberately balanced extra
  retain/release pair passes function-boundary auditing but fails the exact
  intermediate scan with function/label diagnostics. Sampled Linux/Clang
  compiler self-compilation reproduces the seed. Ordinary executable code has
  no checkpoint calls; generated C grows to describe every boundary. Compact
  label macros now share a function ID declaration, reducing the bootstrap from
  6,870,667 to 4,836,834 bytes. Edge/root/MIR sampling uses shared logic and
  each enabled interval rejects zero executed checkpoints on normal exit.
- Done (emitter maintenance): one typed retain/release helper mapping and
  shared record-field traversal replace separate ownership dispatch trees.
  Union payloads and non-consuming record construction reuse the same helpers.
  The unchanged previous compiler graph emits byte-identical C; mixed-field
  record copies and CoW snapshots are covered by exhaustive MIR auditing.
- Done (runtime maintenance): common private credit-transition macros pair
  updates with audit hooks for all managed buffer families. Ordinary release
  and unique consuming extraction share typed release paths for arrays and
  dictionaries. Tests cover null slots, shared misses, repeated children,
  single-value extraction and whole-container transfer with exact profiling
  totals unchanged.
- Done (physical refcount verification): all managed allocation sites register
  their refcount field offset. Heap, root and MIR scans read the physical count
  at the current object address and compare it with shadow credits, without
  assuming a shared header or retaining stale pointers across realloc. Fault
  probes cover unhooked increments/decrements and relocated nonzero offsets.
  MIR fault injection restores the corrupted field before the next release,
  demonstrating detection beyond transition and function-boundary checks.
- Continue validating lexical scope drops, last-use transfers, transitive
  loans and CFG exits on broader workloads. Exact counts do not validate
  borrowed-pointer provenance or lifetime independently, or detect all
  missing initialization in ordinary sparse builds. Experimental `--combined-drops` and `--combined-reuse` run lexical cleanup
  before borrow inference, canonicalization and last-use drops/transfers;
  the latter enables slot reuse. Existing exhaustive MIR and frame-root
  fixtures pass in both. The five focused ownership workloads show no gain
  over default on retain counts, clones or peak buffers; combined C is larger.
  Keep the default unchanged. Combined modes now compact verified-empty
  clears before interval allocation, remap source points and all control
  targets, and re-verify the rewritten bodies. Direct MIR tests retain
  possibly owned clears at joins and loop headers. Sparse reused layout
  skips typed non-parameter slots with no verified physical uses, instead
  of allocating overlapping entry cells for them. See
  [compaction measurements](benchmarks/ownership/README.md#compacting-redundant-clears-december-5).
  Cleanup-specific compaction now also removes inert Nops and threads empty
  backward trampolines without fallthrough in bodies already being compacted.
  On the matched compiler graph this cuts combined-mode labels by 39.2%;
  combined-reuse translation is faster, while dense translation is marginally
  slower. See [CFG measurements](benchmarks/ownership/README.md#cleanup-specific-cfg-compaction-december-5).
  Profiling the current default/combined pipelines identified repeated
  mutation-slot dispatch as a hot path; a cheap negative tag guard avoids
  exhaustive grouped matching for non-mutating instructions. See
  [mutation query measurements](benchmarks/ownership/README.md#fast-mutation-slot-query-december-5).
  Grouped tag emission now chooses bounded ranges, guarded bit masks or dense
  complements instead of long equality chains. On the matched compiler graph
  24 affected expressions shrink by 87%; a focused native workload improves,
  but full compiler translation does not. See
  [grouped tag measurements](benchmarks/ownership/README.md#grouped-tag-tests-december-5).
  Keep the specialized mutation guard: removing it after this change still
  slows the matched compiler workload.
  A private cache of unchanged verified bodies between borrow inference and
  last-use analysis was reverted: all three measured translation medians
  regressed. Share only the basic-block partition between loan verification,
  canonicalization/liveness and physical interval construction; rebuild it
  after CFG compaction. All verified output is unchanged on the matched
  graph, with modest observed translation improvements. See
  [analysis reuse measurements](benchmarks/ownership/README.md#sharing-ownership-analysis-december-5).
  Keep independent verification of transformed bodies. Initialization
  verification now retains incoming must/may facts only at block entries and
  replays each block for exact instruction diagnostics and cleanup planning.
  Matched translation improves in all three measured modes and copies far
  fewer i64 elements; see [initialization measurements](benchmarks/ownership/README.md#block-based-initialization-verification-december-5).
  Share initialization partitions with loan verification, last-use analysis
  and physical intervals at the same unchanged CFG boundary. Reuse block-ID
  storage for temporary leader marks. Matched C is unchanged; reallocations
  fall by 5.8--6.4%, with mixed timing results. See [partition measurements](benchmarks/ownership/README.md#shared-initialization-partitions-december-5).
  Keep policy promotion evidence-gated; do not retain full-flow caches.
  Independent native loan observation now has an experimental generated-C
  probe: allocation identities, snapshots of managed field references,
  physical source-cell write epochs and transitive borrowed-cell epochs.
  It detects balanced ARC faults (wrong live borrowed value, changed root,
  parent/owner reuse, freed object and address reuse); six fixtures in six
  modes and matched compiler fixed points pass. This is tooling, not a
  complete proof: the expected origin is derived from the emitted assignment,
  C write-pattern coverage is format-dependent, borrowed parameters lack a
  caller-origin token, and lexical exits without a physical write are not
  observed. The opt-in `--loan-audit` emission path now derives expected loan
  origins and direct borrowed reads from verified MIR; it carries separate
  logical scope and physical-cell epochs, checks executed CFG successors and
  uses caller-origin tokens for direct borrowed parameters (including
  recursion). Seven fixtures in six modes pass exact ARC plus loan audit on
  Clang and GCC; the combined-reuse compiler reproduces its expected C with
  the loan audit and 810 sampled exact MIR-root checkpoints. Wrong emitted
  projections and swapped live call arguments
  pass the older C-derived probe and exact ARC but fail the new audit; injected
  stale logical reads after reuse and lexical exit also fail. It still trusts
  the MIR effect/operand plan, physical layout mapping and ARC registry.
  A separate static checker now compares ordinary emitted C with independently
  emitted loan annotations at each prepared MIR label: borrowed parameters,
  projection definitions, borrowed operand sets and recognized direct owner
  writes against expected epochs (one-way, excluding return cleanup). Both
  compiler graphs pass (default: 78,974 instructions; combined reuse: 49,852;
  each: 4,914 borrowed-read expectations and 1,499 borrow definitions).
  A substituted live borrowed operand escapes exact ARC and MIR runtime
  loan checks but fails this checker. It does not prove operand order,
  repeated occurrences, general effects or the correctness of slot mapping.
  A separate opt-in Linux/Clang MemorySanitizer test builds ordinary generated
  C and runtime without ARC frame zeroing: twelve fixtures in six modes pass,
  and default and combined-reuse compiler C fixed points pass. An incorrect
  release-before-initialization store passes exact ARC but fails MSan.
  Keep both native loan observers and the static checker. A separate
  `--slot-audit` dense reference now exports decoded logical effects and
  cleanup choices; `check_rewrite_slot_occupancy.py` derives the reused
  mapping from actual ordinary C operand occurrences, compares order and
  multiplicity, and independently propagates possible logical occupants at
  CFG joins/backedges. It checks ordinary zero initialization, all scalar,
  borrowed and owning reads, simultaneous effects, owner overwrite, consumes,
  elided clears and return cleanup. Twenty-two fixtures pass both reuse
  policies. Both full compiler graphs pass (279 functions, 32,735 recovered
  assignments, 100,456 operand occurrences, 56,165 logical reads per graph).
  A consistently aliased scalar produces 99/99 instead of 41/99 while exact
  ARC and MSan pass; occupancy rejects it. Owning overwrite and ordered/repeated
  operand faults also fail. This check is independent of the reused interval
  calculation and mapping, not of decoded MIR, the dense emitter or runtime
  helper contracts. It does not independently prove lexical scope or heap
  provenance, and common-mode bugs in dense and reused C can escape.
  See [MIR-driven loan audit](runtime/README.md#experimental-mir-driven-loan-audit).
  Retain conservative and scope-only emission for differential tests.
- Validate physical slot reuse against the same ownership roots, CFG/lifetime
  facts and actual stack high-water measurements. Keep dense layout as the
  default unless stack pressure or measured benefit warrants a change.
  Actual stack-write measurements now show a substantial benefit: on the
  full Linux/Clang 17 compiler fixed point, reuse reduces touched extent from
  2,754,584 to 1,341,480 bytes at -O0 and from 1,297,544 to 37,864 at -O2.
  Combined cleanup alone does not change either extent. Main-thread limit
  experiments corroborate the difference (see
  [physical stack measurements](benchmarks/frames/README.md#physical-native-stack-measurements-december-5)).
  The current cross-toolchain [promotion assessment](benchmarks/frames/README.md#slot-reuse-promotion-assessment)
  passes eight native host builds (Clang 17/GCC 14, -O0/-O2, dense/reused)
  and both output policies on every build. Reuse reduces observed stack-write
  extent by 51–97% across these builds, but same-policy translation is
  23–34% slower; changing host layout at identical output policy changes the
  measured medians by at most 3.3%. The subsequent [layout analysis work](benchmarks/frames/README.md#slot-analysis-cost)
  removes the redundant forward may-ownership solver, sweeps complete boundary
  rows and avoids unchanged liveness transfers. Matched ordinary reuse output
  is 13–18% faster across Clang -O0/-O2 and GCC -O2; the incremental reuse
  cost falls from 111 to 70 ms on Clang -O2. Median peak RSS changes are
  within 1.2%. All six preceding-graph outputs remain identical. The [final
  Linux assessment](benchmarks/frames/README.md#final-slot-reuse-promotion-assessment-optimized-analysis)
  on the optimized graph reproduces all 48 timed translations, preserves the
  51–97% stack-write reduction and shows an 11–14% unoptimized output-policy
  cost (optimized medians are noisy). Linux evidence favors promotion. The
  runner now supports verified Windows PE stack reservations and distinguishes
  stack-overflow status from unrelated crashes; its parser and error paths
  pass local tests, not native Windows execution. Keep dense default until
  that native correctness and stack-reserve gate is met; combined cleanup
  remains separate. Reused-cell occupancy, static operand checks,
  ordinary MSan and logical loan/call auditing are complementary bounded
  evidence, not a proof against common-mode emitter faults. Slot reuse has a
  distinct measured benefit and must not be tied to combined cleanup.
- Address remaining initialization/overwrite, consumption and borrow correctness
  gaps found by these audits. Runtime helper cleanup follows verified contracts.
  Records, optionals and unions remain inline; only shared backing buffers use
  runtime RC/CoW.

### P2 — Correct observable semantics and required specialization (3, 5, 6B)

- Implement insertion-ordered dictionaries, including replacement, growth,
  managed entries and iteration snapshots. Re-run dictionary ownership
  benchmarks after the representation change; older results are provisional.
- Fix UTF-8 validity and slicing/input boundaries and reject composite equality
  that requires unsupported equality. Keep proposed whole-value array equality
  (D15) gated on design acceptance and schedule it after the fixed point as in
  6B. If a nonblocking correction is deferred, record an explicit conformance
  failure rather than silently accepting the discrepancy.
- Finish specialization/result inference, comparison and output operations
  actually needed by the rewrite graph. Verify any remaining symbol-table
  migration work; do not make unrestricted generics or unrelated language
  features prerequisites for the seed.

### P3 — Independent bootstrap and default compiler cutover (7)

- Done on Linux: committed `bootstrap/compiler.c` (3,632,375 bytes,
  SHA-256 `13c6c0f3334b21d346d390d96f346486d1fc928a197dd55e921cdf54bb7a4e61`).
  The default build compiles the seed and then the current `src/main.sirius`
  module graph; its runtime, cache keys and IR drivers are independent of the
  legacy ABI. `python tools/generate_bootstrap.py --check` checks the fixed
  point; the same command without `--check` regenerates the seed.
- Done: default tests select the rewrite suites. The 58 existing suites and
  the new clean-tree bootstrap suite pass with rewrite-built drivers. Strict
  Clang and GCC reproduce the seed byte-for-byte; the clean-tree test has no
  legacy source, seed, runtime or cached executable. The known legacy
  FieldReplace bootstrap failure is no longer a blocker.
- Done: relocate the active compiler to the root `src/`, `runtime/`,
  `bootstrap/`, `tests/` and `benchmarks/` directories. Remove the original
  compiler, seed, runtime, interpreter and associated test/build tooling. The
  historical examples and stdlib remain as porting reference only. All active
  native tests use the current compiler; no legacy comparison mode remains.
- Remaining: Windows/other-platform fixed points and stack limits; recursive
  physical-root and child-edge auditing (P1). Compiler-process credit/leak
  auditing now passes the Linux/Clang fixed point, but is not a root audit.

### P4 — Resume design-conformance development (8, then 8A)

- Generalized descriptors, general member calls, statically checked ordinary
  indexing and layout-independent array operations. Settle boxed recursion
  and array-of-record RC granularity (D9, D12) before implementing storage
  changes; migrate the transitional dictionary to safe Sirius-native buffer
  primitives when prerequisites exist.
- Ranked arrays, borrowed slices/projections and SoA; pure callbacks,
  functional array operations, broadcasting and numerical library support.
  Establish unfused semantics first, then fusion, dead-buffer reuse and SIMD.
  Parallel execution and `Shared[T]` follow accepted design rules.
- Escape analysis and bounded frame/scratch allocation only after the above
  allocation-eliminating work exists or is ruled out, and residual allocator
  or peak-memory measurements justify it. These are not bootstrap prerequisites.

### Evidence-gated follow-up optimizations (not bootstrap blockers)

- Profile remaining i64-array and dictionary clone sites after the dictionary
  change; investigate field-sensitive mutation, read-only loan coverage,
  managed field extraction and redundant aggregate snapshots where measured.
- Extend scalar projection scheduling only for demonstrated missed cases;
  cross-block motion requires a separate CFG/lifetime proof. The current
  bounded block-local pass is not a general alias analysis.
- Consider broader collection-update consolidation (empty field path for a
  local receiver, separate source/destination where needed) and optional-default
  consolidation only if they simplify verified semantics. Preserve branch
  restoration, ownership credits and the unique/shared runtime paths.
- Whole-flow copying, decoded-flow sharing, descriptor copies, unused logical
  slots and loop string accumulation are lower priorities. Existing analysis
  already shares verified flows, packed operand dependencies and type-table
  validation. Earlier full logical-slot compaction and Nop coalescing were
  rejected on measured translation cost; revisit only with a cheaper approach
  and new evidence. Whole-flow copies were about 7 MB of the previous 5.77 GB
  copied generic-array data; reprofile before redesigning `Flow`.

Items citing proposed rules depend on LANGUAGE_DESIGN.md decisions not yet
accepted. The design records proposals for most open decisions (Appendix A.4);
D5's concurrency API, D29 and D32 remain open. Accept or revise proposals in the
language design before implementing them as final semantics.

## Completed ownership and performance work (December 3–4)

Historical record, not another active priority list. See 6A and the
[ownership benchmarks](benchmarks/ownership/README.md) for precise contracts
and measurements. Dense slot layout works at the default Linux stack limit;
physical slot reuse remains opt-in. Consuming calls, inferred borrowed
parameters, canonical identity and field loans, and backward block liveness
with branch-specific drops are implemented; conservative emission remains
available. The following optimizations build on that foundation:

- reuse decoded verifier facts and replace dead-source `DupInit` + `Drop`
  pairs with `MoveInit`; split branch edges and release unused parameters on
  entry. Lexical ranges and source points now survive lowering and MIR rewriting;
  a separate opt-in scope-drop pass uses conditional clears on exiting edges.
- reuse final verifier may-initialization facts to omit proven-empty
  clears and exit cleanup in both last-use layouts; use empty-destination
  facts to separate initialization from overwrite release; omit entry zeroing
  for groups without possible-only release operands.
- take last-use managed children into/from inline aggregates; transfer append elements and
  independent dictionary keys/values into consumed receivers (including equal-key
  overwrites). [Matched measurements](benchmarks/ownership/README.md#collection-element-transfers-december-4).
- array literals, indexed array replacements and field-path append/insert
  transfers with distinct ownership credits. [Matched measurements](benchmarks/ownership/README.md#collection-construction-and-update-transfers-december-4).
- checked/optional indexed extraction of managed elements with runtime
  uniqueness fallback; [measurements](benchmarks/ownership/README.md#consuming-indexed-extraction-december-4).
- ordinary record-field replacement via `SetField` with `take_input = true`; [measurements](benchmarks/ownership/README.md#consuming-record-field-replacement-december-4).
- consuming lazy optional defaults, including absent-edge restoration
  without extending the verifier's ownership-state model; [measurements](benchmarks/ownership/README.md#consuming-optional-defaults-december-4).
- consuming structural rewraps of inline aggregates and unique collection
  storage; shared conversions transfer their newly built elements into the
  destination without another retain. [Measurements](benchmarks/ownership/README.md#consuming-structural-rewraps-december-4).
- share last-use transfer eligibility, operand occurrence checks,
  slot-list remapping and typed construction/update emission. Last-use drops
  now reuse the edge-drop owned-slot mask without copying the input list.
  [Matched measurements](benchmarks/ownership/README.md#ownership-transfer-consolidation-december-4).
- unify variable-arity construction/call transfers around direct
  **operand positions** and enable one-credit transfers from repeated owned
  operands. [Measurements](benchmarks/ownership/README.md#operand-position-transfers-december-4).
- consolidate receiver/element updates and repeated dictionary operands;
  consolidate indexed and inline aggregate extraction with `take_input`.
- unify optional/union constructors, rewraps, field and indexed replacement.
  [Measurements](benchmarks/ownership/README.md#fixed-arity-ownership-consolidation-december-4).
- bare unconverted managed call arguments use the binding slot directly,
  including repeated names. Last-use transfer and borrow conventions remain
  MIR decisions. [Measurements](benchmarks/ownership/README.md#direct-call-argument-lowering-december-4).
- avoid fixed-operand and successor array literals in MIR analysis;
  matched self-compilation removes 1,313,332 allocations without changing
  retains, clones or copied elements. [Measurements](benchmarks/ownership/README.md#scalar-mir-analysis-iteration-december-4).
- reuse formatted fallthrough labels, format each octal byte escape
  once, and bypass join construction when a literal has no escapes.
  Matched self-compilation eliminates 152,124 allocations with unchanged
  retains and CoW. [Measurements](benchmarks/ownership/README.md#string-emission-and-literal-decoding-december-4).
- compare parser token spans against expected text without allocating slices;
  retain materialized text when it is needed as a value. Matched compiler
  translation removes 565,763 allocations; existing AST fingerprints and
  ARC/CoW budgets are unchanged. [Measurements](benchmarks/computed_strings/README.md).
- fuse typed string addition trees (including interpolation) into
  one variadic MIR operation, retaining left-to-right leaf evaluation.
  Matched self-compilation removes 531,381 allocations net.
  [Measurements](benchmarks/ownership/README.md#string-concatenation-fusion-december-4).
- keep expected operand types only in the legacy untyped verifier;
  exact typed MIR validation uses scalar expectations or existing descriptors
  and signatures. Compact static definition bits replace redundant storage
  classification. The validated acyclic type table proves runtime
  admissibility for current kinds, eliminating repeated recursive checks.
  Matched self-compilation removes 332,847 allocations and 22,806,934
  retain/release pairs. [Measurements](benchmarks/ownership/README.md#typed-mir-decoding-and-type-verification-december-4).
- cache managed-child facts in canonical descriptors at interning,
  validate them in descriptor order, and classify MIR ownership by kind
  once. Matched self-compilation eliminates 1,005,157 retain/release pairs
  with unchanged allocation and CoW counts; the shared-type diamond query
  is no longer exponential. [Measurements](benchmarks/ownership/README.md#per-type-ownership-facts-december-4).
- validate the canonical type table once inside `prepare_emission`;
  unchanged tables need no revalidation across ownership passes, but signatures,
  bodies and loans retain their existing checks. Public standalone analysis
  entry points still validate their input tables. Matched self-compilation
  eliminates 121,749 retain/release pairs and 7,241 allocations.
  [Measurements](benchmarks/ownership/README.md#shared-type-table-validation-december-4).
- use packed inline `FlowSlots` for zero to three small slot IDs
  (including short variadic lists); reuse or spill to ordinary arrays for
  longer dependencies or full-width IDs. No program slot limit is added.
  Matched self-compilation eliminates 7,233,834 retain/release pairs and
  375,526 allocations; the wider unpacked alternative was rejected after
  timing and RSS measurements. [Measurements](benchmarks/ownership/README.md#inline-decoded-operands-december-4).
- profile generic-array clone sites in emitted C, including logical
  bytes copied. Whole-flow copies account for only about 7 MB of the
  preceding compiler's 5.77 GB of copied generic-array element data; the
  node arena dominates. Extract parser node IDs before threading the
  owned state through expressions, match arms, loops and interpolation,
  exploiting existing last-use aggregate extraction. Matched compiler
  copying falls to 1.94 GB (66.4% less), median profiled wall time 1.56 s
  to 0.67 s. [Measurements](benchmarks/ownership/README.md#parser-state-threading-december-4).
- bounded block-local scalar record projection scheduling after loan
  canonicalization, before last-use transfer. Reuse decoded flows and liveness
  block boundaries; preserve mutations, CFG entries, old destination reads,
  loans and lexical validity. The native fixture eliminates two of six array
  clones; the earlier parser's copy count drops from 3.10M to 2.81M, recovering
  part of the manual state-threading improvement without source changes.
  [Measurements](benchmarks/ownership/README.md#scalar-projection-scheduling-december-4).
- detach the parser node and scope arenas before indexed fixups;
  hoist remaining guard/optional node IDs, and keep semantic rewrites in a
  local resolved-node array until checking succeeds. Preserve the original
  parse snapshot and all diagnostics. Matched compiler generic-array copied
  bytes fall from 1.99 GB to 194 MB; median profiled wall time 0.70 to 0.58 s.
  [Measurements](benchmarks/ownership/README.md#parser-and-semantic-arena-fixups-december-4).
- Direct-call conventions and explicit stable local loans (`BorrowCopy`,
  `BorrowField`, `BorrowPath`) account for transitive owner liveness, including
  CFG edges and loop backedges. Borrowed cells need no zeroing or cleanup.
  Multiple last-use call transfers eliminate avoidable two-buffer accumulation
  clones; see [ownership benchmarks](benchmarks/ownership/README.md).
- Untyped parser-arena slots are omitted during lowering. Late full logical-slot
  compaction and lifetime-preserving Nop coalescing were measured and rejected
  due to translation overhead; loan holes remain.
  See [matched MIR measurements](benchmarks/frames/README.md#logical-mir-compaction).
  Experimental slot reuse combines owner dependencies and forward may-ownership.

## Audit status

- **Committed qualified primary parsing (latest).** Native fixed point:
  3,632,375 bytes, SHA-256
  `13c6c0f3334b21d346d390d96f346486d1fc928a197dd55e921cdf54bb7a4e61`.
  Zero CoW copies in the repeated parser fixture; matched compiler generic
  array copy volume falls by 83.3%. Strict Clang and GCC reproduce the fixed
  point. The legacy seed blocker, complete compiler-process ARC audit, full
  regression run and Windows validation remain open.
  [Measurements](benchmarks/ownership/README.md#committed-qualified-primary-parsing).

- **Direct parser fixups and short source loans.** Native fixed point:
  3,637,712 bytes, SHA-256
  `bfd5fb1cbcd69e1af3e7bf89a1445b5f091877ce8bec092bd7119f69c571c717`.
  Matched compiler allocations fall by 19,084 and retains by 372,197; all
  clone and copied-element counts are unchanged. Parser scaling at 256
  blocks improves from 768 to 256 clones. The legacy seed rejection on the
  preceding FieldReplace source graph is an open P3 blocker.
  [Measurements](benchmarks/ownership/README.md#direct-parser-fixups-and-short-source-loans).

- **December 4 arena fixups.** Native fixed point: 3,613,568 bytes,
  SHA-256 `3bd794f4654f9a7eb280562de382819654a78aad7017fa71de0a3deb11ef909c`.
  Parser and semantic arena fingerprints and invalid-input diagnostics are
  preserved; matched generic-array copied bytes drop from 1.99 GB to 194 MB,
  and median profiled wall time from 0.70 to 0.58 s. See
  [measurements](benchmarks/ownership/README.md#parser-and-semantic-arena-fixups-december-4).
  The preceding seed-built rewrite, Clang and GCC reproduce the fixed point;
  a fresh legacy-seed rebuild, complete regression run, compiler-process ARC
  audit and Windows validation remain unconfirmed. This does not establish an
  independent committed seed.

- **Canonical field loan paths.** The seed-built rewrite and native rebuild
  emit identical 4,242,209-byte C (SHA-256
  `be057f90fb1b15ec4cd8ffb0039ee944afb793fdeb1d9a1b5a914b8da08b9667`).
  Explicit `Instruction` bindings restore legacy seed compatibility after
  identity propagation. Eight focused ownership and layout suites pass.
  [Matched measurements](benchmarks/frames/README.md#canonical-field-loan-paths).
  Full regression, compiler shadow-root audit and Windows remain open.

- **December 3 default ownership pipeline.** Last-use drops and all proven
  direct-call transfers are standard, with verified conservative elaboration
  available explicitly for differential tests. Seed-built R1, native R2/R3
  and GCC-built R3 emit identical default C (4,252,068 bytes,
  SHA-256 `38413c97a35b58092e50e5446f92c9f6aa2df1c9d9ace5d8fe10e07bc0518c30`).
  Conservative output is byte-identical to the preceding compiler on the
  updated sources (3,462,329 bytes, SHA-256
  `bf23dc01ee880b40e639e0624b6c68e27120065c5d04eab70a73eacc4d809813`).
  Full-graph runtime ownership counters balance in all four buffer kinds;
  this is not a full shadow-root/ARC audit. Lexical scope cleanup stays
  experimental until combined with last-use analysis. Historical "normal"
  measurements below refer to the conservative policy.
  All 41 rewrite suite scripts pass after correcting stale frontend type IDs,
  the legacy reference runtime link in the record suite, and moving the
  type-table driver audit to rewrite-emitted C. The legacy-seed-emitted
  type-table driver reports an ARC retain-credit mismatch under the legacy
  runtime audit; its cause has not been established. The rewrite-emitted
  driver and its emitted test program pass ARC audit using both R1 and R2
  as builders. Windows and a full compiler shadow-root audit remain open.

- **December 3 experimental edge-drop check.** Normal and experimental
  rewrite builds reach byte-identical native fixed points under strict Clang
  C11 at the default 8 MiB Linux stack limit. Normal C: 3,304,369 bytes,
  SHA-256 `a65d6ddd85258c4d9b6a432600ba079ac734aab79c7f5ba429230be35cd07a0b`.
  Edge-drop C: 4,082,881 bytes,
  SHA-256 `99ccb28b9ac4361563acc8f0b3b67e937c311d59eb3f4f05d583e4130e4791d6`.
  Three interleaved same-source runs of previous early and new edge-drop
  code: median normal-emission time 8.78 -> 9.11 s, peak RSS 24,780 -> 24,588
  KiB; normal-mode median 8.93 s and 46,680 KiB. New early C grows 4.7%.
  Full-graph profiling removes 131 generic array clones and 3,689 string
  retain/release pairs. Focused branch aliases benefit much more; retain
  the pass as opt-in, not a proven compiler speedup. See
  [measurements](benchmarks/ownership/README.md#experimental-edge-drops-december-3).

- **December 3 experimental last-use transfer check.** Normal and experimental
  rewrite builds reach byte-identical native fixed points under strict Clang
  C11 at the default 8 MiB Linux stack limit. Normal C: 3,285,878 bytes,
  SHA-256 `d88dfe16f04a238cc36df137415783c9d12fcf26b04caec627d2c0344baab111`.
  Early-drop/transfer C: 3,877,293 bytes,
  SHA-256 `8686643fc5c715329d0c701af426353d4344d9afadf45a093d3cc35161118055`.
  Three interleaved same-source runs of previous early-drop and new transfer
  code reduce median normal-output compilation time from 9.40 to 8.93 s,
  peak RSS from 25,348 to 24,756 KiB and C size by 3.3%. Normal-mode median
  is 9.16 s and 46,332 KiB. Same-source full compiler profiling removes
  55,333,817 retain/release pairs (24.3% of retains); all other counters
  and peak logical live buffers remain unchanged. Small sample; keep the pass opt-in pending
  broader workloads, ARC/roots validation and platform checks.
  See [measurements](benchmarks/ownership/README.md#experimental-last-use-transfers-december-3).

- **December 3 lexical lifetime check.** Clang strict C11, Linux 8 MiB stack:
  separate byte-identical R2/R3 fixed points for normal (3,409,822 bytes,
  `b257afed10e7e4a33cbcbe284dbacdd2559f89aa1d03fb39f7c49e436a62557d`),
  early drops (4,210,804 bytes,
  `ca02d9feaf0acf6f58b7b9221e1bf583d9e004f53343b2717f1c684c71bafb7d`),
  and scope drops (4,328,218 bytes,
  `b989e0681618c6535879fbb5b6eb78fe48a77743a98fadec1f9e4087fa0848b2`).
  Scope drops and last-use drops remain separate opt-in modes. See the
  [lexical-drop study](benchmarks/ownership/README.md#experimental-lexical-scope-drops-december-3)
  for focused ARC/CoW checks and compiler overhead.
- **December 3 experimental early-drop check.** Normal and experimental
  rewrite builds reach separate byte-identical native fixed points under
  strict Clang C11 at the default 8 MiB Linux stack limit. Normal C:
  3,272,954 bytes, SHA-256
  `4e3eb5957f0562573fb33c7e7b2cff84fefb9ab87c35054892aa493d945dd5fe`.
  Early-drop C: 3,993,100 bytes, SHA-256
  `04dbcd3a80a692dd4b95f0274f8a285e2f4b69bbd4a5338a4d2c882ceb4dfceb`.
  The early-drop executable also reproduces normal C. Three interleaved
  same-source `-O0` runs reduce median peak RSS from 44,856 to 25,288 KiB,
  but increase median time from 8.72 to 9.55 s. Focused native ARC and CoW
  tests pass; compiler-wide ARC and cross-platform checks remain open.

- **December 3 fused field transfers check.** Two successive rewrite-built
  compilers emit identical C (3,148,430 bytes, SHA-256
  `83dfe04afb53d1ebf91b08f3bb2afe3e2d108866dafaa4f7b279f63c0139b73e`) at
  the default 8 MiB Linux stack limit; strict Clang C11 compilation passes.
  The aggregate benchmark reaches zero clones and copied elements at all three
  sizes; all 27 counters for the other 18 configurations are unchanged.
  No controlled compiler timing or audited full self-compilation was run.

- **December 3 direct accumulation transfer check.** Two successive optimized
  rewrite-built compilers emit identical C (3,075,770 bytes, SHA-256
  `d014e615051aeffbe355dbd52536f443fa191c28923a421f6cea28f20645e257`), strict
  Clang C11 at the default 8 MiB Linux stack limit. Translation of the same
  updated compiler graph took 66.92 seconds with the old-lowering build and
  8.58 seconds with the optimized-lowering build, both `-O0`; this was not
  an isolated repeated timing experiment. A profiled optimized compiler also
  reproduced the fixed point and balanced all four allocation/credit totals.
  Full compiler ARC auditing and cross-platform validation remain open.

- **December 3 explicit copy/move initialization check.** Two successive
  rewrite-built compilers emit identical C for the full graph (3,242,224
  bytes, SHA-256
  `8b7150dae5b264464ef7414211fef4ca675ea79e68b8fa6ffd4dcc497f6c1172`),
  at the default Linux stack limit. Both translations took about 66–68 seconds
  in this run; the earlier unmasked may analysis was stopped at 155 seconds.
  This is a fixed-point check, not a controlled compiler performance benchmark.
  The original bootstrap seed is unchanged.
- **December 3 return-transfer check.** Two successive rewrite-built
  compilers emit identical C for the full graph (2,881,753 bytes, SHA-256
  `2642ab1e0c5bf4550144f849fc342b961ee854870b18aa0064b655932acc620b`), with
  strict Clang C11 and the default Linux stack limit. This rerun does not
  establish audited or cross-platform bootstrap.
- **December 1 evidence.** R1 (built by the original compiler) compiles the full
  eight-module graph. Clang-built R2 emits C identical to R3's, and GCC-built R3
  emits identical R4 C (2,730,044 bytes, SHA-256
  `11fe8513d64b1605cc5e031335df88efc85a0812eaec4ca7c5efa8f540810402`) at the
  default 8 MiB Linux stack limit. Dense slot storage cut the largest generated
  function frame from 6,431,080 to 218,168 bytes (−96.6%; Clang `-O0
  -fstack-usage`, same compiler source graph). The earlier failure at that
  limit came from a generated checker function with 6,484 slots replicated
  across type-specific arrays: a C frame-layout problem, not an I/O error. It is
  resolved on Linux.
- **Historical audit; retested in P1.** An earlier ARC-audited R2 passed a
  linked-module smoke test but exceeded a 140-second self-compilation timeout;
  a separate compiler build failed credit checks even on `return 0`.
  The current seed passes the smoke test and audited generation 2 reproduces
  the committed C after replacing the linear audit ledger lookup with an
  address hash index. This establishes whole-process credit/leak checks on the
  default compiler graph, not recursive physical-root accounting.
- **Not necessarily blockers.** Early probes rejected floating literals,
  explicit rank-one annotations, ordinary literal indexing and user-defined
  methods (`arguments()` is now supported).
- **Scope.** The audit was not a full regression run or an end-to-end
  performance benchmark.

## Ownership transfer consolidation

The existing `Flow` model already unifies verification, borrow-aware liveness,
consumption and physical-slot lifetime analysis. Retain the operation-specific
semantics (including unique-storage checks and CFG effects), but reduce the
number of ways that an operand's ownership is represented.

1. Done: unify `MakeRecord`, `MakeArray` and `Call` with `OperandOwnership`:
   `NoTransfer` has no metadata buffer; `TransferPositions` holds nonempty
   direct operand positions. Decode to distinct consumed slots in `Flow`.
   Position metadata needs no slot renumbering. Verify bounds, duplicate
   credits, destination conflicts and implicit loan-owner dependencies.
2. Done for constructors, direct calls and dictionary insertion (including
   nested field updates): transfer a dead repeated owned slot once, keeping
   other occurrences valid until all reads complete. Conservatively exclude
   a slot also passed to a borrowed parameter. Bare unconverted managed call
   arguments now use their binding slots directly; conversions and computed
   arguments still use typed temporaries. Prefer the value position in dictionary
   insertion, which saves a retain even on unique equal-key overwrites.
3. Done: unify receiver-only and receiver-plus-element update variants as
   `ArrayAppendTake` (boolean), `DictInsertTake` and `FieldUpdateTake`
   (`OperandOwnership`, with position zero reserved for the receiver).
   Borrowed raw `ArrayAppend`/`DictInsert` remain distinct until elaboration;
   nested field updates keep the record owned. The runtime ABI is unchanged.
   The same credit verification and slot remapping serve construction, calls
   and dictionary updates. [Measurements](benchmarks/ownership/README.md#collection-update-consolidation-and-repeated-insertion-december-4).
4. Done for indexed extraction: unify `ArrayRead`, `ArrayGet`, `DictRead` and
   `DictGet` with a boolean `take_input`; ordinary lowering leaves it false.
   Preserve the flag across physical slot remapping and remap only borrowed
   reads during identity-loan canonicalization. Share the consuming C emitter.
   [Measurements](benchmarks/ownership/README.md#indexed-extraction-consolidation-december-4).
   Done for inline aggregate extraction: `ReadField`, `OptionalUnwrap`,
   `UnionField` and `UnionFields` use the same `take_input` flag. Only
   non-consuming field reads are eligible for inferred borrowing.
   [Measurements](benchmarks/ownership/README.md#inline-aggregate-extraction-consolidation-december-4).
   Done: `MakeOptional`, `MakeUnion`, `RewrapValue`, `SetField` use `take_input`;
   `ArraySet` uses `take_item`. Keep runtime unique/shared paths explicit;
   the branch-specific optional-default edge restoration and `ReturnTake` cleanup
   contracts stay distinct for now. Do not model partially owned aggregates or infer ownership
   from C emission. `DupInit`, `MoveInit`, `Drop` and `Clear` remain explicit.

5. Done for append/insert (P0): `FieldUpdate` has explicit operation kinds
   and reuses the position-based credit model; the lowering helper is
   `FieldUpdatePattern`. `FieldReplace` now covers checked array replacements
   at record-field paths. Four remaining `Take` variants are intentional for
   now: `ArrayAppendTake`/`DictInsertTake` distinguish elaborated receiver
   consumption from raw borrowed updates, `OptionalDefaultTake` represents
   branch-specific restoration, and `ReturnTake` carries verified cleanup.
   Broader consolidation remains evidence-gated and is not required for P0.

Do not add an unconditional wrapper or heap-backed operand vector to every
MIR instruction without measuring its effect on the compiler's own storage
and copy costs. Migrate one family at a time; compare generated C, verifier
rejections, ARC/CoW counters and the self-hosted fixed point. Validate each
change to repeated-operand policy against these same checks.

## Ordered milestones

### 1. Functions and a shared type model (done)

- [x] Parse multiple declarations and function bodies. Signatures are collected
  before bodies are checked, so forward calls and mutual recursion type-check;
  checked calls carry resolved function IDs.
- [x] Canonical type IDs for scalars and composed types, carried by checked
  types, resolved names and call targets into per-function IR; C emission never
  recovers types from syntax. `IR.TypeTable` interns `Optional` descriptors by
  payload type ID (nested too) and reserves three scalar IDs. The checker,
  verifier and native emitter share it, and noncanonical caches, duplicate
  descriptors and invalid or cyclic payload links fail verification. Managed
  optional payloads followed in milestone 3.
- [x] Typed parameters, results, direct calls and per-call local frames, with
  source-order argument evaluation. The verifier checks each function's inputs,
  returns, control flow and slot types.
- [x] Argument borrowing, owned results and cleanup on every return (initially
  strings), with C declarations generated before function definitions.

Tests: `tests/test_rewrite_frontend.py` (parsing, signatures),
`tests/test_rewrite_types.py` (interning, table snapshots, distinct optional IDs
across native execution and C emission, ARC checks) and
`tests/test_rewrite_functions.py` (recursive and mutually recursive scalar/string
calls, mixed argument types, source order, lazy defaults, early exits, string
snapshots, invalid calls, missing returns, callee traps). Generated programs
run with ARC auditing, and direct IR tests verify function ownership contracts.

Exit check: recursive and mutually recursive scalar/string functions run natively
with audited generated C; wrong arity/types and missing returns fail. Keep the
existing flat control-flow representation until a concrete requirement
justifies replacing it.

### 2. Records, arrays and value-preserving updates (done)

- [x] **Records.** Flat annotated records with positional constructors, field
  reads and structural identity: canonical fields are sorted by name,
  constructor arguments keep declaration order, and annotations must match
  field names and types. Fields may be `string`, previously declared record
  types or arrays; records may be parameters and results. Forward and cyclic
  record definitions remain unsupported. Native C uses typed value structs, and
  typed copies retain snapshots.
- [x] **Arrays.** `Array[i64]` stays specialized: nonempty literals,
  `Array[i64]()`, `len`, `.append`, `for item in array`, checked `[!index]` reads
  (including Python-style negative indices), bounds traps and indexed mutable
  updates. Every other layout uses generic `S_Array` storage with copy/drop/get
  callbacks derived from type descriptors: `string`, `bool`, flat records
  (`i64`, `bool`, `string` fields), nested arrays, and records and arrays of
  arbitrary acyclic depth, with recursive element ownership.
- [x] **Updates.** Direct field updates on mutable bindings (`p.index += 1`,
  `p.text = new_text`) use typed `SetField`, which retains new managed values
  and releases overwritten ones; `SetField` with `take_input = true` moves
  eligible dead owned replacements instead. The source `FieldTarget` references the actual
  binding, avoiding a redundant full-record copy. Indexed and nested paths
  (`tokens[!i].text = value`, `outer.inner.data[!i]`, `rows[!i].inner.name`,
  `p.nodes[!id].right`) read each intermediate value into an owned slot, update
  it, and write back in reverse order through `SetField`/`ArraySet`. Indices are
  evaluated once, mutable bindings are enforced, and CoW preserves snapshots.
- [x] IR verification and C ownership cover all supported nested layouts,
  reusing `S_Array`, typed callbacks and the specialized `S_Array_i64`. This
  implementation was later forked into the rewrite runtime.

Tests (under `tests/`): `test_rewrite_composed_records.py`,
`test_rewrite_nested_records.py`, `test_rewrite_arrays.py`,
`test_rewrite_managed_arrays.py` (string-array ARC/parity),
`test_rewrite_record_arrays.py`, `test_rewrite_nested_arrays.py`,
`test_rewrite_nested_text_arrays.py`, `test_rewrite_arbitrary_nesting.py`,
`test_rewrite_recursive_updates.py`, `test_rewrite_record_array_fields.py`,
`drivers/array_ir_test_driver.sirius` (both element types) and direct record IR
tests. Coverage: CoW overwrite, self-assignment, append, calls and function
boundaries, iteration, UTF-8, embedded NUL, snapshots across multiple arrays and
record fields, invalid programs, bounds traps and audited native C.

Exit check: arrays of token-like records, nested arrays of initialization facts
and parser-state-style updates preserve aliases and pass ARC auditing,
including overwrites, loop exits and early returns.

### 3. Optionals, dictionaries and string assembly (one open item)

- [x] **Optionals.** `Optional[T]` generalized to records, strings, arrays,
  dictionaries and other executable payloads with type-specific ARC: unwrapping,
  lazy defaults and `else return`; use as record fields, array elements and
  dictionary values (including nested optionals and CoW/ARC snapshots);
  `[?index]` reads on arrays (negative indices included) and dictionaries; and
  explicit `T?(value)` / `T?()` construction. `Optional[T]` remains the
  annotation form; `T?` annotation sugar is out of scope.
- [x] **Dictionaries.** Canonical `Dict[K,V]` descriptors, `Dict[K,V]()`,
  `.insert`, `len`, checked `[!key]` reads and `.get(key) -> Optional[V]` for
  `i64` and `string` keys with supported acyclic values, including managed
  record, array and dictionary payloads. Checked reads trap on absence. Native C
  uses generic dictionary copy/drop callbacks. `for key in dict` iterates a
  read-only snapshot with no mandated key order, via the existing dictionary
  cursor runtime. Hash-slot iteration order is transitional; insertion order is
  a pre-bootstrap task (6B; §7.6, §10).
- [x] Separator `.join(Array[string])`, reusing the runtime implementation
  with UTF-8 byte and embedded-NUL behavior.
- [ ] Migrate the rewrite's symbol-table operations to rewrite-built native code
  as later source features become available.

Tests: `tests/test_rewrite_optionals.py` and `tests/test_rewrite_dictionaries.py`
(`i64` and `string` keys, nested loops, CoW, managed symbol-table values, ARC-audited
native runs, empty and singleton `join`, invalid operand types).

Exit check: the scoped binding dictionary patterns in
[semantic.sirius](src/semantic.sirius) and chunk assembly in
[lower.sirius](src/lower.sirius) run in small standalone programs; missing
lookups, managed defaults and shared updates are covered.

### 4. Enums, labeled unions and matching (done)

- [x] **Enums.** Payload-free `enum` declarations with ordered labels and an
  unowned scalar tag. `Label()` and `Enum.Label()` construct values,
  `Enum.index(value_or_label)` returns the stable declaration-order index, and
  equality and aggregate storage use canonical enum descriptors.
- [x] **Labeled unions.** Record-based aliases (`let U = A | B`) with explicit
  `U.A(record)` construction. Canonical descriptors keep ordered labels and
  structural record payloads; native values store an inline tagged payload with
  type-specific ARC. Arrays, dictionaries, optionals and functions carry union
  values as owned copies, and `.index` works on unions.
- [x] **Contextual injection.** Direct record constructors and structurally
  unique stored records convert to a union in typed bindings, calls, returns,
  `Array[Union]` literals/append/indexed updates, `Dict[K,Union]` inserts,
  optional payloads, record fields and union `.index` calls. Direct constructors
  select their label even when payloads have the same shape; ambiguous stored
  records are rejected, and tagged unions are never implicitly relabeled.
  Lowering emits verified `MakeUnion` instructions with owned temporaries,
  preserving CoW and branch targets. Record and union declarations resolve in
  source order, so later records can hold earlier unions. Already constructed
  arrays, optionals and dictionaries are recursively rewrapped (`RewrapValue`
  checks source and destination; C helpers allocate separate storage rather than
  aliasing incompatible element layouts).
- [x] **Match.** Exhaustive `match` over enums and unions with bare tags and
  positional record-field bindings, duplicate/missing-label checks and native
  tag dispatch. Matched fields are owned copies with ARC/CoW, and unreachable
  unmatched-tag paths trap. Tag-only groups (`A | B`) and shared binders
  (`(A | B)(x)`) require identical binder types; each alternative's canonical
  field indices are resolved before lowering. Local `Type.Label` patterns
  (mixed qualified/bare groups included) check qualifier compatibility against
  the scrutinee's canonical type and reject duplicates regardless of spelling.
- [x] **Imports.** Qualified record constructors (`Alias.Record(...)`) use a
  module-specific public interface and shared canonical descriptors. Enum/union
  label constructors, `.index` and qualified matches work across modules
  (`Alias.Type.Label`). Shared binders follow the defining module's constructor
  field order, even for private record variants of public unions. Public type
  access is enforced without exporting private constructors. Nested field
  patterns and wildcard/default arms are deferred.
- [x] **Equality.** `==` and `!=` for enums, records, tagged unions and
  optionals use typed descriptors without nominalizing records. Recursive record
  fields compare arrays and dictionaries by value; direct collection comparison
  remains reserved. Nested dictionary equality goes beyond the design
  (§6.5: dictionaries have no equality, so composite equality that contains one
  is rejected); remove it under 6B. Direct array `==` is still reserved here; the
  design now proposes whole-value array equality (D15).

Tests (under `tests/`): `test_rewrite_enums.py`, `test_rewrite_unions.py`,
`test_rewrite_contextual_unions.py`, `test_rewrite_aggregate_rewrap.py`,
`test_rewrite_match.py`, `test_rewrite_imported_unions.py`,
`test_rewrite_equality.py`, and the drivers `drivers/enum_ir_test_driver.sirius`
and `drivers/union_ir_test_driver.sirius` (plus IR drivers for rewrap and
equality). Coverage includes malformed typed IR, ARC and CoW snapshots.

Exit check: the token/node enums and instruction union shapes can be declared,
constructed and matched. Same-shaped labels stay distinct; nonexhaustive
matches, invalid payloads and incompatible grouped binders fail.

### 5. Specialization required by the compiler (two open items)

- [x] Specialize omitted parameter types at concrete call sites of linked
  modules, cached by defining function ID and concrete argument types. Covers
  imported and transitive calls, recursive reuse and deterministic output, with
  a bounded expansion for polymorphic recursion.
- [x] Infer returned-parameter and fixed-result rules for linked generic
  functions: transitive imported forwarding, forward local calls, arithmetic,
  multiple-return validation at instantiation, checked index/field projection
  paths (also through imported calls) and unannotated immutable locals
  (respecting shadowing and lexical scopes). Cyclic dependencies, mutable
  aliases and annotated locals still require explicit results.
- [ ] Compile the actual generic usages in the rewrite source graph, extending
  result inference only where that graph needs it. Templates currently
  instantiate only through the source-module linker, and the `ResultRule`
  mechanism approximates result types (fixed `i64` arithmetic, projection
  paths). Do not grow it into a second type checker: infer results by checking
  the specialized body with concrete argument types in the normal expression
  checker, and require annotations for unresolved recursive results at first.
  Preserve specialization caching, deterministic output and inconsistent-return
  checks. Standalone single-file specialization can follow independently.
- [ ] Implement the generic comparison and output operations the compiler
  sources need, specializing native C operations by checked type and rejecting
  unsupported operations during checking.

Tests: `tests/test_rewrite_generics.py` and
`tests/test_rewrite_inferred_generics.py` (native ARC/CoW checks, invalid cases).

Exit check: repeated calls reuse one specialization; integer, Boolean and string
specializations execute correctly in audited native C. First-class functions,
lambdas and general callback inference are not needed by today's graph.

### 6. Source modules and compiler I/O (done)

- [x] **Module graph.** Parse `import Path.Module alias Local` and `export`;
  build a deterministic, cycle-checked graph with source-local aliases and
  public/private visibility queries. A parse-only CLI, `--check-modules root
  Entry`, exposes it (`tests/test_rewrite_modules.py`: missing imports, alias
  conflicts, cycles, repeatable dependency order).
- [x] **Linking.** Link acyclic source imports with explicit aliases,
  private/public boundaries, exported typed function calls, record types and
  constructors, sharing canonical descriptors and assigning stable function IDs
  in source order. Imported enum/union constructors, `.index` operations and
  match qualifiers resolve through the importing module's own aliases, without
  importing private declarations as unqualified names. Cross-module
  specialization covers explicitly result-typed generics with omitted parameter
  annotations and source-local visibility, interns concrete descriptors and
  eliminates unused templates (`tests/test_rewrite_linked_modules.py`:
  transitive calls, managed record payloads, invalid imports, ARC).
- [x] **Constants.** Constant declarations are distinguished from union
  aliases. The bootstrap `i64` subset is evaluated in the defining module:
  signed decimal literals, earlier local constants and qualified exported
  constants, with lexical shadowing and specialization resolved there. Uses
  lower to typed IR constants with no runtime initialization. General
  compile-time expressions, annotations, forward references and other payload
  types remain deferred (§11). Proposed: compile-time evaluation is pure by
  default, with effects behind an explicit opt-in (D28).
- [x] **Source blockers found by compiling the rewrite graph with R1**, each
  fixed with focused tests:
  - Compiler enum wrappers reconciled with the target semantics: 44 wrappers
    replaced by direct label calls and explicitly typed locals for reassignment,
    preserving payload-bearing union wrappers.
  - Contextual empty array literals (`ir.sirius:25`) use expected-type
    propagation through annotated bindings, typed returns/calls, record
    constructors, nested literals, explicit optional payloads, plain
    reassignment (`parameters = []`) and `.append()`/`.insert()` receivers
    (including contextual union labels and specialized generic bodies).
    Unconstrained `[]` stays invalid, with no default element type or new
    inference pass.
  - Same-module qualified labels in `.index(...)`
    (`Lex.TokenKind.index(Lex.InvalidChar)`, `IR.Instruction.index(IR.StringEnds)`)
    use the receiver descriptor's label order, preserving binding shadowing and
    checking export visibility; they lower to existing integer constants.
    General cross-module label resolution and three-part bare labels remain
    outside this subset.
  - Direct module-qualified enum constructors (`Parser.Call()`) and match
    alternatives (`Parser.MatchCase`, `IR.Call(dst, target, arguments)`) use
    alias-scoped label and constructor maps from exported declarations, which
    also pass into generic specialization. Import aliases are distinguished from
    local sum-type qualifiers, and duplicate labels stay ambiguous even with
    identical descriptors. The imported-union suite passes 10 native
    ARC-audited and 37 invalid cases.
- [x] **Compiler I/O and runtime.** The C runtime is forked into
  `runtime/` with a distinct header and startup symbol, separating
  native linking from legacy seed-built drivers; the rewrite ABI need not
  preserve legacy compatibility. `arguments()`, `read_text` and `write_text`
  work, including failure results, argument arrays and the `Optional[string]`
  early exits used by the CLI.
- [x] **Entry point.** `--compile-modules root Entry output.c`, rooted at the
  entry module's `main`, verifies one linked IR module before C emission; the
  original single-file CLI is unchanged.
- [x] **Self-compilation attempts.** R1 compiles and runs the actual lexer with
  a minimal no-I/O driver (strict C11 and ARC auditing), then the full graph; the
  rewrite itself then compiles the lexer and the full graph. Each fix is
  followed by a rerun and an inventory of remaining unsupported constructs.

Exit check: compile [lexer.sirius](src/lexer.sirius) with its test driver first,
then the parser, checker, IR verifier and full compiler graph. Test
missing/private imports, cycles, colliding names and I/O errors. Track each
remaining source construct as a concrete blocker rather than flattening modules
or stripping types to get a one-off build.

### 6A. Explicit MIR ownership and last-use transfers (pre-bootstrap, in progress)

The emitter still inserts retains/releases around managed calls, constructors
and other container operations. So far, borrowed append/insert receivers and
typed copies and moves have explicit initialization/overwrite operations, and
return ownership and exit cleanup are explicit. Other result operations still
have implicit overwrite cleanup, now omitted for proven initialization sites
in last-use C emission. The verifier checks definite availability, possible
initialization for init destinations, consumed slots and conservative
exit-cleanup coverage, but does not yet establish ownership balance for general
lifetimes.

*Why it matters.* Retaining a container just before a consuming runtime
operation defeats uniqueness even when the old value is dead. A focused runtime
probe of ten dictionary inserts measured ten clones and 45 existing entries
copied with retain-before-insert, versus zero clones with direct ownership
transfer. That is a call-pattern measurement, not an end-to-end speedup;
repeated array accumulation has the same structural risk, so measure it
independently.

*Lowering today:* one typed slot per value-producing AST node. Ordinary
container length/index/get expressions use their binding directly, fresh array
and dictionary literals move into bindings, and eligible whole-binding updates
consume and replace the binding. Other variable reads still retain a copy in
an expression slot; calls, arbitrary aliases and nested or chained updates
remain conservative. Nested updates such as
`values.items = values.items.append(...)` need the child buffer moved out of
its parent (or a fused verified equivalent). The default liveness pass now
handles ordinary last-use drops and transfers after ownership elaboration.

Done:

- [x] **Compact C slot storage** by physical storage class: one cell per typed
  logical slot and no cell for untyped holes (not lifetime-based slot reuse).
  Compiler stack frames were measured, and native and ARC-audited programs and
  fixed points verified at the default Linux stack limit.
  `tests/test_rewrite_slots.py` checks exact storage counts on sparse typed IR.
- [x] **Baseline accumulation fixtures.** [Seven native
  workloads](benchmarks/ownership/README.md) cover both array layouts,
  scalar/managed dictionary values, inline aggregate updates and shared
  snapshots. At 2,048 updates every case clones 2,048 times and copies 2,096,128
  elements/entries; preserve this pre-MIR profile when evaluating later
  transfers.
- [x] **Consuming append/insert.** Borrowed `ArrayAppend`/`DictInsert` elaborate
  into `Dup` plus `ArrayAppendTake`/`DictInsertTake` with a fresh typed
  temporary; branch targets are remapped, the result is verified, and consumed
  slots are cleared before the result is stored. The definite-initialization
  worklist kills consumed slots on outgoing edges, then marks the result
  available. Malformed-IR tests cover use after transfer, repeated consumption,
  branch joins, loop backedges and packed state bit 63; native ARC and exact
  baseline counter tests preserve conservative behavior, and direct Take on
  unique buffers produces zero clones. The pass runs after raw IR verification
  at emitter entry, and both raw and elaborated IR are verified. R1 and R2 emit
  byte-identical full-graph C at the default Linux stack limit. See
  `tests/test_rewrite_ownership_ir.py`.
- [x] **`Dup`/`Move`/`Drop`** for managed strings, both array layouts,
  dictionaries, records, unions and optionals. All six typed copy instructions
  elaborate to descriptor-driven `Dup`; explicit moves and drops invalidate
  source slots (self-move preserves the slot), and cleared storage is safe to
  clean up. Direct IR tests cover consumption, invalid uses, destination
  overwrites, nonzero union tags, present/absent optionals and exact ARC
  counts. At this stage no last-use moves or early drops were synthesized.
- [x] **Return ownership and function-exit cleanup.** `ReturnTake` transfers
  the existing owned result directly, without a return-specific `Dup` or
  result slot, and conditionally drops a canonical list of all ownership
  slots (including the now-empty result slot for managed results). The
  verifier checks full coverage, slot types and definite availability of the result. The zero representation of
  uninitialized/consumed cells makes the conservative cleanup valid on all
  paths, without runtime ownership flags or a may-live matrix. Grouped C cleanup
  loops come from the MIR list, and there is no runtime record RC. All 27
  counters still match the baseline in all 21 accumulation configurations.
  The managed-return fixture `tests/drivers/return_ownership.sirius` measures
  84 retains instead of 96, with 12 fewer releases and identical allocation,
  CoW clone and copied-element counts.

- [x] **Explicit copy/move initialization and overwrite cleanup.** `Clear`
  conditionally drops and zeros an ownership slot; `DupInit` and `MoveInit`
  require empty destinations and emit assignments with no implicit release.
  A distinct-slot copy/move expands to `Clear` followed by its init variant;
  self-copy/self-move preserve the verified source without ARC operations.
  Append/insert receiver temporaries use `DupInit` directly. The verifier
  tracks packed possible initialization facts by union at joins, alongside
  definite availability by intersection, and checks both after loop convergence.
  An init following an unbypassable clearing operation is proved locally;
  the may-fact matrix tracks only destinations that need a CFG proof. The
  initial unmasked may analysis was abandoned after a self-compilation
  attempt exceeded 155 seconds.
  Tests cover occupied destinations, branch joins, loop backedges, parameters,
  self-move, invalid reads after clearing and ARC-audited native execution.
  All 27 accumulation counters are unchanged in all 21 configurations.
  MIR retains conservative clears for ordinary copy/move destinations;
  the final verifier's sparse emission plan now omits proven-empty clears
  in last-use mode.

- [x] **Direct container reads and `v = take(v, ...)`.** Lower ordinary
  array/dictionary length, index and get receiver reads directly from a binding
  rather than materializing an owned node-slot copy. Recognize a plain whole-
  binding assignment of one append/insert whose receiver is the same binding;
  evaluate its arguments before taking the receiver and writing the result to
  that binding. Move fresh literal credits into bindings. No new IR instruction
  or runtime ownership flag is required. Preserve actual snapshot copies,
  especially iterable snapshots, and fall back for chained/nested updates and
  conversions. Verified before/after IR using `tests/drivers/accumulation_ir.sirius`.
  All four unshared array/dictionary fixtures have zero clones, copied entries
  and container retains at 512, 1,024 and 2,048 updates; shared clone/copied
  counts are exact and all 27 nested aggregate counters are unchanged. Tests
  cover receiver reads in arguments, optional lookups, iterable mutation,
  nonself/chained assignments and managed elements under ARC auditing. General
  borrowed variable reads and earlier drops remain open.
- [x] **Fused field-level transfers for inline record paths.** Recognize
  identical record-root/path append or insert self-updates. Skip synthetic
  parent reads and writebacks, evaluate arguments before `FieldUpdateTake`,
  and transfer/restore the child buffer inside that one instruction. Verify
  path, operand types and definite parent availability; no partially moved
  state spans a CFG edge. Drop fresh container/record constructor argument
  credits immediately after construction and move fresh record results into
  bindings. Zero clones and existing elements copied for `aggregate` at
  512, 1,024 and 2,048; separate ARC audit passes. Other 18 benchmark rows
  match all counters. Shared snapshots still force the existing runtime CoW.

Open:

- [x] **Explicit field-update operation (P0).** `FieldUpdate` and
  `FieldUpdatePattern` replace the previous MIR and lowering names. The
  verifier rejects mismatched operation kinds, paths and key operands. The
  existing append and insert paths share the original ownership contract.
- [x] **Indexed record-field array replacement (P0).** `FieldReplace` uses
  the existing ownership-position and mutation contracts. Direct array field
  assignments and reverse writeback of modified inline elements update the
  owned field cell without a retained intermediate receiver. Earlier checked
  reads remain in place; nonmatching paths fall back to ordinary lowering.
  The existing MIR verifier and remapper cover replacement operands, paths,
  live loans and transfer credits. Native regression tests cover both array
  layouts, managed children, nested and compound updates, real snapshots and
  bounds/evaluation order in all four emission modes. The default fixture
  clones only twice for genuine snapshots. P0 step 3 removes the manual
  parser detachment with unchanged clone/copy counts. Single-definition field
  borrows already span CFG edges; multiple-definition loans, indexed
  projections and additional argument-read aliases remain evidence-gated
  follow-ups.
- [ ] **Remaining instruction ownership.** Distinguish initialization,
  overwrite, borrowed reads and owned results for other instructions, moving
  remaining cleanup policy out of C emission incrementally (§8, §13.1).
  The final verifier now derives sparse clear/exit emission from possible
  initialization in last-use mode, including proven-empty result writes.
  Broader loans and any future partially moved values require a separate
  verified design; they are not prerequisites for the fused P0 updates. Direct terminal
  return transfer now verifies that its result is owned, including with
  borrowed parameters and projections.
- [x] **Measure the cost of the zero representation.** The
  [frame benchmark](benchmarks/frames/README.md) records per-function static
  layout, exact dynamic entry/return visits and sampled block timings on
  full-graph native self-compilation. On Linux/Clang 17 `-O0`, 14,107,081
  calls/returns each walk 175,353,141 ownership cells in total per phase;
  f34 alone accounts for 48.2% of visits. Gross sampled estimates (including
  clock overhead) are 0.49 s for entry and 2.36 s for cleanup. Three plain
  runs have a 7.940 s median. Counts reproduce across two runs; all output
  matches the fixed point. This does not measure avoidable visits or speedup.
- [x] **Selective return cleanup and redundant clears.** In last-use mode
  extend the final verifier's may-initialization mask to all owning slots.
  After convergence, omit only definitely empty clears and collect possible
  ownership roots at each return (excluding the transferred result). Keep
  full canonical MIR cleanup lists; specialize emission, not the verifier
  contract. Both dense and reused layouts benefit. On the matched 206-function
  graph all 959 return sites have empty residual ownership sets; dense C
  shrinks by 16.7%, and median translation time falls 6.695 -> 4.978 s.
  Conservative and scope-drop modes retain full cleanup. Earlier December 3
  experiments were reverted; see [measurements](benchmarks/frames/README.md).
- [x] **Result initialization without overwrite release.** Reuse the final
  verifier's may-initialization facts to identify whole-slot writes that are
  empty on every incoming path, or whose receiver is consumed before storing.
  Keep true replacements, field updates and explicit drops unchanged. Both
  last-use layouts consume the same sorted instruction-index plan. Matched
  C removes 7,950 replacement-helper calls; dense median translation time
  5.042 -> 4.631 s. See [measurements](benchmarks/frames/README.md).
- [x] **Selective entry zeroing.** Collect possible-only ownership at
  conditional clears, replacements and returns using the final verifier's
  converged must/may state. Preserve entry zeroing for the entire compatible
  storage group containing any such slot, in both last-use layouts; the
  conservative and scope-drop modes retain full zeroing. Matched compiler
  graph: 17,543 dense / 9,436 reused static entry-zeroed cells -> 0;
  206,803,022 dense dynamic logical visits -> 0. Isolated timings are nearly
  unchanged (4.587 -> 4.567 s dense; 4.363 -> 4.280 s reused). Matched
  ARC/CoW counters, MSan in both layouts, seed and fixed point pass.
  See [measurements](benchmarks/frames/README.md). Defer per-cell selection
  until a workload demonstrates that group-level fallback is costly.
- [ ] **Control-flow ownership verification.** Valid use of live slots, balanced
  ownership across joins and loops, correct overwrites, early exits and
  returns, and no double drops or use after transfer. Account for borrowed
  values and their owners, including nested aggregate operations, and add
  malformed-IR tests.
- [ ] **Liveness and scope drops (default last-use; experimental lexical drops).**
  `ir.sirius` shares checked instruction flow decoding with the verifier and
  computes backward packed live-in/live-out sets at block boundaries, iterating
  through loop backedges. After elaboration, insert `Drop` for a just-read or
  just-defined owned slot dead on every successor of an ordinary fallthrough;
  skip consumed inputs, deduplicate repeated operands, remap targets and
  reverify. At a branching terminal, intersect live-out plus its own
  operands/result with the owned-slot mask and subtract the successor's
  live-in; exclude consumed inputs. The original definite-initialization
  verifier proves availability on these edges, and transformed MIR is checked
  again. Inline fallthrough drops and private taken-edge `Drop`/`Jump`
  blocks preserve other predecessors. Dead owned parameters drop once at
  entry; backedges to original instruction zero skip the prologue. A focused
  comparison with the previous experimental mode eliminates three of four
  array clones and the remaining unnecessary dictionary clone; the one live
  fallback snapshot still clones. See [measurements](benchmarks/ownership/README.md#experimental-edge-drops-december-3).
  Paths without a proven last read/definition or edge death still retain
  conservative exit cleanup. Local loans have explicit owners and can span
  blocks, with transitive uses, loop refresh and lexical scope exits checked
  by a backwards CFG proof.
  Last-use drops and transfers are the default; `--early-drops` and `--compile-modules-early-drops` are aliases.
  `--conservative-ownership` and its module equivalent preserve the original
  verified ownership-elaboration policy for differential tests. A 128-update
  dead-alias test avoids all loop clones, preserving one
  real snapshot clone per container; 64 independent arrays reduce peak live
  buffers from 64 to one with identical allocation and ARC totals. Compiler
  timing increased in the initial drop-only experiment, before consuming
  calls reduced cloning and allocations. The historical comparison is retained.
  See the [experiment](benchmarks/ownership/README.md#experimental-backward-liveness-and-early-drops-december-3).
  The elaborated module is now checked and transformed function by function
  using the same decoded flow; raw and transformed MIR are still verified.
  Lexical metadata is now carried through parser scopes, semantic resolution,
  lowering and MIR transformations. Per-slot half-open ranges and stable
  instruction source points describe lifetime boundaries independently of MIR
  addresses. `--scope-drops` and `--compile-modules-scope-drops` insert
  conditional `Clear` on scope-exiting edges (including unconditional jumps,
  break/continue and loop backedges). Return uses existing frame cleanup.
  The pass releases managed children of inline aggregates; moved or never
  initialized slots are harmless to clear. The verifier checks range shape,
  bounds and operand/result containment. Tests cover shadowing, match binders,
  loops, branch edges, return, optional values and CoW snapshots. See
  [measurements](benchmarks/ownership/README.md#experimental-lexical-scope-drops-december-3).
  Keep scope drops opt-in: metadata increases compiler memory/time even in
  normal mode. The experimental combined policies now compose lexical cleanup
  with borrowing and last-use drops and remove proven-empty clears before
  physical slot allocation. Combined compaction also removes inert Nops
  and empty backward edge trampolines without fallthrough. P1: reduce
  lexical metadata/analysis costs if measurements justify it; compare combined and default policies before
  promotion. Liveness now includes transitive borrow-owner dependencies;
  those facts now drive experimental physical slot reuse (8A); reuse them for
  the parallel-region rule (§8.1).
- [ ] **Last-use transfers (default; remaining coverage and audit open).**
  `DupInit` whose distinct source is an ordinary last-use drop candidate
  becomes `MoveInit`; skip only that source drop and remap branch targets.
  This covers typed copies (including inline aggregates), copies feeding
  returns, and receiver copies introduced for borrowed append/insert.
  Verify the transformed module and preserve copies used on any successor,
  including explicit drops and loop backedges. The new fixture measures six
  static moves and five retained copies; compared with earlier drops alone,
  array and dictionary retains each fall from two to one and string retains
  from 13 to nine, without changing clone counts or snapshots. See
  [last-use transfer measurements](benchmarks/ownership/README.md#experimental-last-use-transfers-december-3).
  Done: mixed record-field transfers, optional/union construction, and dead
  inline record/optional/union extraction (including grouped match fields).
  Absorb same-block explicit fresh-constructor drops; transfer repeated owned
  constructor inputs at most once, preserving live aliases and loan dependencies. Verify consumption and release only the
  unselected managed siblings when extracting. Native fixed point and ARC
  regressions pass; [measurements](benchmarks/ownership/README.md#inline-aggregate-transfers-december-4).
  Done: append and dictionary insertion, array literal construction, indexed
  replacement and inline field-path collection updates with selective transfer
  of managed operands. Done: consuming checked and optional indexed extraction
  of managed children, copying only on shared storage. Done: ordinary record-field
  replacement, optional defaults and structural rewraps. Done: repeated
  constructor and direct-call operands, repeated dictionary key/value operands,
  and indexed/inline aggregate extraction consolidation. Done: unify remaining
  non-branching fixed-arity pairs. Done: direct managed call argument lowering.
  Done: scalar iteration of fixed operands and CFG successors removes
  transient arrays in decoding, verification, liveness and borrow facts.
  Done: reduce literal decoding and C-emission string allocation costs;
  fuse string concat trees with a single allocation and no heap operand array.
  Done: exact typed verification without redundant operand-type arrays or
  recursive admissibility checks, cached managed-child facts, shared canonical
  type-table validation and packed decoded operand lists. Done: bounded scalar
  projection scheduling, parser state threading and arena fixups. See the
  completed-work record and benchmark links above. Next: P0 nested updates
  and parser scaling, then P1 correctness audits; further decoding/sharing
  changes require new profiling evidence.
  Preserve old values whenever aliases or later uses require them, reuse inline
  record storage when statically safe (no runtime record tracking), and keep the
  runtime CoW fallback when uniqueness is unproven. Require zero clones and zero
  existing elements copied for unique accumulation, linear dictionary
  allocation/managed-element ARC growth and unchanged snapshots. Re-run the
  accumulation fixtures and compiler workloads after each change.
- [ ] **Parameter conventions.** Infer borrowed/consumed conventions
  incrementally (§8.3), with owned results and consistent recursive-call
  contracts. Do not conflate source binding immutability with a calling
  convention. Record conventions for eventual module interfaces without
  introducing a portable ABI. The internal ABI now supplies owned arguments
  from the caller; `Call` transfer positions select last-use managed arguments,
  at most once per slot, while other owned parameters retain their inputs. Implemented:
  direct-call convention inference starts recursive groups borrowed and
  iterates ownership demand to a fixed point; results stay owned. Stable
  single-definition `BorrowCopy`, `BorrowField` and `BorrowPath` use explicit owner dependencies
  across blocks and backedges; the verifier rejects invalid loans, transfers
  and cleanup. See
  [measurements](benchmarks/ownership/README.md#inferred-borrows-december-3).
  Identity-loan propagation now eliminates verified `BorrowCopy` slots before
  last-use analysis, stopping at owned snapshots and field projections.
  [Matched measurements](benchmarks/frames/README.md#identity-loan-propagation-december-3).
  Nested field loans now use a canonical root and field path; projection-only
  intermediate slots are eliminated before liveness. Retained snapshots remain
  boundaries. [Measurements](benchmarks/frames/README.md#canonical-field-loan-paths).
  Stability fact collection now filters by local loan candidates and their
  owners; descendant read propagation stops at owned roots and borrowed
  parameters. The matched compiler graph emits identical C with less compiler
  ARC and CoW traffic. [Measurements](benchmarks/ownership/README.md#selective-loan-stability-facts).
  Remaining: multiple-definition loans and path-sensitive mutation analysis,
  eventual `Fn` adapter copies and module
  interface fingerprints (D31); convention changes introducing caller copies
  should be diagnosable (D3). No uniqueness polymorphism is introduced.
  Fingerprints remain two-level (interface versus implementation).
- [x] **Physical ownership roots in ARC auditing (sampled boundaries).**
  Typed physical ranges reuse recursive inline cell scanners to reconcile
  ARC credits exactly with heap edges and owning roots, including nested
  frames and reused storage. Audit-only zero initialization avoids scanning
  uninitialized managed cells. Focused fixtures cover all four emission
  modes; sampled full compiler self-compilation passes on Linux/Clang.
  Exact prepared-MIR checkpoints now extend this coverage to stable
  intermediate states (see P1). Broader ownership-mode validation, ordinary
  sparse initialization, borrowed-pointer validity and cross-platform
  coverage remain P1 tasks.

Exit check: emitter ownership policy is represented and checked in MIR for the
supported subset; unshared accumulation no longer clones on every update; shared
snapshots, nested updates, branches, loops, recursion and early returns remain
correct under ARC auditing. No SSA conversion is required. Consult the original
compiler's ownership and verifier passes for reusable algorithms, not as
authoritative semantics. Copy diagnostics and more advanced uniqueness
optimization remain follow-up work. Simplify unused inherited runtime helpers
only after their replacement contracts and ownership tests are in place.

### 6B. Observable semantic corrections (open)

- [ ] **Insertion-order dictionary iteration** (§7.6, §10). A native probe
  inserting keys 1–10 yielded `3,4,1,7,9,8,10,2,5,6` instead of insertion order.
  Keep the native runtime during bootstrap. Prefer dense key/value columns with
  a hash index if a focused runtime change suffices; a smaller order-tracking
  change is acceptable. Test growth/rehashing, replacement without reordering,
  CoW and iteration snapshots, and managed keys and values. Migration to the
  Sirius library can wait for generic infrastructure. Dictionary ownership
  measurements taken before this change are provisional: clones currently cost
  one allocation per entry, and a column representation changes that. The hash function is not
  observable once iteration follows insertion order (D23); keep the fixed seed
  and choose for speed.
- [ ] **Valid UTF-8 strings** (§9). A native probe accepted `"é".slice(0, 1)` and
  returned byte 195 as an invalid string. Check literal/input boundaries and
  slice/find boundaries; distinguish raw bytes from strings, retaining
  byte-oriented lexing and `byte_at`. Test multibyte text, NUL, malformed input
  and I/O failure. Proposed (D22): raw bytes are `Array[u8]`, validated with
  `string.from_utf8(bytes) -> Optional[string]`; `byte_at` returns `Optional[u8]`
  and migrates only after the fixed point, since the lexer uses `i64` today.
- [ ] **Equality eligibility and array equality** (§6.5, D15 proposed). Centralize
  the rule: function and dictionary values have no equality, so reject composite
  equality that would need them, including records that contain a dictionary.
  Direct array `==` becomes whole-value equality (length, then elements)
  returning `bool`; implement it after the fixed point and once accepted, and
  keep elementwise comparison on named functions. Before enabling floating-point
  elements, audit pointer-identity shortcuts: shared storage must not make NaN
  compare equal to itself. Test checked IR as well as native behavior, and
  preserve separate key equivalence.

### 7. Self-compilation and a separate seed (Linux cutover complete)

- [x] Establish native fixed points from the original seed historically, then
  break the legacy dependency with a committed rewrite-owned seed.
- [x] Add an independent build/fixed-point test: [clean bootstrap](tests/test_rewrite_bootstrap.py).
  Pin the current source graph, entry, C flags and runtime; test without a
  cached executable or legacy files.
- [x] Build compiler and IR drivers using the rewrite itself by default. Run
  the rewrite regression suite with rewrite-built compilers. Historical differential tests were removed with the old compiler. Some individual compiler overrides remain suite-specific.
- [x] Commit a separate [C seed](bootstrap/compiler.c) and switch the root
  build, test and regeneration commands to the rewrite. Promote the rewrite to root and remove the old compiler, runtime, seed and tools.
- [x] Add full compiler-process ARC credit/leak auditing and verify audited
  self-compilation against the committed fixed point on Linux/Clang.
- [ ] Complete independent recursive root/edge auditing (P1) and validate
  independent bootstrap on Windows and other target platforms.

### 8. Architectural preparation for the full design (open)

Keep these changes incremental: no new IR framework or storage rewrite solely
for future flexibility. The existing typed flat IR and canonical IDs are useful.

- [ ] **Generalize `TypeDescriptor`** and its interning/verification in
  [ir.sirius](src/ir.sirius) to carry kind-specific information: scalar category,
  width and signedness; array element and rank; record fields; ordered union
  labels and payloads; optional payload; function signature and relevant
  guarantees; dictionary key/value types while intrinsic. `Array[T, 2]` must
  differ from `Array[Array[T]]`, and `Array[T]` and `Array[T, 1]` must intern
  identically. Rank-one execution can remain the initial subset. Keep physical
  layout and inferred borrow/consume conventions separate from logical type
  identity; portable interfaces must not depend on process-local IDs.
- [ ] **General member calls.** Parse them in [parser.sirius](src/parser.sirius)
  and resolve them in [semantic.sirius](src/semantic.sirius) instead of
  reserving built-in method names in syntax. Resolve ordinary methods with a
  `this` parameter (§5.3), intrinsic operations and, eventually, callable
  fields where the design supports them. Keep existing typed IR operations as
  lowering targets, and reject unknown, ambiguous and inaccessible methods
  semantically. Extend the same approach to operators and generic type
  applications as needed. Proposed: parse `Name[a, b]` as a subscript with a
  comma list and decide between type application and indexing during name
  resolution (D26); a receiver with both a function-valued field and a method of
  the same name is an ambiguity error (§5.3); operator overloads are visible
  only through the defining module's import (D28).
- [ ] **Layout-independent array operations.** Separate logical array
  operations from C runtime layout selection in
  [emit_c.sirius](src/emit_c.sirius): add layout-independent indexing, updates,
  construction and projection before changing storage, preserving the AoS
  fallback and managed-element copy/drop behavior while introducing SoA.
- [ ] **Ordinary indexing.** Parse it, and require a static bounds proof for
  `[i]` while retaining `[!i]` and `[?i]`. Start with literals and simple loop
  bounds (§7.1). Read-only slices `a[!i..j]` and `a[?i..j]` as borrowed views
  follow (D1, proposed); mutable slices are out of v1.
- [ ] **Enum identity.** Review it against empty-record unions (§6.3). Preserve
  the compact integer layout while investigating a unified logical sum-type
  representation, without accidentally changing constructor visibility or label
  identity.
- [ ] **Array-of-records RC granularity.** Settle it before separating logical
  array operations from layout (§7.2, D12; proposed: an inline aggregate of
  separately counted column buffers with no container count). Check that
  descriptor-driven copy/drop helpers extend to column sets, that equal column
  lengths are an enforced invariant, and that fieldless records get a synthetic
  length column. Proposed fallbacks (D12, D13):
  enums are a tag column; other unions and nested-array fields fall back per
  field to a column of tagged cells or managed handles.
- [ ] **Boxed recursive types.** Specify them before implementing (§6.6, D9). The
  compiler uses arena IDs, so this is not a bootstrap dependency; check that
  descriptor interning terminates on cyclic types.
  Proposed rule: box per strongly connected component, with the walk rooted at
  the SCC's canonically first type so layout never depends on the use site;
  recursion only through named declarations; no override annotation in v1.

Exit check: canonical descriptor tests distinguish nested and ranked arrays,
rank-one aliases share an ID, general member-call tests cover valid and invalid
resolution, and existing generated-program ARC/CoW and fixed-point checks pass.
Do not require all future scalar, callable or array kinds to execute at once.

### 8A. Physical storage reuse and bounded allocation (post-bootstrap, open)

Builds on verified ownership, scope drops and last-use transfers from 6A.
Logical values have static lifetimes, but their backing buffers can live longer;
slot reuse, escape analysis and regions address different costs, and neither a
region nor a local slot implies buffer uniqueness. Records, optionals and unions
stay inline, with no runtime reference counts, ownership flags or uniqueness
checks of their own; shared-buffer RC/CoW remains the fallback. Follow §8.2, and
leave the public region API and exact escape rules open (D21).

Scheduling: slot reuse shares 6A's liveness analysis and follows it directly
(frame size also sets per-call cost and stack use, and has been verified only at
the Linux default). Escape analysis and regions follow the array-model
workstream: fusion and dead-buffer reuse remove allocations rather than making
them cheaper, so decide on regions from residual allocation and peak-memory
measurements taken afterwards. Older text used "arena" for bump regions; pools
(`Pool[T]` with handles, §6.7) are a separate library type.

- [ ] **Slot reuse (experimental partial implementation).**
  `--reuse-slots` / `--compile-modules-reuse-slots` reuse compatible physical
  C cells using conservative intervals over verified MIR. Bounds include
  operands and definitions, consumed and conditionally cleared slots, CFG
  live-in/out (including borrow owners) and forward may-owned roots at block
  boundaries. All parameter stores interfere at the prologue. A deterministic
  interval coloring and replay check preserve logical MIR IDs. Sparse return
  cleanup releases only possibly occupied physical owning cells. Non-owning cells also
  reuse storage within disjoint compatible groups; they require no new analysis
  or cleanup. Native fixed points, direct interval fixtures and matching
  ARC/CoW counts pass. The first experiment reduces static owning cells and
  dynamic cleanup visits but adds compiler analysis time, so retain the dense
  layout as default. See [measurements](benchmarks/frames/README.md).
  Final verification now shares decoded flows with interval construction,
  interval bounds visit each slot at most twice at CFG boundaries, and coloring
  searches only compatible cells. Matched compiler output is byte-identical;
  reuse emission is faster but still costs more than dense emission.
  Borrowed-cell reuse reduces the matched compiler graph from 6,206 to 1,413
  borrowed cells and the largest C frame from 241,368 to 209,128 bytes,
  with unchanged owning/scalar layouts and no established speedup.
  Identity-loan propagation eliminates redundant `BorrowCopy` chains before
  liveness and slot allocation, reducing dense borrowed cells from 6,218 to
  1,543 on the matched 199-function graph. Canonical field paths eliminate
  another 81 borrowed cells on the later 202-function graph, with unchanged
  owning cells. Investigate remaining forward/backward fact costs, interval
  holes or per-block interference only if new measurements justify it.
  Native stack-write measurements and constrained-stack fixed points now
  corroborate the benefit. At 512 KiB Linux, optimized reused Clang/GCC and
  unoptimized reused GCC reproduce the current fixed point, while their dense
  counterparts fail at that limit; unoptimized reused Clang still fails at
  1 MiB. All eight builds pass at 4 MiB. See the current
  [promotion assessment](benchmarks/frames/README.md#slot-reuse-promotion-assessment)
  for the matched timing matrix. Exact physical roots and independent loan
  and slot occupancy have been audited on compiler workloads in earlier
  tasks; the [slot-analysis optimization](benchmarks/frames/README.md#slot-analysis-cost)
  substantially reduces but does not remove the incremental emission cost.
  Final matched Linux assessment passes on the optimized graph. Native Windows
  fixed points, stack-reserve and regression tests remain the promotion gate;
  use the [Windows runner instructions](benchmarks/frames/README.md#native-windows-gate).
  On promotion retain an explicit dense mode for differential emission and
  `--slot-audit`, update CLI and tooling policy selection, and regenerate the
  bootstrap. Do not spend further effort remeasuring Linux or speculative
  layout optimization without new evidence. If Windows is unavailable, proceed
  with another roadmap item instead of repeating the same promotion assessment.
- [ ] **Escape analysis** for backing allocations. Start with function-local
  temporaries of known size and lifetime, and propagate escape through returns,
  aggregate fields, collection elements and calls (including recursive calls and
  borrowed/consumed parameters). Treat unknown callees and unproven lifetimes as
  escaping, and track backing-storage aliases, not merely the slot holding a
  reference. Test direct and nested escapes, shared snapshots, loops and calls.
  Reporting-only first pass implemented in `src/escape.sirius` and exposed as
  `--escape-report`. It uses verified logical reads (including loan owners),
  conservative directed backing-flow edges across managed slots, mutations,
  return and separate borrowed/owning call exposure, and exact cyclic SCC
  membership. It merges definitions/fields and treats all calls as unproven;
  it does not prove bounded lifetimes or sizes, perform interprocedural
  summaries, or track clone allocations. Tests cover nested escapes, optional
  and union payloads, snapshots, loops, recursive calls and overwritten
  definitions under six policies. The new [site measurements](benchmarks/escape/README.md)
  attribute 5,295,236 of 5,700,055 compiler backing creations. Of 1,172,670
  restrictive shortlist executions (local, fixed extent, no update, noncyclic),
  1,171,020 are string literals. Experimental `--static-literals` now
  deduplicates immutable string constants using a separate C11 descriptor ABI
  (`SIRIUS_STATIC_STRINGS`) with a reserved sentinel, stable registered audit
  identities and no heap credits for static leaves. See
  [static literal measurements](benchmarks/static_literals/README.md).
  On the preceding measured compiler graph it eliminates 2,868,753 of 5,845,972 allocator
  calls exactly, without changing array/dictionary or CoW counters. Retain the
  original ABI as default pending promotion assessment. Reassess residual
  allocation sites before broadening escape precision or implementing regions.
  The remaining restrictive shortlist is just 1,654 array-site executions;
  computed strings account for 1,579,467 explicit residual creations.
  The [computed-string profile](benchmarks/computed_strings/README.md)
  identifies slicing as the largest residual source (944,084 of 1,579,467
  explicit computed-string creations). Parser keyword and punctuation
  comparisons now compare token byte spans directly; matched self-compilation
  removes 565,763 slice allocations with no other allocation, retain or CoW
  counter increases. The residual computed-string profile is 1,013,704
  explicit creations on that graph. The subsequent [semantic name comparison
  experiment](benchmarks/computed_strings/semantic-names.md) shares the parser's
  span comparison helper and rejects impossible collection type names by
  length before constructing comparison literals. On its matched graph it
  eliminates 236,367 slices and 216,766 literal allocations (heap ABI),
  without changing other computed-string operations, retain, or CoW counters.
  The subsequent [packed byte escape experiment](benchmarks/computed_strings/byte-escapes.md)
  replaces per-byte integer formatting and concatenation with a single slice
  of a compilation-local 1 KiB escape table. On its matched graph it removes
  83,369 heap allocator calls (55,585 with static pooling), without extra
  retains, reallocation or CoW operations. Peak live buffers increase by one;
  the small timing improvement is within run-to-run variation. There are
  722,479 remaining explicit computed-string creations, dominated by C
  emission. The subsequent [slot-name caching experiments](benchmarks/computed_strings/slot-name-experiments/README.md)
  eliminated up to 153,325 allocator calls on matched reused output, but
  increased retain/bookkeeping costs and showed no consistent timing benefit.
  All three source variants were reverted; the benchmark now compares dense
  and reused output requests from identical hosts. The subsequent
  [control-flow fragment experiment](benchmarks/computed_strings/label-assembly/README.md)
  combines adjacent fallthrough and label text without changing emitted C.
  It eliminates 157,439 heap allocator calls (78,574 with pooling) and 167
  reallocations on both matched layouts, without added retains or CoW.
  Dense heap peak live buffers fall 17.9%; isolated timing improves the
  default heap/dense median by 7.2%, but other medians regress 1.1–4.4%.
  Retain the focused change; monitor the mixed performance result. The
  subsequent [direct integer formatter](benchmarks/computed_strings/integer-format/README.md)
  replaces `snprintf` in `s_string_from_i64` with backwards decimal conversion
  using an unsigned magnitude (including INT64_MIN). Both ABIs preserve exact
  bytes and ownership counters. Direct construction/release microbenchmarks
  improve 55.5–61.9% for small integers and 38.9–41.8% for wide integers on
  Clang/GCC; whole-compiler timings remain mixed, with roughly 2% improvement
  in the default configuration. Retain the focused change. Avoid another
  managed-string cache without an independently measured benefit. The
  [requested byte profile](benchmarks/memory/README.md) now measures backing
  allocation/reallocation volume and simultaneous live bytes. Dense self-
  compilation peaks at 31.87 MiB (heap literals); 85.2% is generic array data
  and 14.0% is specialized i64 arrays. Pooling reduces fresh request volume
  by 43.87 MiB but not the peak. Generic array data has up to 8.50 MiB of
  unused logical capacity and accounts for 77.8% of reallocation request
  volume. Next attribute array capacity, peak storage and growth to actual
  allocation sites/element types; measure targeted changes, rather than
  blindly reducing growth factors or introducing regions. The intervening
  [empty-array experiments](benchmarks/memory/empty-arrays.md) use a shared
  immortal i64 empty header and/or defer generic dummy payload allocation.
  On matched dense self-compilation, both eliminate 826,826 fresh allocation
  calls and 43,163 realloc requests; i64 retains and empty clones fall but
  copied element counts are unchanged. Peak live requested bytes fall by
  only about 0.24 MiB. Both flags remain opt-in pending promotion assessment;
  generic empty headers still carry element metadata. Do not equate this
  churn reduction with a solution to the large generic array payload peak.
  Lazy payload allocation is the primary experiment; the immortal i64 header
  is an independent comparison, not a prerequisite. The subsequent
  [generic array site profile](benchmarks/memory/array-sites.md) attributes
  payload bytes, growth and CoW clones to constructor lineages. Of 42,956
  initially empty generic objects (including clones and runtime constructors),
  21,025 never grow; lazy allocation removes 42,955 dummy payload requests
  but only 2,560 peak payload bytes. Five sites account for 99.05% of the
  simultaneous 27.58 MiB generic payload peak: decoded Flow, three generations
  of Instruction arrays and lower-function two-i64 records. Inspect whole-
  module snapshot lifetime. The [flow lifetime experiment](benchmarks/memory/mir-lifetimes.md)
  now releases each decoded Flow row after its borrow rewrite, after the
  module-wide convention fixed point. On the matched preceding graph,
  peak requested heap falls by 3.63 MiB (11.4%) with either eager or lazy
  generic payload allocation; copy/resize volume is unchanged. The shared
  local empty row adds one header and 291 retains. Next investigate safe
  release of superseded raw/elaborated instruction bodies;
  independently investigate exact-size construction for decode_body, which
  knows its instruction count and accounts for 61.3 MB of resize-in requests.
  Attribute CoW to mutation sites before trying to reduce parser/Flow clones.
  Do not couple these experiments to generic header sentinels, or infer a
  speedup from lazy allocation counts alone.
  In the preceding pooling experiment, the
  pooled compiler was 9.7%/12.3% faster for identical ordinary output with
  Clang 17/GCC 14.2 `-O2`, but RSS is essentially unchanged. Separately assess
  the extra heap descriptor word, sentinel checks, binary size and native
  Windows compatibility before default promotion. Do not infer region
  lifetime guarantees from static strings.
  Escaping or unproven buffers remain on the heap; even the shortlist is not
  an allocation-policy proof.
- [ ] **Region workloads first.** Add reproducible workloads before changing the
  runtime: short-lived numerical arrays, string assembly, nested managed
  temporaries, scratch allocations in loops, returned collections and a compiler
  workload. Initial scratch and existing accumulation workloads plus the
  compiler fixed point are now covered by [site execution measurements](benchmarks/escape/README.md),
  including exact ARC/CoW/allocator counters and peak live buffer counts.
  The [byte profile](benchmarks/memory/README.md) adds peak live requested
  heap bytes, allocation volume and logical collection capacity. Scratch
  stays below 200 live bytes even at 16,384 iterations; shared dictionary
  accumulation requests over 11 GiB cumulatively due to repeated CoW, not
  unbounded live heap. Before any region experiment, measure reserved region
  bytes (including unused space), RSS and uninstrumented elapsed time;
  per-object lifetime attribution is still open. Distinguish fewer allocator calls from
  fewer copied elements or less retained memory, and keep the accumulation
  benchmarks and snapshot controls as regression checks.
- [ ] **Region versus heap buffers.** Decide how to tell them apart before
  allocating any: a flag or sentinel checked on `release` (measure its cost on
  the ordinary hot path), or static elision of retain/release for proven
  nonescaping buffers. A region buffer cannot grow in place, so initial
  candidates are temporaries of known or bounded size; growth would otherwise
  need the implicit heap promotion this milestone avoids. Proposed (D5, D21): one
  immortal, non-owned sentinel in the RC header serves region buffers, static
  literals and frozen `Shared[T]` contents, so one check on release covers all
  three; measure that check once.
- [ ] **Automatic frame allocation** for proven nonescaping backing buffers,
  initially simple unmanaged-element temporaries. Use a bounded/chunked region
  rather than placing arbitrary-sized buffers on the C stack; keep normal heap
  allocation for escaping or unproven buffers; avoid implicit heap promotion
  and caller-region ABI changes at first; preserve value semantics for aliases
  inside a region. Extend to managed elements only once deterministic
  destruction of outgoing managed references is established: bulk reclamation
  does not substitute for dropping children, and arena storage must never reach
  ordinary heap deallocation.
- [ ] **Scratch regions** that reset at a block or loop-iteration boundary.
  Prove that no live value or borrow (including through nested aggregates and
  callees) can refer to reclaimed storage; run required drops before reset and
  handle all control-flow exits. Test long loops for bounded peak reserved
  memory (not just fewer allocation calls), nested regions, and heap-backed
  values referenced from the region, and fall back to the heap or a longer
  proven lifetime when a reset is unsafe. Block-boundary reset needs the
  scope-exit drops of 6A; today drops happen at overwrite or function exit.
- [ ] **Explicit region APIs**, only after the automatic experiments clarify the
  need. Specify region scoping, escape handling (proposed: a copy into the
  enclosing allocator with a certain-copy diagnostic, §8.2, not a type error),
  parameter conventions, nested regions and allocation-failure behavior in the
  language design before exposing syntax. Do not settle D21 by implementing a
  provisional syntax as if it were final. The design proposes not exposing
  regions in v1.

Exit check: every retained experiment preserves native semantics, ARC balance,
CoW snapshots and the self-compilation fixed point. Compare against the same
workloads and toolchain, and report stack, heap and region memory separately.
Revert experiments that do not improve their intended workload or that cause
unacceptable peak-memory regressions. None of these tasks requires runtime
record tracking.

## Working rules

- Keep focused valid/invalid fixtures and native C checks per milestone, and add
  ARC/CoW tests with each managed type rather than deferring ownership to the
  end.
- Shared features can use the original compiler as a reference; interpolation
  and other rewrite-only behavior need independent expectations from the design.
  Keep the independent rewrite seed reproducible; the original compiler is no longer a bootstrap prerequisite.
- Use the current arena IDs, dictionary lookup and bitset facts where suitable.
  Separate semantic checking, lowering and ownership elaboration as types grow,
  but avoid speculative frameworks and storage rewrites.
- Use targeted profiling to select optimization work. Compare the same source
  graph, toolchain and emission options; attribute clone counts and copied
  bytes to actual sites, record ARC/CoW and memory, and measure time without
  concurrent builds. Fewer ownership operations alone do not establish a
  speedup. Record regressions and revert unsuccessful experiments. After P0,
  defer nonblocking performance work until correctness and independent bootstrap
  are complete unless new evidence establishes a blocker.
- Compatibility with the original compiler is **not** a language goal: restore
  only features that serve the authoritative design. Floating-point computing,
  broader collections, first-class functions, portable packages, optimization
  passes, MIR interpretation and parallel execution do not block
  self-compilation unless the active source graph needs them.

## After independent self-compilation

These are design-conformance workstreams, not an exhaustive backlog or fixed
order. Validate behavior first, then improve representation and costs, and
preserve the self-compilation fixed point throughout.

- **Core semantics (§4–6, §9, §11):** audit tab indentation and continuation,
  record literals/spread/delete, computed constructor fields, named
  destructuring, methods, guaranteed self-tail recursion, numeric conversions,
  full union coercion (including record fields), pattern binder ordering, and
  source re-exports and compile-time module constants. Extend `str` to all types
  and implement the UTF-8 invariants. Multiple assignment (D8), recursive types (D9),
  refutable `let ... else` bindings and nested patterns (D4, D14) and generic
  syntax (D26) have proposals in the design but are not accepted. `else` match
  arms, `match` on optionals and single-alternative unions as newtypes (D14) are
  proposed and can follow acceptance.
- **Deterministic collections and numerics (§6.1, §6.5, §7.6, §10):** add
  integer widths, `f32`/`f64`, exact decimal parsing and strict explicit
  conversions once scalar descriptors support them, preserving wrapping and
  traps; no implicit promotions and no `-ffast-math`. Checked and
  saturating arithmetic are named functions (`checked_add -> Optional[i64]`,
  `saturating_add`), not operators (D18, proposed). Disable implicit
  floating-point contraction (`-ffp-contract=off` or equivalent) when floating
  point is introduced; only explicit FMA may fuse. Implement structural hashing
  and key equivalence (NaNs, signed zeros) with fixed-seed, insertion-ordered
  dictionaries; revisit nested dictionary equality against the design rather
  than extending it by precedent; grow library collections over safe buffer
  primitives.
- **IR and execution (§13, D29):** build on the ownership MIR from 6A, and
  separate checked HIR and lowering further where justified. The reference
  interpreter executes unoptimized MIR and serves as the semantic oracle;
  compile-time evaluation is pure by default with effects behind an
  explicit opt-in, and staging syntax stays open (D28). Portable MIR and
  mixed execution are later requirements, with no commitment to preserve old
  opcodes or ABI.
- **Array model and functional operations (§5.5, §7):** static rank with
  dynamic shape, array projections and default SoA for records, built on
  milestone 8: flat primitive record columns first, then column projection and
  CoW, then nested columns and gathering of escaped elements. Each column is a
  separately counted CoW buffer (proposed, §7.2). Keep the AoS fallback, and
  defer segment flattening, complex union layouts and general strided views
  until justified. Add function references, scoped (capture-by-value,
  non-escaping) closures and inferred callback purity, where every `Fn` is pure
  (§5.5, D2 proposed), together with the functional array operations, then
  broadcasting and library numerics. Establish correct unfused behavior before
  fusion, SIMD or parallel lowering. Parallel lowering starts with flat (RC-free)
  element, result and captured-value types, and managed element types run sequentially with a
  diagnostic (§8.1, D5; proposed). Fixed-shape reduction trees and explicit FMA
  preserve deterministic results; the design proposes 8 virtual lanes and per-function
  `@fast` (D16, D17).
- **Memory and diagnostics (§8):** extend 6A with more precise uniqueness
  analysis, buffer reuse and copy tracing. The CoW fallback must stay correct
  without analysis, with copy warnings and opt-in strictness as the target. Slot
  reuse, escape analysis and frame/scratch regions follow 8A; handles and pools,
  frozen `Shared[T]`, auto-boxing and layout annotations need their own
  design/validation where unresolved. Proposed: stale handles panic under
  `pool[!h]` and give an `Optional` under `pool[?h]` (D20); copy warnings fire
  for dynamically sized certain copies inside loops and above a per-package
  threshold elsewhere (D19).
- **Tooling and interfaces (§11–13):** carry layout and ownership conventions
  across module interfaces, establish portable artifact formats and FFI rules
  after D29–D33 are resolved, and add benchmarks/dogfooding. Proposals to
  validate first: two-level interface fingerprints (D31), C as the only backend
  until M2/M3 with the interpreter as the fast-iteration path (D30), and an FFI
  limited to scalars, `@layout(aos)` records and borrowed `Array[scalar]`
  (D33). Use source-level
  conformance tests instead of binary compatibility with the original compiler.

Do not add dynamic `Any`, user-facing reflection, a tracing GC, general pointer
semantics, GPU support or v1 escaping closures. Treat the proposals recorded for D1–D33 in the
design as proposals until they are explicitly accepted there; do not silently
settle them in an implementation checklist.

Current regression command: `python tools/test_all.py --group rewrite`.
