# Sirius — Language Implementation

The active compiler is self-hosted in Sirius and emits C11. Source and tests establish current behavior; [LANGUAGE_DESIGN.md](../LANGUAGE_DESIGN.md) defines intended semantics. This document collects compiler algorithms, representation choices, ownership and optimization details. The [supported subset](LANGUAGE_SUBSET.md) is the user-facing reference, [tooling](TOOLING.md) covers commands, and [runtime contracts](../runtime/README.md) specify the C ABI. [TODO.md](../TODO.md) tracks pending work. [Benchmark protocols](../benchmarks/README.md) describe how to obtain fresh evidence. See [specialization and result inference](generics.md) for the semantic pipeline.

## Architecture and status

`lexer.sirius` → `parser.sirius` → `semantic.sirius` → `lower.sirius` → `mir_pipeline.sirius` → `emit_c.sirius`. `modules.sirius` links acyclic source graphs; `escape.sirius` supplies optional backing-allocation reports. All are in `src/`. The compiler verifies typed per-function MIR and produces native C. The independent C seed is in `bootstrap/compiler.c`. The removed compiler's interpreter and portable artifacts are not supported by this compiler. A partial MIR interpreter for scalar, string, named function, enum, optional, union and recursively nested record/array/dictionary values lives in `mir_interpret.sirius`.

The MIR implementation uses acyclic, explicit module imports. `types.sirius`
contains canonical types, interning and type validation; `ir.sirius` contains
logical instructions, function/module records and shared instruction helpers.
The remaining modules separate the following responsibilities:

| Modules (`src/`) | Responsibility |
| --- | --- |
| `mir_flow`, `mir_cfg` | Packed instruction effects, control-flow boundaries and liveness |
| `mir_ownership_analysis`, `mir_ownership` | Shared loan/lifetime proofs; ownership demand, ARC elaboration, borrowing, transfers and drops |
| `mir_verify`, `mir_layout` | Mandatory verification, verified cleanup and physical slot intervals; share one decoded body and CFG partition |
| `mir_rewrite` | Instruction/slot/target remapping and unreachable-code pruning |
| `mir_kernel`, `mir_regions`, `mir_callbacks` | Numerical DAG planning, outlining and callback specialization |
| `mir_columns`, `mir_ranges` | Mandatory aggregate extent checks; sparse range/storage proofs for emission |
| `mir_audit` | Independent logical loan and slot audit plans |
| `mir_pipeline` | Ordered orchestration of the existing verification and transformation passes |
| `mir_interpret` | Execution of prepared scalar/string/function/enum/optional/union/record/array/dictionary MIR, without C emission |

Ownership proof helpers do not depend on the transformations. Backend-facing
proofs do not depend on C emission. Exported helpers used across these modules
are compiler-internal interfaces, not source-language APIs.

Records, optionals and union payloads are inline values; ARC tracks managed backing buffers, not individual records. Ordinary arrays use specialized i64 or generic AoS storage. Explicit `SoA[T]` supports independently counted ordinary columns with managed and composite field values and zero-copy first-class projections and whole-column replacement; ranked arrays, general cross-block fusion and general interpretation are targets. Straight-line homogeneous integer and strict floating-array expressions have bounded DAG fusion, including verified single-block regions outlined into ordinary MIR helpers. Ordinary emission uses verified borrowing, last-use transfers and drops with dense physical cells. Scope-only, conservative, reuse and combined policies remain differential or experimental modes.

## Current optimization overview

- **Allocation and lifetime:** parser/semantic span comparisons avoid materialized token strings; packed octal escapes and merged fallthrough/label fragments reduce C-emission temporaries; direct signed-decimal formatting avoids `snprintf`. After the borrow-convention fixed point, each decoded flow row is released after rewriting its function, sharing one local empty row. Cross-function validation and transfer eligibility use body-free call signatures; ownership passes progressively replace function rows in an owned module, preserving caller snapshots through CoW.
- **Physical slot reuse:** independent occupancy and loan checks support the opt-in allocator. Linux stack measurements favor reuse, but Windows validation remains outstanding; combined lexical cleanup is a separate policy. [frames benchmark protocol](../benchmarks/frames/README.md).
- **Backing allocation:** static literal pooling uses an opt-in string ABI. Lazy generic-array payload allocation (`SIRIUS_LAZY_EMPTY_ARRAY_DATA`) retains typed headers and defers storage until first append; specialized i64 arrays already defer empty payloads. The immortal i64 empty-header sentinel (`SIRIUS_EMPTY_I64_SENTINEL`) is an independent comparison. Both runtime flags are off by default.
- **Measurements:** opt-in byte profiling distinguishes requested live bytes, capacity, cumulative allocation/resize requests and allocator-independent object counts. Site attribution follows generic array constructor lineages through growth and CoW.

The detailed sections below document the current mechanisms and their limits; the representation and backend section distinguishes implemented mechanisms from proposals.

## Native logical loan auditing (experimental)

`--loan-audit` requests a `LoanAuditPlan` from final verified MIR before native
emission. `mir_audit.sirius` records direct borrowed reads, logical writes/consumes,
projection origins, borrowed call positions, successors and lexical edge
exits; `emit_c.sirius` maps physical cell generations independently of the
logical loan and scope IDs. The audit checks expected source projections and
caller-origin snapshots against actual copied references, with no added
ownership credits. Union projection origins record the tag-to-field mapping;
audit emission independently selects the active payload before scanning it. Ordinary emission does not construct the plan or emit
these checks. See [runtime contracts](../runtime/README.md#experimental-mir-driven-loan-audit)
for dynamic checks, fault coverage and the remaining independence gaps.

## Independent physical occupancy checking (experimental)

`--slot-audit` emits a **dense** sparse-cleanup reference with comments for
logical slot IDs, parameter count, final decoded MIR reads (including implicit
loan owners), destinations, consumes and CFG edges, plus the cleanup plan's
initialization, elided clear and return-root choices. It is supported for the
default/early-drops and combined-drops policies, not for reused, scope-only or
conservative emission. Removing the comments reproduces ordinary dense C.
Ordinary builds do not construct the audit plan or emit its metadata.

`tools/check_rewrite_slot_occupancy.py` compares that reference with ordinary
C emitted under the corresponding reuse policy. It recovers the mapping from
ordered storage occurrences in parameter assignments and prepared instruction
bodies. All occurrences of each logical slot must name one declared compatible
cell; the remaining C text must match. This compares operand order and repeated
occurrences, not just sets. The reference's mapping must be one-to-one and cover
its declared cells. The candidate's allocator intervals and mapping are not
exported or consulted. The ordinary candidate declarations determine which
cells really start zeroed; the ARC-only frame setup is excluded.

An independent forward worklist merges *possible occupants* at basic-block
entries, with distinct states for uninitialized storage, initialized empty
storage and each logical ID. Every read must see the required ID on all
incoming paths. Distinct simultaneous logical effects must not alias; owner
writes must not discard a different owned value, even if it is never read
again. The checker models consumes, empty-clear elision, conditional releases
and return cleanup, and revisits loop headers after a backedge changes their
state. It is conservative at joins and not a path-feasibility solver.

This is independent of interval construction and coloring, not of the entire
compiler: it trusts decoded logical effects and the dense C reference and
cleanup choices, compares native text rather than interpreting arbitrary C,
and does not validate helper internals or detect a common-mode emission bug.
It checks ordinary frame occupancy, not heap identities or lexical lifetime
semantics independently. Retain the runtime ARC and loan audits and MSan as
complementary checks. See [tooling](TOOLING.md#ordinary-emission-checks).

## Static string literal pool (experimental)

`--static-literals` requests a module-wide literal pool during native emission,
after verified logical MIR preparation. `emit_c.sirius` visits `StringConstant`
instructions in deterministic function/instruction order; a byte-string
`Dict[string, i64]` deduplicates values and assigns first-occurrence IDs.
The pool is emitted before function bodies. Each constant produces an address
of a real static `S_String` descriptor with explicit byte length and octal
C literal data, rather than a call to `s_string_from_bytes`. This preserves
binary text and is independent of slot coloring and early/scope drops. No
ownership MIR operations, cleanup rules or borrow conventions change. The
ordinary ABI and non-pooled emission remain the defaults.

Static storage requires the experimental descriptor ABI (`SIRIUS_STATIC_STRINGS`
in both C translation units), not C extensions that initialize flexible-array
members or alias incompatible struct types. An optional literal-pool register
call precedes the entry function and makes the runtime audit ledger aware of
immortal leaf identities. See [runtime contracts](../runtime/README.md#experimental-static-string-abi).
Static emission composes with the loan and dense slot audits. The escape
report describes heap constructor sites, so it is deliberately not combined
with static emission; the [static literal benchmark](../benchmarks/static_literals/README.md)
measures heap site executions and reconciles the actual eliminated allocations
against the pooled runtime profile instead. Allocation semantics of computed
strings and collections are unchanged.

## Backing allocation report (experimental)

`--escape-report` requests a reporting-only analysis from `escape.sirius` on
final verified logical MIR, using the same decoded logical read facts as the
slot audit (including transitive loan owners), directly from packed MIR flow
operands rather than re-materializing audit-only read/consume arrays. It does
not participate in optimization or correctness. Each managed slot is a conservative carrier of
backing identities, including the children of inline records, optionals and
unions. Managed input-to-result edges model copies, moves, construction,
projection, updates and possible call-result aliases. In-place updates also
flow new children into the receiver. Fresh string results, fresh dictionaries,
arguments and file reads do not share their input backing; fresh arrays can
still retain managed elements. Clears and overwrites do not kill edges.

Exposure flags propagate backwards along these edges until stable. A reverse
adjacency worklist propagates newly acquired bits to predecessor identities;
its processing is bounded by the four monotone flag bits, rather than by
repeated passes over every edge. If no allocation site is reportable, the
function still passes decoded MIR validation but skips SCC and exposure
construction and emits only the function header. The flags
are a bitmask: 1 = possible return, 2 = borrowed call, 4 = owning call,
8 = receiver update. A call flag is unproven exposure, not a confirmed escape;
all direct calls are treated conservatively, including recursive calls. A
separate iterative Tarjan SCC calculation on the logical CFG marks allocation
sites that can execute repeatedly within a frame. It visits both successors
directly without constructing reversed adjacency arrays, and uses explicit
DFS/component stacks rather than C recursion. Singleton components count only
when they have a self-edge; backwards cleanup trampolines alone do not mark a
cycle.

The comments preceding each generated function are `S_ESCAPE_FUNCTION id name`
and `S_ESCAPE_SITE id pc kind extent flags cyclic`. Each explicit fresh
primary allocation is classified as a literal/computed string, specialized
i64 array, generic array with managed or trivial elements, or dictionary.
Dynamic reserved-array sites are classified by integer or generic ABI. Extent is literal string payload bytes or initial array element count; -1 is
unknown/flexible (including computed strings and dictionaries). CoW clones,
allocator-internal allocations and conditional/multi-object helpers such as
`read_text` and `arguments` are not site-attributed. The analysis is
flow-insensitive, field-insensitive and intraprocedural; even flag-free sites
are not proven safe for a region, and cyclic membership does not establish a
loop bound. It trusts verified MIR effects and runtime contracts. No runtime
or physical slot representation changes are made. Stripping the comments
reproduces ordinary C in all ownership policies.

## Parser token comparisons

`lexer.sirius` records source byte spans rather than allocated token text.
The parser uses `span_matches` for keyword and punctuation comparisons,
checking length and bytes against the original source. Both current-token
and lookahead comparisons use the same helper. Tokens remapped by interpolation
continue to refer to source byte offsets. The parser materializes strings
where it needs actual text (such as the operator value reused in expression
parsing). This does not introduce a substring view, new language operation,
long-lived token text cache or change to runtime string ownership.

## Structural record literals

The parser represents explicit named fields using the ordinary reversed argument
chain, with each argument carrying its field-name token. Semantic checking
infers field types, propagates known record contexts and interns the schema
through `Types.intern_record`. The existing constructor metadata preserves source
field order; lowering maps those arguments into canonical lexicographic order
and emits `MakeRecord`. Literals use the same fresh-container transfers,
verification and typed ownership helpers as named constructors. They do not
introduce a nominal type, constructor label or runtime type descriptor.

## Typed C ownership helpers

The C emitter uses `ownership_helper` as the common retain/release helper-name
mapping for value expressions and record-field traversal. Union payloads and
non-consuming record construction use the same expression helpers. Trivial
scalar fields need no calls; inline aggregates keep typed helpers that retain
or release their managed children in field order. The retain operation returns
the unchanged value; a record helper may discard that result. Ownership
transfers and replacement stores are separate operations and preserve their
existing evaluation and cleanup order.

## Default ownership optimization

Native compilation runs ownership elaboration, inferred borrowing, identity-loan
propagation, canonical record-field paths, scalar projection scheduling,
then backward liveness, last-use drops and transfers by default. The emitter verifies raw,
elaborated and transformed MIR. The same pipeline runs for single-file and
linked-module compilation, and in the `Emit.emit` and `Emit.compile` APIs.
The old `--early-drops` and `--compile-modules-early-drops` flags remain aliases
for the default. For differential testing and profiling, explicitly select
`--conservative-ownership input.sirius output.c` or
`--compile-modules-conservative-ownership source-root Entry output.c`.
This bypasses borrow inference and last-use optimization but retains verified ownership elaboration,
local receiver takes, overwrite cleanup and frame cleanup.
A dead-source `DupInit` and its planned source `Drop` become one `MoveInit`;
inline aggregates transfer their children, not reference-counted wrappers.
A direct `Call` can transfer dead managed arguments to consuming parameters,
eliminating their caller credits and planned drops. `Call`, `MakeRecord` and
`MakeArray` share `OperandOwnership` metadata: `NoTransfer` or
`TransferPositions` with a nonempty list of direct operand positions. A dead
repeated owned slot can transfer once; other occurrences retain it before the
source is cleared. Live slots and slots also passed to borrowed parameters
are not transferred. The verifier checks consumption and definite availability,
including loop backedges.
Dead owned operands can also transfer directly into inline records, present
optionals and tagged unions (`MakeRecord` with transfer positions;
`MakeOptional` and `MakeUnion` with `take_input = true`).
Record construction can mix taken and retained fields; adjacent explicit drops
of fresh constructor arguments are absorbed only within the same basic block.
`ReadField`, `OptionalUnwrap`, `UnionField` and `UnionFields` with
`take_input = true` consume a dead aggregate and transfer a managed child, releasing its remaining
managed siblings. Borrowed slots, live snapshots and implicit
loan-owner dependencies cannot be taken. Other slot-based transfer variants
remain conservative about repeated inputs. Presence and tag checks are unchanged.
A final verified C-emission plan can group consecutive `ReadField` instructions
of the same owned inline record (including physical SoA records) when they
select distinct fields in one basic block and the last read consumes the root.
A borrowed root, side entry, repeated selector within the group or
intervening instruction prevents grouping across that boundary. The final
verified consume invalidates any loan used across it, including transitive
loans. The uninterrupted preceding projections cannot define or observe a
loan, so a dead earlier loan or a new loan after reconstruction does not
prevent the group. Earlier managed fields move directly
into their destination slots and their physical source fields are zeroed.
The final read releases only unextracted managed siblings and clears the root.
This preserves one credit per field even when fields alias the same buffer.
The logical MIR stays unchanged: the transient physical holes cannot be read
except through the other proven distinct projections, and root scanners see
only the remaining credits. The loan-audit plan independently derives the
same CFG proof to account for early physical writes to reused owner cells.
`SIRIUS_FIELD_RETAIN_REFERENCE` restores ordinary retain-based projection and
single-field consumption on the identical generated C; the conservative audit
invalidation remains safe on both paths.
`ArrayAppendTake` consumes the receiver and optionally moves the appended element;
`DictInsertTake` consumes the receiver and identifies any taken key/value by
operand position. Live or borrowed operands still use copy callbacks. A dead
repeated key/value slot can be transferred once (prefer the value position).
Equal-key overwrites dispose of an unused taken key; shared containers still
clone their existing contents.
`MakeArray` transfers selected element positions into an array literal;
`ArraySet` with `take_item = true` transfers the replacement element while
preserving receiver ownership. `FieldUpdate` optionally transfers appended or replacement elements, or selected
dictionary entries in an inline record-field path using the same position
metadata as `DictInsertTake`. Its receiver remains owned. These use the same CoW
fallback and exclude live or borrowed credits and duplicate consumption.
`ArrayRead`, `ArrayGet`, `DictRead` and `DictGet` share their copy/consume
forms through a boolean `take_input` flag. When true, they consume a dead
owned receiver whose result contains managed children. Ordinary lowering uses
false; last-use promotion sets the flag after verification. Unique buffers
transfer the selected value and release the remaining elements; shared buffers
retain the result and release only the receiver credit. Optional misses consume
the receiver without creating a payload. Keys remain borrowed during lookup.
`SetField` with `take_input = true` transfers a dead owned replacement into an
inline record field, releasing the old field and clearing the source while
keeping the receiver owned. Live or borrowed replacements use
`take_input = false`. `OptionalDefaultTake`
transfers a managed payload on the present edge of a lazy optional default
and consumes the source on both edges. If the absent edge still needs the
source, the private fallthrough path reconstructs a known-empty optional,
provided that restoration cannot invalidate a loan. A source live on the
present edge or borrowed still uses `OptionalDefault`. `RewrapValue` with
`take_input = true` consumes a dead owned source of a structural conversion. Inline payloads
move recursively; unique source collections transfer every stored credit
and free the old storage without dropping moved entries. Shared sources
copy their children before releasing the receiver credit. Both ownership modes
transfer freshly converted values into the destination without a second retain.
No partial-ownership state or aggregate wrapper count is needed.
The transfer families share the same unique-operand and last-use eligibility
checks, including transitive owner reads. Last-use and edge drops share an
owned-slot mask; collecting fallthrough drops visits the existing inputs and
then the destination without copying their operand array. Slot-list remapping,
construction values and dictionary insertion emission also share helpers.
The remaining explicit `Take` variants distinguish consuming receivers or branch-sensitive operations; per-operand transfer metadata is shared where applicable.
Managed parameter conventions are inferred across the linked call graph, starting
recursive groups borrowed (except explicit-transfer and kernel ownership seeds)
and propagating ownership demand to a fixed point. A dependency-driven worklist
initially visits every function; growing a callee convention schedules its direct
callers, including recursive self-edges. Pending visits are deduplicated. Local
demand is recomputed even when the caller ABI does not change. This preserves
the previous monotone demand rules and independent verification without
retaining additional decoded body generations.
Results remain owned. `BorrowCopy`, `BorrowField`, `BorrowPath` and the
`ProjectionBorrow` mode of `UnionField` / `UnionFields` create explicit
non-owning slots with owner dependencies; nested uses keep transitive owners live.
Union loans preserve the checked tag and each alternative’s physical field
index. They copy the inline representation without retaining its managed
children. Copy and Take remain available for owned snapshots and consuming
projections; a loan cannot be converted into a consuming projection.
Local loans require a single static definition and a stable owner throughout
the CFG region connecting that definition to all uses, including transitive
uses. Both slots must remain within their lexical lifetimes. Branches without
a later use do not constrain the loan; a loop may refresh it by reexecuting
its definition. Invalidated or unproven snapshots retain ownership. The
verifier checks the loan region and rejects consumption,
mutation and cleanup of borrowed cells. C emission uses separate non-owning
cells, without entry zeroing or exit cleanup. No runtime record reference
count or borrow flag is introduced. Explicit MIR conventions are preserved.
Stability checks use physical-PC intervals within basic blocks. Exact block
lexical extrema prove containment of any subinterval; monotone blocks can
also use endpoints. Other partial intervals scan the actual source points,
because transformations can reorder them. Sorted owner-change histories
include definitions, consumes and in-place writes; a lower-bound search
checks each closed PC interval. A backwards walk checks each block prefix
incrementally and expands its incoming edges once. The defining block's
prefix and suffix are separate: encountering the definition stops that path,
even on a loop backedge. Independent final verification and native audits
remain required.
Before last-use analysis, verified `BorrowCopy` chains are propagated to their
nearest surviving same-value representative (owned slot, borrowed parameter or
field projection). Eliminated slots become `NO_TYPE` and their definitions
become `Nop`; lexical coordinates and CFG edges remain unchanged. The pass
rebuilds affected decoded inputs and transitive owner dependencies, preserving
explicit operand multiplicity for transfers. A second pass flattens nested
record projections into `BorrowPath(dst, root, path)`, discarding intermediate
loans only if they have no independent reads. The root is an owned slot,
a borrowed parameter or a union payload loan; paths contain only canonical
record field indices and never cross a union tag selection.
Single-tag `UnionField` and grouped `UnionFields` can also infer non-owning
payload projections when the stable owner and lifetime proof succeeds. Their
ordinary C emission retains the tag guard or grouped selector and mismatch
trap; consuming projections remain transfers rather than loans. Independent
MIR-driven native provenance and ordinary-C operand/selector checks cover both
forms. Whole-compiler ARC/loan self-compilation was validated under default
and combined-reuse emission with nonzero coverage of each form, clean audits
and byte-identical ordinary C. The `tests/test_rewrite_loan_mir.py`
`--full-only default` and `--full-only combined-reuse` invocations repeat
these checks without changing the audit sampling intervals.
Owned snapshots remain boundaries; root mutations conservatively invalidate
all paths. Final MIR verification independently validates the field types,
ownership and lifetimes.
Scalar projection scheduling moves a non-consuming scalar `ReadField` before
an earlier owned managed field projection of the same stable record. A bounded
basic-block scan rejects intervening writes, consumption, mutation, destination
reads and jumps. The source must be owned; existing loan-owner dependencies
still constrain last-use transfer. The pass reuses decoded flows and block
boundaries, moving only pure scalar reads (not calls or checks). Scalar lexical
ranges can start earlier to cover the new instruction point; no managed
lifetime is extended.
Parser branch and scope fixups now use direct indexed `FieldReplace` updates
instead of manually detaching and reinstalling their arrays. Interpolation
reads the source through its current state, avoiding a long-lived loan of
an earlier arena owner. Expression parsing records the constructor kind
before advancing. Semantic resolution still updates a separate local arena
and preserves the original parsed snapshot for specialization and errors.
Name-based primary parsing commits unambiguous two-part qualified calls and
three-part imported type-member calls before recursively parsing arguments,
so the old arena is not retained for speculative fallback. Three-part field
chains and ambiguous built-in postfix method names retain the earlier
fallback behavior, including successful imported-member precedence. Malformed
committed calls report their specific syntax error instead of retrying an
unsupported postfix method. Local-expression (256 blocks) and imported-member
(128 blocks) parser regressions check that these paths avoid CoW copies.
To resolve ambiguous qualified names, parser state maintains an index of
receiver-binding node IDs in active lexical scopes (parameters, ordinary
bindings, loop and match binders). New bindings append, leaving a scope
truncates the active prefix, and the scratch index is cleared before a parsed
module is returned. Receiver lookup compares token spans through the index
instead of searching the full node arena; the parsed AST and public scope
representation are unchanged. Matched optimized self-compilation against a
scope-aware unindexed reference emitted identical C and showed a lower median
execution time, at the cost of modestly higher peak RSS on the measured host.
The parser-state regression exercises nested scope exits, imported aliases,
ambiguous methods and error paths; this internal index does not change name
resolution or emitted code.

The decoder establishes operands, successors, ownership effects and exact type
expectations in one exhaustive instruction dispatch, using packed slot lists
for fixed operands. A shared validation tail checks bounds/type compatibility,
lexical activity, transfer metadata and implicit owner reads. The legacy
storage-inferred Program API still records operand type expectations, whereas
typed MIR validates exact canonical IDs without materializing those lists.
The verification of elaborated MIR shares decoded flow facts with liveness.
Loan verification and last-use analysis use the same basic-block partition:
borrow canonicalization preserves instruction positions and CFG edges. Final
layout verification similarly shares its partition with physical interval
construction, rebuilding it after clear/CFG compaction. No whole-body
verification result is cached across changed MIR.
Branch-specific last-use drops now split taken edges as needed (fallthrough
cleanup stays inline), and unused owned parameters drop at entry without
repeating the prologue on backedges. These are value-liveness proofs, not lexical scope proofs.

Lexical lifetime metadata is now preserved independently of last-use liveness.
Each logical slot has a function-relative half-open source-node interval; each
MIR instruction retains its source point through pruning, elaboration and edge
splitting. Lowering maps only typed arena nodes and conversion slots to logical
MIR IDs, retaining original source-relative lexical ranges and instruction
points.
`--scope-drops input.sirius output.c` (or
`--compile-modules-scope-drops source-root Entry output.c`) inserts conditional
`Clear` operations when an edge leaves a managed slot's interval, including
loop backedges and break/continue. Return still transfers its result and
cleans the frame. Inline aggregates release managed children, not wrappers.
This standalone scope-drop mode replaces default borrow inference and
last-use optimization; temporaries conservatively inherit lexical ranges.
`--combined-drops` (linked modules: `--compile-modules-combined-drops`)
experiments with running lexical edge cleanup **before** borrow inference,
loan/field canonicalization and last-use drops/transfers. The borrow pass
replaces conditional clears of borrowed cells with `Nop`; owned conditional
clears remain kills in liveness, not strict reads. Final verification checks
availability, stable loans and sparse cleanup. `--combined-reuse` (linked
modules: `--compile-modules-combined-reuse`) additionally uses verified physical
slot reuse. The default pipeline is unchanged: both combined modes are opt-in.
Final sparse verification proves which `Clear` instructions see an empty
slot on every incoming path. The combined modes delete those clears before layout. In the same bodies,
compaction removes inert `Nop` instructions and redirects an empty backward
cleanup trampoline after a terminator to its already mapped target. It keeps
jumps with fallthrough predecessors and preserves control-flow cycles. Targets
and surviving source points are remapped; the compact body is verified again
before computing physical intervals and cleanup plans. A clear with a possibly
owning predecessor (including a loop backedge) stays.
Sparse reused layouts also omit unreferenced typed non-parameter slots
(the verified interval is `(0, 0)`). Parameters still have an entry store;
possible cleanup roots and zero-initialization slots must have physical
storage. The other modes retain their existing logical MIR and sparse
emission policy.
Combined modes remain experimental; they require separate correctness and performance validation before promotion.

## IR, verification and testing

It lowers the checked flat syntax arena to typed per-function IR
used by C generation (`./sirius input.sirius output.c`).
AST nodes store `NodeKind` enum values, with exhaustive matches in semantic
analysis and lowering. IR instructions are labeled unions with exhaustive
matches in C emission.
Grouped match tests (`TagAny`) operate on verified distinct, nonnegative tags.
For groups of at least four tags, C emission uses an unsigned bounded range
for contiguous tags, a guarded bit mask for a span of at most 63 positions,
or a bounded complement for wide dense groups. Other groups keep equality
chains. The bound also excludes out-of-range values before shifting; masks
fit a positive Sirius `i64`. This does not change MIR, tag order or payload
extraction.
C emission normally assigns one dense physical cell per typed, non-borrowed
logical slot, grouped by scalar/pointer storage family or exact inline aggregate
type. Source lowering omits untyped arena holes; eliminated loan slots and
sparse hand-written MIR still allocate no C storage. `--reuse-slots` and
`--compile-modules-reuse-slots` enable experimental lifetime-based reuse after
borrow inference and last-use drops/transfers. Backward CFG liveness (including
owner dependencies) and forward may-ownership at block boundaries extend
instruction-use/definition/consume intervals. The allocator assigns disjoint
intervals to compatible cells, checks the resulting mapping, and retains
logical MIR IDs. It includes conditional `Clear` writes even when their logical
slot may be empty, and keeps possibly occupied roots until they are cleared or
transferred. Borrowed slots reuse compatible non-owning cells in a disjoint
storage group range, using the same verified intervals and owner dependencies.
They are never initialized or cleaned as owning roots. In all last-use
layouts the final verifier tracks all possibly owned slots and supplies a
sparse cleanup plan. C omits `Clear` for a proven-empty slot and releases only
possibly occupied slots at each return, excluding the transferred result.
Whole-slot result writes that are definitely empty (including consumed
receivers reset before result storage) bypass overwrite-release helpers.
Possible ownership at a join or backedge still requires replacement cleanup;
field replacements and explicit drops are unchanged. The verifier also
marks possibly owned but not definitely initialized slots at conditional
releases or replacements. Only storage groups containing such a slot need
entry zeroing; all other cells are written before any read of their contents.
Reuse keeps owning and borrowed cells separate and excludes overlapping
possibly owned intervals; consuming operations reset their old cells.
Logical MIR cleanup lists remain complete and verified. Conservative and
standalone scope-drop emission retain full-frame zeroing and cleanup. Final verification shares
decoded flow information with interval construction; only interval envelopes
and sparse emission plans survive verification. Boundary extrema are computed
with packed-bitset sweeps and the first-fit search is grouped by compatible
storage. ARC/CoW policy is unchanged. Reuse is opt-in because it reduces frame
sizes but adds compilation time; see the
`tests/test_rewrite_slots.py` exercises sparse typed IR, all storage classes,
multiple returns, joins, backedges, conditional clears and borrow dependencies,
including sequential/overlapping borrowed projections and mixed C types.
The emitter verifies slot bounds, jump targets, initialization on every
incoming path and return placement before execution or emission.
`Pipeline.prepare_emission` validates the canonical type table at the raw MIR
boundary, then reuses that unchanged table throughout ownership elaboration,
borrow inference, last-use or lexical drops and final emission verification.
Function signatures, bodies and borrow maps are still checked at their
existing boundaries. Standalone public verifier and analysis entry points
validate their own input tables; there is no public flag to skip validation.
Decoded flows pack up to three small input or consumed slot IDs into a word
in `FlowSlots`; longer lists or IDs outside the packed range share existing
operand arrays or spill to full-width storage. Direct occurrences precede
all implicit owner reads, with ordering and duplicates preserved. No new
program slot limit, verifier boundary or generated-program layout is introduced.
Borrow canonicalization and scalar-field scheduling transfer decoded flow and
instruction arrays through owned local values when possible. Final generic
ID remapping in `lower_graph` validates all targets but only rewrites changed
call instructions; unchanged bodies are shared. Retained snapshots still
have ordinary CoW semantics.
The specialization worklist likewise rewrites only generic call
sites, committing a changed function after successful resolution. It skips
work entirely when the module graph contains no templates; final call-ID
validation still runs. Changed bodies may clone once to preserve the original
error snapshot, rather than grow a replacement by appending all instructions.
The two passes retain their distinct discovery and validation responsibilities.
C emission completes module-wide type/helper, literal-pool and prototype
prepasses before clearing any verified rows. The emitter retains a call
signature table, then releases each emitted function and its cleanup and
interval rows from its private prepared value. Caller snapshots remain
valid under normal CoW. This targets post-verification emission overlap, not the earlier compiler-wide peak. The final string join occurs after dropping the prepared module.
Loan stability uses the existing CFG partition: only block entries store
predecessor lists, using the same inline/spill representation as decoded
operand lists. Interior instructions have the implicit predecessor PC minus
one. The backwards proof still checks each visited instruction for owner
writes, consumes, lexical activity and entry-path validity; it does not
approximate a whole block by its endpoints. This reduces short-lived i64
array allocations without changing the verifier boundary or ownership policy.
Cross-block proofs read their seeds directly from the read history, walk
linear predecessors without queueing them, and reuse a stack of deferred
join alternatives. A shared visited bitset prevents repeated instruction
checks across seeds and loops. The stack stores pending alternatives, not
the complete traversal history.
Local names are resolved through scoped dictionaries. Straight-line IR uses a linear
verification pass; control flow uses a worklist with initialization facts
stored only at basic-block entries. Facts are bitsets with one `i64` word per
64 slots; joins intersect definite facts and union tracked possible facts.
Within a block, transfers update a local state. After convergence, a forward
replay verifies each instruction and derives the same sparse cleanup plan in
instruction order. The retained fact matrix grows with block count times slot
words rather than instruction count times slot words; CFG coordinates are
still per instruction.

C output is assembled as fragments and joined once. Lowering removes unreachable
block markers after exits and remaps jumps before verification. The existing
checked representation and flat IR are not yet the full target HIR/MIR. A
conservative ownership elaboration pass expands borrowed `ArrayAppend` and
`DictInsert` into `DupInit` of the buffer reference and `ArrayAppendTake` or
`DictInsertTake`. Take consumes only its receiver; the remaining operands are
borrowed and the result is owned. The C emitter clears the consumed cell before
storing the result, including when input and destination are the same slot.
Control-flow verification removes consumed slots from definite availability,
then adds the destination; any later use must have a new definition on every
incoming path. The pass remaps branches, jumps, short-circuit and optional-default
targets, and verifies both the raw and expanded programs. Conservative elaboration preserves the original copy semantics. Direct
source-level transfers avoid unnecessary clones in unshared accumulation. No aggregate wrapper reference counting is introduced. All six
typed copy instructions elaborate to `Clear` and `DupInit`, and `Move`
expands to `Clear` and `MoveInit`. Strict `Drop` applies
to strings, buffers and inline aggregates. A move consumes its source without
retaining it (self-move is the identity); a drop releases managed children and
invalidates its slot. Both clear consumed storage when applicable. Explicit
`Clear` releases any old value and zeroes the cell, even when it is already
empty; unlike strict `Drop`, it does not require definite availability.
`DupInit` borrows its source and writes into an empty destination, while
`MoveInit` consumes its source and writes into an empty destination. These
initialization operations emit direct C assignments rather than store helpers
with implicit release. Self-copy and self-move are verified identities. Distinct
owned slots may alias a buffer; clearing one does not invalidate the other's
credit. The verifier tracks possible initialization by union at CFG joins and
loops, in addition to definite availability by intersection, and rejects an
initialization if its destination might be occupied. An init immediately
preceded by an unbypassable clearing operation has a local emptiness proof;
the may-fact matrix only tracks destinations that need a CFG proof. Fresh update-receiver
slots use `DupInit` without a preceding `Clear`, since every path consumes
that temporary before revisiting its definition. Constructors, calls, other
result operations and parameter initialization still use the old store contract.
Source lowering recognizes a narrow set of direct transfers before elaboration:
fresh array/dictionary literals and fresh record constructor results move into
bindings; fresh managed constructor arguments are explicitly dropped after construction
(conservative mode retains them first; last-use mode can absorb the drops). Ordinary length, index and get operations borrow their
variable receiver directly. A plain whole-binding assignment `v = v.append(x)`
or `v = v.insert(k, x)` evaluates its arguments and then emits a same-slot
`ArrayAppendTake`/`DictInsertTake`. Identical inline record paths, e.g.
`state.child.items = state.child.items.append(x)`, use
`FieldUpdate(record, path, kind, key, value, takes)`. The explicit
`FieldUpdateKind` selects `FieldAppend`, `FieldInsert` or `FieldReplace`;
append has no key operand (`key = -1` is the canonical unused field).
Append and insert consume and restore the child buffer in one instruction.
For nested self-growth such as `state.groups[!i].values = state.groups[!i].values.append(x)`,
lowering may also reuse the target's checked indexed parent extraction.
Both paths must refer to the same binding, record fields and ordinary array
indices. Compound dot-call assignments share the evaluated target nodes;
independently parsed paths require identical integer literal spellings or the
same unconverted scalar binding for each index. A common path matcher reports
success separately from the list of removable RHS snapshots, which is empty
for a shared path. This omits only redundant path reads, not argument
evaluation or the original target checks and reverse writebacks.
Direct indexed self-growth (`arrays[!i] = arrays[!i].append(x)` or
`mappings[!i] = mappings[!i].insert(k, v)`) also reuses matching stable
parent paths and the target index, retaining the final checked RHS read
at its original evaluation point. It lowers to a consuming append/insert
into the extracted cell slot and the ordinary reverse indexed writeback.
The direct form also accepts a final inline field path when the ordinary
direct field-replacement matcher verifies its exact reverse writeback. It
keeps that target projection for the checked RHS read; borrow inference
can canonicalize it into a loan, and the final consuming field store
restores the same path. Independently parsed calls or different index
expressions retain independent reads or the ordinary retained extraction
fallback; compound assignments may reuse an effectful index because its
expression was already evaluated once.
Replacement uses an i64 index and passes the field cell directly to the
same checked runtime set helpers as `ArraySet`. Lowering recognizes the
reverse record writebacks of `state.child.items[!i] = value` and outer
writeback of `state.nodes[!i].field = value`, preserving earlier checked
reads and compound/RHS evaluation order. For field-only array targets,
compound assignments share the original evaluated index with a direct
`FieldArrayRead` of the old value before evaluating the RHS; unused
path snapshots are omitted. The same lowering applies to the final inline
field suffix of an indexed parent update (`state.groups[!i].part.values[!j]`)
when the parent's reverse indexed writeback matches the original extraction.
It removes intermediate projections, not the logical parent extraction or
its writeback. The native backend can additionally move a managed record,
array or dictionary cell out of unique parent storage, using the existing owned extraction
slot, when a verified single-block sequence restores it to the same unchanged
index and storage path with a consuming writeback. The bounded proof admits
scalar and string reads of the extracted value, local scalar arithmetic,
string construction/concatenation and ownership cleanup, and consecutive leaf
updates: indexed replacements, verified field appends/inserts, or consuming
array appends/dictionary inserts with the same extracted receiver and destination
slot. Local inline record construction, copying, field staging, explicit record
ownership transfers and cleanup are permitted before the first update, including
managed fields. Direct reads, destinations and consumes must avoid absent parents,
protected indices and borrowed operands; consuming the active extracted cell is
allowed only for verified self-growth or exact restoration. This covers both
numeric and managed SoA row scatter without a special SoA rule. Each leaf update
may consume nonreceiver operands, including owned dictionary keys and values.
Only self-growth may consume and reinitialize the receiver. No new extraction
or general local computation is admitted after
the first mutation, and no further leaf mutation is admitted after reverse
writeback begins.
Balanced indexed extractions can nest: the proof tracks enclosing cells,
root-relative field paths and indices and requires their consuming restorations
in reverse order. A direct loan of an active owned cell's array field may be
created for the next nested extraction (including a multi-field path). That
loan may be used only by the matching indexed extraction, which must be paired
with a consuming store to the same field path and index. Other borrowed
operands, calls, parent observations, ambiguous borrow origins, redefinitions
and alternate control-flow entries retain ordinary extraction. The initial
extraction can likewise use a direct loan from an owned record field when the
writeback path matches; borrowed roots and more general managed computations
retain the existing fallback.
Restoration and borrow canonicalization share physical projection decoding
from verified direct inputs and field selectors; restoration does not use
loan-audit metadata. Writeback and self-growth use decoded direct operands
and consumed slots, not a second interpretation of ownership flags.
A separate operation whitelist excludes effects that slot reads and writes
alone cannot describe. The proof scans at most 48 instructions in either
direction within a basic block; doubling the limit found no additional
eligible extraction in the indexed-update benchmarks or compiler source
graph. Exact storage identity includes the root slot and full
field path. It must not be confused with extent equivalence (SoA sibling
columns have equal lengths but independent ownership). Loan stability and
conditional bounds proofs share root invalidation on definition, consume or
in-place mutation; loop extent proofs separately admit length-preserving cell
replacement. Lexical exits and secondary dictionary cursor writes retain their
analysis-specific checks.
The runtime checks parent uniqueness and bounds, clears the moved cell with a
typed zero value, and otherwise retains the ordinary copying path. The
existing inner write and outer taking store handle child CoW and restoration.
Exact ARC scans account for the actual remaining credits at every checkpoint;
the loan audit derives the early root invalidation from verified MIR.
`SIRIUS_CELL_RESTORE_REFERENCE` disables the physical move for differential
execution. There is no new MIR opcode, record reference count or partial-
ownership runtime flag. The matched `tools/benchmark_indexed_field_updates.py`
measures ARC and payload copies with and without a snapshot; `--child-size`
varies the inner array size; `--kind deep`, `--kind managed` and `--kind mixed`
measure direct three-level updates, managed replacements and mixed field/index
paths; `--kind append` and `--kind insert` measure nested field collection
growth, and `--kind direct-append` / `--kind direct-insert` measure direct
indexed collection growth. `--kind field-append` / `--kind field-insert`
measure direct indexed growth with a record-field parent. `--kind scatter`
and `--kind managed-scatter` measure multiple ordinary field replacements during
nested numeric and string-bearing row scatter, respectively.
Source lowering shares the inline-field suffix representation (root, root-first
selectors and leaf-first projection nodes) between checked field reads and
indexed replacements. Fused growth and replacement share exact reverse
field/index writeback predicates. The paired stable-growth matcher separately
checks binding and selector identity and effect-free index equivalence;
projection use counts, scope and conversion restrictions remain specific to
each lowering path. This is source path recognition, not a broader MIR
restoration proof.
The verifier checks the record path, leaf
container and operand types, and definite parent initialization. Paths not matching a verified field-only suffix,
conversions of the receiver path, chained append/insert updates, nonself
append/insert assignments and persistent iteration snapshots retain
conservative lowering. Argument expressions run
before the update, and other genuine or temporary aliases still trigger the
runtime uniqueness check. Unshared accumulation should avoid receiver clones and unnecessary retains;
aggregate field reads remain owned. Shared accumulation must preserve snapshots. The default pass
adds general last-use moves, aggregate transfers and earlier drops, including
managed indexed extraction from a dead receiver. Field-array replacement
reuses this analysis to move a dead replacement credit at position two.
Returns elaborate directly to `ReturnTake(input, cleanup_slots)` with no
extra result slot or return-specific `Dup`. Before borrow inference all managed
slots own their values; afterward the explicit borrow map excludes non-owning
parameters and projections from cleanup. A return ends
that control-flow path, so the terminator transfers its existing credit,
clears its cell, and releases the listed slots (including independent aliases).
The verifier requires the canonical ascending list of all owned managed
slots, including the emptied result cell for managed results, and definite
availability of the return operand. This covers partially initialized and
already consumed slots: the conservative emitter uses zero/null representations
for empty cells so release helpers are safe on them. Source-level variable reads may still create retained copies if the ownership
and stable-owner proofs cannot establish a loan. Inline records/optionals/unions have no runtime
ownership flags or reference counts. The conservative emitter maps the verified full cleanup list onto physical
owning cells. The last-use emitter instead consumes a sparse cleanup plan
from the final verifier, whose may-initialization mask covers every owning
slot. The verifier collects the plan only after CFG convergence (or directly
in straight-line code). A possibly owned slot is never omitted merely because
it is dead to value liveness. Physical reuse retains the same conservative
intervals, including explicit clears; roots remaining at a return cannot
share a physical cell. For reuse, final verification also returns its
converged packed must/may entry rows and the exit rows from its validation
replay, masked to exactly the owning slots. This replaces a second forward
may-ownership solver: the owning bits have the same consume-then-define
transfer and union at joins. Straight-line functions keep just the entry and
exit row. These facts are retained only for the function being laid out;
compaction rebuilds them in the new coordinates. Backward liveness starts
with each block's GEN row (the transfer of the empty set), shares an immutable
single-successor row, and skips transfer on unchanged OUT facts. Both solvers
still converge to the same least fixed point. Interval extension sweeps whole
boundary rows in forward and reverse order, visiting a slot only at its first
and last occupied/live boundary. The same plan provides ordered instruction indices
for whole-slot initialization without an overwrite release. The plan also
identifies possible-only ownership at a remaining release site: the emitter
zeros that slot's entire compatible storage group on entry. Other groups
need no entry writes. Unwritten storage is distinct from a written empty
representation and is never read by the specialized emission. The MIR
verifier and conservative emission keep their existing contracts.
See `tests/test_rewrite_ownership_ir.py` and
[ownership benchmarks](../benchmarks/ownership/README.md).
Boolean `and`/`or` short-circuit, with `and` binding more tightly than `or`.
The flat expression arena stores a logical start before the right operand and
a final copy after it; one conditional-copy IR instruction skips that operand.
Both operands are type-checked even when the left value decides the result.
`elif` chains reuse nested branch markers and are parsed iteratively.
First-class range values are not yet supported. Range
loops lower to scalar copies, comparisons, increments and existing branches;
they do not allocate an array of elements.
It does not implement the removed compiler's artifact formats or CLI.

`python tests/test_rewrite_compiler.py` builds the rewrite natively,
checks invalid inputs and generated C against explicit expectations. Run the complete native suite with `python tools/test_all.py`.
`python tools/benchmark_rewrite_compiler.py` measures a small supported program;
its results do not represent full compiler performance.
Use `--bindings 1000` to exercise many distinct local names. The benchmark includes process startup and is not a full-graph compiler measurement.


## Scalar binary64 implementation

`Types.TYPE_F64` is a canonical unmanaged primitive. Its descriptor is appended
alongside the previous three primitives; nonprimitive numeric IDs shift and
are not portable identities. Typed `Constant` carries a binary64 bit pattern,
and `NumericConvert` verifies scalar integer/float source and destination.
The lexer supplies the decimal significand and exponent; lowering normalizes
an exact rational using decimal digit vectors and extracts a rounded binary
significand with remainder comparison, including ties, subnormals and exponent
carry. Emission reconstructs the bit pattern using `memcpy` in the runtime.
Explicit integer conversion uses integer bit rounding; float-to-integer
conversion checks the range before the C cast.

C arithmetic uses `double` and a separate physical slot class; emitted native
code checks binary64 evaluation and requests no contraction; pass
`-ffp-contract=off` to both compilation units, since explicit unsafe flags
can override the pragma. The typed `ElementwiseIntrinsic` instruction with `Fma` metadata
lowers to C11 `fma` with the same strict flags; ordinary multiply/add is
never rewritten to FMA. `Types.floating_types` computes a forward
fact over the verified acyclic descriptor table: a value containing a float
may be non-reflexive. Array/dictionary content equality must not short-circuit
on shared backing identity for those types. ARC classification is unchanged
for floating cells; ordinary generic arrays and inline SoA columns use
`sizeof(double)` with trivial cell callbacks.

## Representation and backend strategies

These notes were moved from the design document. Decision IDs refer to [the open decisions](../LANGUAGE_DESIGN.md#14-open-decisions). This section describes both implemented mechanisms and explicitly labeled proposals; proposed strategies do not establish current features or accepted language semantics. Section numbers below retain their original design references. Where a reference points to a semantic rule, consult the design.

### 6.6 Layout

- Fields are **stored inline by default**.
- A type that contains itself (a list, tree, or AST) has its back-edge **auto-boxed** by a deterministic rule. A diagnostic shows where boxing happened. Proposed semantics (D9):
  - A recursive type is written through a name: a `rec` constructor or union alias whose field types refer to its own name. Within a strongly connected component (SCC) of the type graph, identity is the defining module and name; there are no anonymous recursive structural types. Indirections that already exist (`Array`, `Dict`) need no box.
  - A box is a reference-counted single-element buffer with the same uniqueness check and CoW as other buffers, because persistent updates must be able to share subtrees (5.1). Records without recursion stay free of reference counts.
  - The boxed edges are those that close a cycle in a depth-first walk of each SCC in canonical field order (6.2), with the walk **rooted at the SCC's canonically first type**, so layout never depends on which type a program mentions first or on source order. For mutual recursion `A -> B -> A` the same edge is boxed in every program.
  - No override annotation exists in v1; only the diagnostic format remains open.
  - Dropping boxed structures is iterative (a loop for one recursive edge, an explicit worklist otherwise), so long lists and deep trees cannot overflow the stack. Generated copy and drop helpers stop at a box instead of recursing through it.
- There is no user-facing `ref` or pointer. Sharing and identity use handles (6.7) and `Shared[T]` (8.5).
- Physical layout is separate from logical type identity; `Array[T]` and `SoA[T]` have distinct logical collection identities. The canonical lexicographic field order (6.2) defines type identity and the default layout; `@layout(aos)` fixes a C-compatible physical field order for FFI and I/O, and AoSoA chunks sized to the SIMD width are optional.

### 6.8 Type descriptors (compiler-internal)

The active compiler interns logical descriptors in `Types.TypeTable`: kind, canonical record fields or ordered union/enum labels, payload and dictionary-key type IDs, and a verified managed-child fact. IDs are local to the table; they are not portable identities. `Types.structural_comparison_type` identifies the types accepted by direct structural comparison, independently of storage and ownership. Direct `Dict` comparison uses the same content helper already used for nested dictionaries. The C backend classifies physical representation through `c_storage`: word, boolean, double, string pointer, specialized i64 array pointer, generic array pointer, dictionary pointer, and three inline aggregate families. Value type spelling, retain/release and replacement helpers, and physical slot grouping use that single policy. Boolean values use `bool` in aggregates and parameters but share word-sized slots with integer/tag scalars. `f64` has its own non-owning `double` physical slot class. Inline aggregate slots retain their exact logical type ID; pointer storage families can share slots across types. Array representation selection is shared by `array_storage` and the value-storage classifier. The private `CArrayLayout` plan carries the logical element ID, the selected C storage family and the verified managed-element fact. It is computed on demand for verified array types, not stored in logical descriptors. Construction, generic cell helper generation, optional/checked reads, length, nonconsuming-item append/set, fused field updates, nested equality and rewrap emission consult the plan; generic construction and rewraps share `array_item_abi` for the cell size and callbacks.

| Current array ABI | Cell representation | Copy/drop and auditing |
|---|---|---|
| `S_Array_i64 *` | Signed `int64_t` cells, implicit stride | Trivial cells; only the backing array is counted |
| `S_Array *`, trivial elements | Contiguous C values, `sizeof` the emitted element type | NULL copy/drop callbacks, no child scanner |
| `S_Array *`, managed elements | Contiguous C values, including inline aggregates with managed children | Type-specialized copy/drop callbacks and matching ARC child scanner |
| Inline struct, explicit `SoA[T]` | One ordinary array pointer per top-level field; length in each array | Existing array retain/release; no container reference count; ARC scans each column edge |
`MakeArrayCapacity(dst, capacity)` verifies an ordinary array result and an initialized `i64` input. It uses the same canonical layout and managed element scanners as array literals. The integer and generic runtime allocators separate initialized length from reserved capacity. Overflow and negative capacity are checked before allocation. Managed copy/drop and audit visitors traverse only initialized cells. The byte and allocation-site profilers distinguish reserved bytes from live elements; capacity is not retained as an observable property when CoW clones a buffer.

Boolean slots are word-sized but generic boolean array cells are C `bool`; append/set materialize a boolean cell instead of passing a word's address. The native C compiler determines sizes and alignment. The typed verifier restricts consuming-item construction/update and consuming extraction to cases supported by the generic ABI. Explicit SoA descriptors have distinct canonical IDs, use the inline C record storage family, and reject nonidentity collection rewraps. Generated helpers select the ordinary array ABI per field. Ordinary arrays retain row-oriented storage and their existing calling convention.

Ordinary array and explicit SoA column checked reads and nonconsuming-item replacements of verified trivial cells use the same inline C11 access helpers. The runtime and emitter share the existing physical `S_Array` definition in the internal runtime header, without changing its layout or exposing a language pointer. The helper normalizes negative indices, checks bounds and the generic cell width/copy/drop contract, and immediately loads the C value. A write accepts an independent typed slot, checks before any detachment, and copies directly to the uniquely owned buffer; a shared receiver takes the original runtime CoW path, including accounting. Boolean slots still materialize a real C `bool`. Managed cells, consuming reads and optional reads keep their existing contracts. Source-level SoA row gather/scatter uses the same ordinary column operations. There are no escaped interior pointers or new logical MIR instructions. `SIRIUS_ARRAY_CELL_SLOW` forces the original access/update calls after validation for differential execution.

For `Array[i64]` and `Array[f64]` loops, including arrays inside ordinary inline records and explicit SoA columns, final MIR verification can also derive sparse proven-access PCs using the same decoded flow and basic-block partition. A single-entry header tests a zero-initialized induction slot against the length captured in its straight-line preheader; its body increments that slot by the invariant constant one in the common latch block before the only backedge. The body may contain forward branches and exits (including break/return), but no other backedge or side entry: internal incoming edges must account for every predecessor in the region. A path reaching the latch cannot bypass the increment. The receiver, bound and increment must remain invariant (indexed replacement preserves length), and local loans and dictionary cursor writes (`DictNext`, which has a secondary scalar destination not represented in `Flow.dst`) are conservatively excluded. Index copies are tracked by block-local bitset facts; other writes kill these facts. At each new block, only the induction slot remains proven, deliberately discarding temporary index aliases across branches and joins. Only nonconsuming reads/replacements of the same root-relative storage extent before the increment qualify. `ArrayLength(dst, root, path)` uses an empty path for a standalone receiver and canonical field indices for nested storage. A captured SoA length or a numeric column length bounds all numeric columns of that same SoA, including nested SoA; independent ordinary record arrays do not share extent facts. Whole-field replacement, growth, rebinding and other non-indexed mutations of the root conservatively invalidate the proof, even for disjoint fields. The C emitter selects unchecked cell helpers for these PCs without moving operations, changing audit coordinates, or exposing a pointer. The proof is shared between the two element types; canonical array IDs are resolved once per module. The f64 helpers use ordinary trivial-cell backing storage and fixed-size writes, preserving strict binary64 evaluation. Writes normally check reference-count uniqueness and use the original checked CoW fallback when shared. A stricter loop-wide proof allows a read-only uniqueness guard alongside the preheader length read: the rest of the preheader and the entire verified loop region must contain only scalar operations, supported forward control flow and the proven accesses, with an owned receiver. Calls (even pure ones), other managed operands, ownership operations and unproven accesses exclude the guard. A guard identifies a root slot and its full canonical storage path, independently of length equivalence. Written i64 columns have independent guards, including interleaved writes to several columns of the same receiver. For i64 storage, a successful write through a false guard takes the existing CoW path and then establishes uniqueness for that location until loop exit. This is safe even if two columns initially share storage: detaching one cannot create a new owner of the other. The guard resets on every loop entry. The existing single-location f64 guard stays fixed; f64 writes in multi-location loops keep their proven per-write CoW check. Experiments with multiple fixed or refreshable floating guards did not establish a general benefit and refresh could regress shared-buffer execution. The guard never detaches a buffer, including before an empty loop or a trapping scalar expression. The ARC-audited helper independently checks the guard, index and receiver at each fast write, including after a refresh. Differential flags suppress refresh as well as the initial guard. `SIRIUS_ARRAY_LOOP_UNGUARDED` disables only the uniqueness guard; neither helper changes MIR coordinates or ownership conventions. `SIRIUS_ARRAY_RANGE_CHECKED` restores the ordinary inline checked helpers on identical generated C (independently of the slower cell reference). Nested cyclic bodies, side entries, bypassable increments, arbitrary indices, other element types, growth/rebinding, optional array reads and consuming reads keep their original checks in this loop analysis. This is an emission optimization, not acceptance of the proposed statically proven `a[i]` syntax. Measurements in the [numerical benchmark protocol](../benchmarks/numerics/README.md) distinguish the reduced check overhead from unchanged copy volume.

A separate conditional-read proof handles successful signed bounds guards for ordinary arrays and physical array fields, including managed cells. It follows at most 48 preceding instructions along adjacent single-predecessor fallthrough edges, requiring true branches testing `index >= 0` (or `index >= -length`) and `index < length`. Scalar `Copy` chains resolve to their reaching slot versions, so copied indices and lengths can share facts without equating a reassigned binding with its previous value. Length operands must resolve to `ArrayLength` of the same stable root-relative extent; the logical SoA invariant permits sibling-column equivalence, but ordinary record siblings are independent. Root writes/consumes/mutations, local borrowed receivers, side entries, jumps, short-circuit edges and `DictNext` conservatively stop or exclude the proof. Only nonconsuming, ungrouped reads qualify. The emitter retains negative-index normalization and immediately loads and retains the typed cell as before. Consecutive common-extent groups keep their existing single checked normalization: an experiment removing that final check regressed the measured numeric optional-row scan. `SIRIUS_ARRAY_RANGE_CHECKED` restores validation. This is a bounded local CFG proof, not a general dominator solver, range propagation across joins, or an optimization of `ArrayGet` itself.

Consuming appends of independently materialized trivial cells use `s_array_i64_append_cell` or `s_array_trivial_append`. After checking the generic layout, a unique buffer with spare capacity receives the cell directly, then increments its logical length. No allocation, reference-count change, or child callback occurs. Shared and full buffers take the existing runtime path. The emitter also uses these helpers for fused record-field appends and eligible explicit SoA columns; managed elements retain the original copy/transfer paths. No bounds/ownership analysis or source semantics change. `SIRIUS_ARRAY_APPEND_SLOW` selects the original append path for differential execution; memory/site profiling also selects it so length changes update capacity/slack and site ledgers. Compile generated C and the runtime with matching instrumentation flags.

The target separates these logical descriptors and operation capabilities from backend-specific layout descriptors (size, alignment, offsets, storage families, array rank/column layout and memory-management operations). A single logical type may have different physical representations, subject to explicit layout contracts. C currently determines actual sizes and alignment using C11 types; do not bake host sizes into semantic interning. Structural identity across modules and execution modes must not rely on process-local addresses or numeric IDs. Ordinary values carry no runtime type ID; no user-facing reflection or dynamic typing is exposed.

### 7.2 SoA representation

**Current implementation:** explicit `SoA[T]` accepts nonempty records of supported acyclic runtime field types; ordinary `Array[T]` stays AoS. Each explicit SoA C value is an inline struct containing one ordinary array pointer per canonical field, using `S_Array_i64 *` for i64 and `S_Array *` for all other fields. Managed columns use ordinary type-specific copy/drop callbacks and child scanners. Record-valued columns use ordinary AoS cells; nested SoA fields use ordinary arrays of inline SoA values. The canonical `ColumnArray` descriptor stores its physical fields directly as ordinary array type IDs, in canonical row-field order, with the logical row type in its payload. The verifier checks the field count, names, earlier array IDs and matching cell types. `Types.storage_fields`, `storage_field_type` and `storage_field_index` share physical field lookup with ordinary records; no column descriptor reconstruction or array-type search is needed. `Types.is_array` and `array_element` classify only ordinary arrays, while source-level row operations use `is_row_collection` and `row_collection_element`. `Types.is_record_storage` classifies ordinary records and SoA as inline record storage, excluding optionals, unions and arrays; logical `is_record` remains distinct. Physical field lookup, storage paths, aggregate verification, copy lowering and C struct, retain/release/store, equality and ARC scanner emitters use the shared classification. SoA managed-child facts are verified from its physical fields, just as for records. The logical descriptor remains distinct and does not permit implicit conversion to or from a structurally identical ordinary record. Construction and whole-column replacement check equal lengths; `len(soa)` lowers to `ArrayLength` on the first physical column, including through inline record paths. The struct has no allocation or reference count of its own. Copying an owned value retains each column; moving or borrowing it does not. Ordinary array operations implement append, checked/optional row extraction, row replacement and direct column stores. All columns have equal length by construction and checked replacement; row operations use the first column as their common extent. No borrowed row address is provided. Gathers produce owned row or cell values, retaining managed children. Source-level scatter stages row fields and transfers fresh managed cells into ordinary column replacements. Nested equality compares column contents directly without owning temporary gathered rows. Empty explicit collections create ordinary empty array headers; payload allocation follows ordinary array policies. ARC scans physical column edges in inline slots and in nested aggregate cells. Explicit SoA requires no special native runtime flag, but remains an experimental language feature. The former automatic layout policy has been removed; only explicit source-level SoA selects column storage. First-class projection is exposed as an owned ordinary array; whole-column replacement checks equal lengths and retains or transfers the incoming column.

Checked indexed reads from explicit columns lower to `IR.FieldArrayRead(dst, owner, index, path)`. The path is nonempty and may traverse inline records to an ordinary array or select a terminal SoA column. `field_path_type` resolves the endpoint; the verifier checks the index, destination cell type and owner lifetime. Binding-rooted ordinary record-array reads and nested column reads can lower to the same instruction when skipped projections have one syntactic use, share the expression scope and have no conversion. Index expressions cannot reassign the root binding. Complex receivers, mutable writeback paths and ordinary optional cell reads may retain the existing projection/array operations. Optional whole-row reads can use the same binding-rooted storage paths as checked gathers. `FieldArrayRead` borrows the aggregate and returns an owned cell; it does not consume an entire path. Column stores use the ordinary `IR.FieldUpdate(record, path, FieldReplace(), index, item, takes)` instruction, with a terminal column selector in the path. `field_update_type` resolves that selector to its canonical ordinary array type. The path may pass through ordinary inline records, but independent column append/insert and nonterminal column traversal are rejected. The existing field-update verifier, last-use transfer, mutation/loan analysis and ordinary array write emitter apply directly. An independent owned managed RHS can transfer its credit; other values are borrowed. Writes check the selected column's length before CoW and change only that column. The parser’s synthetic reverse column writeback lowers to a Nop (no column value exists); real nested record/array writebacks remain.

Field-array reads and direct length reads emit ordinary array operations on the selected field path. There is no separate column getter. Range/guard facts use `Types.indexed_storage_type` and `Types.indexed_cell_type` to resolve the root-relative path; an empty path selects the root. Both ordinary record-array paths and explicit SoA columns participate in the same numeric proofs and guards, with distinct uniqueness per physical array. Direct single-use binding-rooted length reads do not create or retain a projected array. Consuming managed writes, noncanonical loops, and accesses through unresolved or indexed-parent projections retain the checked fallback. No writable span escapes. Nested path snapshots can cause additional copies. Append and row replacement scatter fields; no implicit layout conversion is supported.

Checked row reads and iteration over `SoA[T]` lower to ordinary `FieldArrayRead` operations (one per canonical column) followed by `MakeRecord`. Fresh cell slots have expression-local lifetimes. Managed cells transfer directly into the record using operand-position ownership metadata, including in conservative policies. Nested binding-rooted SoA reads use the same storage paths as direct column reads. Optional row reads test `-length <= index < length` using the first physical column length, branch to the same checked gather and construct `Some` only on success, or construct `None` without reading a cell. The fresh managed row transfers directly into the optional. Synthetic branch targets share the existing source-target remapper without changing source lifetime coordinates. Successful reads retain ordinary checked MIR semantics. The shared conditional-read proof can omit redundant successful-path validation for a single column while keeping negative-index normalization; multi-column groups retain the measured single-check path. Uncertain paths keep their checks. Verified MIR must express whole-row reads using ordinary column operations; `ArrayRead`, `ArrayGet` and `FieldArrayRead` reject a logical SoA as the indexed storage.

Source row replacement lowers to `ReadField` of each canonical row field, followed by ordinary `FieldUpdate`/`FieldReplace` at the corresponding column path. All RHS fields are staged before the first write, and fresh managed cells carry explicit operand-position transfers even without last-use optimization. The first checked replacement validates the index before detaching its column; subsequent replacements preserve the common extent and retain their own ordinary checks (unless proven safe by existing range analysis). Nested field-only receivers use the root-relative path; indexed parents retain normal reverse writeback. A column cell whose type is itself SoA is still one ordinary cell replacement. The last-use analysis can consume a dead row at its final field extraction; eligible consecutive projections can move earlier fields directly. `ArraySet` and `FieldUpdate`/`FieldReplace` reject a logical SoA as the indexed storage. Independent column growth remains invalid.

Empty source construction creates ordinary empty arrays and assembles them using `MakeRecord` with the physical column types. The verifier checks the number and canonical types of operands. After raw MIR verification and numerical outlining, mandatory MIR elaboration inserts ordinary `ArrayLength`, `Compare`, `Branch` and `Trap` instructions for unproven equal lengths before transferring or retaining any columns. A block-local symbolic extent analysis discharges comparisons when both operands have the same exact length or the same unknown origin plus offset. Array literals and capacity-only construction establish exact lengths; copies, cell replacement and compatible scalar/equal-extent arithmetic preserve lengths, while append increments the offset. Physical fields of an existing logical SoA share its extent; ordinary record fields do not acquire that guarantee. A successful checked construction or replacement establishes or preserves the invariant on the continuing edge. Each unknown array-producing definition gets a fresh origin; arbitrary calls, differing broadcast operands, and block-entry slots are not equated. Facts reset at every basic-block boundary, and pre-existing borrowed MIR retains all checks. This proves empty construction and uniform append, including nested reconstruction, without a specialized append rule. The analysis is not a general interprocedural or control-flow extent proof. This pass also handles direct MIR clients, including pre-existing borrow maps, relocates incoming control-flow targets to the checks and preserves lexical points. It runs in every native ownership policy; C aggregate construction has no separate SoA check. Ordinary non-fused row append stages the row fields, extracts all columns, consumes the owned receiver at the final extraction, appends each cell using `ArrayAppendTake`, then reconstructs the logical SoA with explicit transfers. Thus no unequal-length SoA is exposed and temporary extraction credits cannot force CoW detachment of unique buffers. The general consecutive consuming projection optimization transfers the earlier column credits directly, eliminating their intermediate retains/releases when the group qualifies. The retain-reference path remains available for comparison. Nested self-append through an inline record path consumes each enclosing record, extracting its siblings and selected child into independent slots, then reconstructs the enclosing records inside-out using ordinary `MakeRecord` with managed transfers. No independent column growth or partially grown logical SoA is permitted. The verifier rejects `FieldUpdate`/`FieldAppend` on a logical SoA field, so its native specialized branch is removed. Ordinary record-array append and dictionary insertion retain their fused field operations. The verifier rejects `MakeArray`, `ArrayAppend` and `ArrayAppendTake` on logical SoA values; their former row helpers are no longer emitted. Ordinary arrays containing SoA cells are unaffected. Logical copies use `CopyRecord`, not `CopyArray`; `ArrayLength` and `CopyArray` reject logical SoA receivers. No specialized native length helper is emitted. Equal-length invariant enforcement is confined to the mandatory MIR elaboration and the logical type rules; the consuming array-field region and C aggregate stores are shared with ordinary records.

Verified consecutive field-array reads of the same extent in a basic block can share one normalized index. The final decoded flow must keep the receiver and index unchanged; intervening instructions and alternate entry edges prevent grouping. Extents are identical for the same ordinary array path or different columns of one logical SoA, not arbitrary sibling arrays. Emission checks once (or reuses the first read’s existing loop proof), then uses the ordinary proven cell ABI, retaining managed cells immediately. `SIRIUS_ARRAY_RANGE_CHECKED` and `SIRIUS_ARRAY_CELL_SLOW` retain the checked cell fallback. No unchecked MIR instruction, exposed pointer or additional ownership convention is introduced.

First-class column values lower to ordinary `IR.ReadField(dst, input, field, take_input)`. `Types.storage_field_type` resolves the physical field type for records and SoA (the canonical `Array[FieldType]`, not the logical row field). Canonical column array descriptors are interned before the SoA descriptor, including for inferred results. A live, escaping projection retains the existing array; stable read-only projections can use `BorrowField`/`BorrowPath`, and last-use owned extraction transfers the column and releases its siblings. The same verifier, loan canonicalization and last-use transfer rules apply as for record fields. Optional indexing uses ordinary `ArrayGet` on the projection. Private same-column numerical transformations can use the consuming region described below.

Whole-column assignment reuses `IR.SetField(record, index, input, take_input)` with `Types.storage_field_type` resolving the required ordinary array descriptor for SoA receivers. Its existing mutation and transfer checks apply; mandatory MIR elaboration compares the incoming length with the original receiver length before storing, including when replacing the first column. Both constructors and replacements omit comparisons only when the block-local symbolic extent proof establishes equality; unknown and unequal extents retain the original checked behavior. Both array ABIs use the normal field store helpers, with a retained RHS or a transferred owned credit. No payload copy is required. Read-only `field_path_type` can select a terminal column; mutation uses `field_update_type`, which permits that selection only for length-preserving cell replacement. Append/insert paths cannot select a column, so path fusion cannot bypass the length invariant. Nested writeback retains the existing value semantics.

**Representation contracts and further targets:**

- `SoA[Record]` stores each top-level field as a contiguous column of its own type; `Array[Record]` retains row-oriented storage. Recursive leaf transposition is not implicit.
- Explicit row extraction gathers a record; row insertion or replacement scatters it. Column-first access avoids these costs. Conversion is explicit.
- **Column projection is first-class:** given `ps: SoA[Particle]`, `ps.pos` is an `Array[Vec2[f32]]` sharing its column buffer. Projection requires at most one retain, not a payload copy.
- **Reference-count granularity (proposed, D12).**
  - A `SoA[Record]` is an inline aggregate of ordinary column buffers with no container count of its own. Each column is a separately counted CoW buffer, so `ps.pos` is one retain and a future elementwise `ps.life -= dt` needs to clone only `life` when that column is shared. Copying the whole array costs one retain per column, which is why parameters default to borrowed (8.3).
  - All columns have equal length; the length lives in each column header, and an independent debug invariant check remains desirable. A synthetic length column for empty record types remains proposed.
  - A packed single-allocation column group is a possible alternative only if field-level sharing and visible semantics are preserved.
- Unions in arrays (implemented per-field layout, D12): enums (all alternatives empty records) reduce to a bare integer tag column. Every other union is stored as a column of tagged cells in v1, which is the AoS fallback applied to that one field. A tag column plus per-variant columns is a later optimization, introduced only when a benchmark asks for it.
- Arrays nested inside records (implemented per-field layout, D13) are a column of managed array handles in v1, and the fallback applies per field, not per record. Segment-descriptor flattening (NESL style) is a later optimization with a known implementation cost.
- A slice of a SoA collection becomes a tuple of column views (7.1). Mutable slices are deferred (D1).
- Inserting or removing in the middle costs one move per column, with the same total bytes moved as AoS.

### 7.3 Two kinds of SIMD

- **Across elements** is a primary reason for SoA: contiguous field data enables vector loads/stores and fused array operations without gathering rows. Storage density and individual scalar access are secondary goals.
- **Within a value** applies to single `Vec4` or `Mat4` operations such as camera and transform math.
- A `Vec3` is not widened to a 4-lane register. Small vectors are plain records, and the array layer does the vectorizing.

### 7.7 CPU targeting

Start with portable C11 kernels over contiguous columns. Hoist checked span acquisition and shape checks out of the loop only where MIR proves owner lifetime, bounds and absence of mutation. Use fixed-size `memcpy` for byte-span columns; the C compiler can lower these loads to SIMD. For writable destinations prove unique storage or allocate a fresh buffer; do not assume `restrict` when inputs and outputs may alias. Compare scalar and auto-vectorized code, inspect vectorization diagnostics and verify exact results before considering explicit intrinsics.

Evaluate [SIMD Everywhere (SIMDe)](https://github.com/simd-everywhere/simde) as a portable intrinsic backend when auto-vectorization is insufficient, not as a required language/runtime dependency. GCC/Clang vector extensions are another candidate. Compile for a baseline ISA (SSE2 or NEON where appropriate) and consider multi-versioned hot loops and runtime dispatch only after target-specific measurements. SIMDe does not provide compiler fusion or ownership proofs. No SIMD register types or target-specific intrinsics are required at the Sirius source level. Preserve wrapping integers and observable traps; default floating-point order, rounding and contraction constraints still apply. In particular do not reassociate floating-point reductions or enable fast-math implicitly.

The isolated numerical benchmark compares scalar and auto-vectorized AoS/SoA kernels with odd lengths and unaligned columns.

**Rank-one numerical arithmetic kernels:** typed MIR reuses `Add`, `Subtract`,
`Multiply`, `Divide`, `Remainder` and `Negate` for scalar and `Array[i64]`
results, and uses the same operations except `Remainder` for scalar and array
`f64`. `Types.numeric_arithmetic_type` is shared by semantic checking and
MIR verification. For array results the emitter calls the appropriate
`s_array_i64_*` kernel and stores its owned return through ordinary ARC-aware
storage. The runtime validates shape first, selects one of three loops
(equal-length, left broadcast, right broadcast), and allocates an exact-size
result with the existing integer-array constructor. The scalar operand ABI
uses a null array pointer and a separate scalar value. Unary negation is
subtraction from scalar zero. Inputs are borrowed and may alias; the output
is fresh. Unsigned arithmetic plus bit-preserving conversion implements
wrapping; signed division/remainder check both traps in element order.
No per-cell ARC, bounds or shape checks are needed after shape validation.
Unfused operations are executed directly by the ARC, loan and slot audit paths.
Escape reports mark computed numerical array allocations with dynamic extent
(`array-i64-computed`, `array-f64-computed`) and no inherited input backing identities.
Float kernels share the rank-one length and cell-loop selection with integer
kernels. They use the existing generic trivial-cell `S_Array` ABI and
exact-length storage allocator with `sizeof(double)`. Direct unary negation
is not subtraction from zero; preserving negative zero matters. Float kernels
perform each original operation separately without implicit contraction or reassociation.
`Types.intrinsic_type` shares the homogeneous type/broadcast rule between
semantic checking and MIR verification. Generated intrinsic array helpers take
array-or-scalar pairs, fold the same binary shape rule over all array
lengths before allocating, and call the scalar operation per cell. All inputs are
borrowed and the result is fresh. Escape analysis reports it as a computed
float array, not an alias of its inputs.

Intrinsic calls use ordinary parser argument nodes and are classified during
semantic checking. The MIR stores an intrinsic kind and an ordered slot list;
arity and homogeneous cell type come from `Types.intrinsic_spec`. Verification
checks all operands and result type before normal liveness/ownership analysis.
The DAG stores ordered value-version lists for all operations; the shape fold
walks distinct array operands, ignoring scalar operands. Scalar C calls and
fused cell expressions share the emitter call builder. Standalone array
intrinsics use a generated fresh-result traversal rather than operation-specific
runtime code. The public `fma`
name remains reserved pending migration to the library. Named scalar `map_intrinsic` (formerly `map`)
uses typed `ElementwiseCall` with a resolved function ID and ordered slots.
The same array traversal generator handles mixed scalar signatures, with
one helper per callback, direct scalar calls, shape validation before
allocation and fresh output. The partial result is registered as an owned
root during callback execution for exact ARC reconciliation. A transitive
MIR graph walk rejects Sirius I/O in callbacks (including recursive and
nested calls), trusting foreign purity under D33. Arbitrary callbacks remain
fusion boundaries because they may trap or diverge.
The compiler and runtime both reject fast-math. Strict floating-point DAG fusion
can reuse a uniquely owned generic buffer under the same guards as integer kernels.

**Numerical expression-DAG fusion:** `Kernel.plan_array_fusion` maps
verified logical slots to successive value versions and represents integer wrapping
or strict binary64 arithmetic as DAG nodes. The homogeneous scalar type is derived
from the ordinary array result descriptor (`Array[i64]` or `Array[f64]`); parameters
and live slots must use that scalar or array type. The planner selects straight-line
functions with arithmetic, constants, ownership copies/moves/clears and one return.
Untyped slot holes are ignored. It requires at least two contributing array
operations and rejects dead array operations, division/remainder, calls,
mutation and control flow. A 160-instruction limit bounds generated code and
planning costs. Reassigning a local binding creates a new logical version;
repeated uses of the same intermediate share its node.

Shape validation is emitted in original node order using the shared rank-one
broadcast rule. Scalar operations and equal-node shapes require no runtime
shape check. A nonempty final shape implies every contributing array leaf has
length one or the result length; an empty intermediate cannot produce a
nonempty result. The equal-length loop uses direct contiguous loads; a second
loop handles singleton leaves. Each needed array node becomes one unsigned
integer or typed `double` calculation per result element. Scalar arithmetic is
computed outside the loop. Fresh results use an exact-size ordinary array allocation.
Floating literal nodes are emitted from exact binary64 bits, and negation uses
unary minus. Explicit FMA is a three-input node, with all dependencies
retained and shape checks folded in operand order. It contributes one array
operation to the existing two-operation fusion threshold. The same region
outlining and reuse proofs apply; scalar FMA nodes remain outside the loop.
A single standalone FMA uses the fresh-result runtime kernel.  `s_array_f64_data` obtains a read-only typed span of a live ordinary
generic array; `s_array_f64_make` returns a fresh owned trivial array and its writable
initialization span. `s_array_f64_unique_data` obtains a writable span only
for a unique ordinary trivial-cell array. No span escapes the generated kernel. Floating kernels
preserve every arithmetic dependency and rounding boundary under strict native
flags (`-ffp-contract=off`, no fast-math, binary64 evaluation). Floating-point
exception flags and NaN payload/sign are not observable guarantees. Division
remains outside the supported DAG operations.

**Ownership-aware numerical result reuse:** the shared DAG planner also runs before
borrow inference for integer and floating kernels, preferring the first contributing
array parameter to be owned. This seeds the existing ownership-convention fixed point, not a new
calling convention. Last-use call transfers can then hand the kernel an
existing credit; live inputs are retained as usual. A cheap candidate gate
avoids allocating a plan for nonnumeric functions. After all shape checks,
the emitter may reuse a contributing owned array whose length equals the
final length, reference count is one, and pointer differs from every other
array parameter (including unused/borrowed parameters). Immortal empty-array
sentinels cannot pass the uniqueness check. A full-length leaf is accessed
at the current index before that index is overwritten; expanding singleton
leaves are never reused. Read-only local aliases remain valid via the result
credit. The selected parameter credit is transferred to the result cell and
its original root is cleared; other owned credits are released at exit.
No capacity or logical length changes are needed. Unsuccessful checks use
fresh allocation. `SIRIUS_ARRAY_FRESH_RESULT` forces fresh allocation without
changing the inferred ABI. This preference can add retain/release work at
shared call sites; eligible integer and floating aggregate-array self-transformations use the
consuming field-region helper described below, including single-column SoA
with a saved-length check when extent preservation is not proven.
Allocation failures are not promised to occur at identical sites.

The native fused branch registers the actual output cell and original owned
parameter cells with the exact ARC auditor, checking the frames at entry,
after result selection and at exit when root auditing is enabled. In-place
execution mutates only a transferred unique allocation, never a borrowed
input. Read aliases do not escape the kernel.
`SIRIUS_ARRAY_UNFUSED_REFERENCE` selects the retained ordinary
MIR emission for differential testing. Independent loan/physical-slot audits
and `--escape-report` use that reference; audit tooling counts excluded fused
kernels separately from excluded SoA sum kernels.

**Verified region outlining:** after raw module verification and before ownership
elaboration, `outline_array_regions` uses decoded operand facts and basic-block
boundaries. A candidate is a contiguous dependency-closed suffix of a numeric
run (at most 25 PCs, including inert Nops), ending in an array arithmetic
operation with at least two contributing operations. Definitions must be
single-write nonparameter slots, with no external reads of eliminated values.
External leaf slots must be distinct from the definitions and lexically live
throughout the region. All intervening non-Nop instructions must be numeric
and contribute to the output; no effects, consuming instructions, other
potentially trapping computations or control-flow edges are crossed. Array
operations in the extracted region keep their original order. Original caller
PCs, lexical points and function IDs are preserved: the helper is appended,
private definitions become Nops and the last arithmetic PC becomes an ordinary
`Call` with the original result slot and external leaves. The module is verified
again if helpers were added. Ownership inference and cleanup then operate on
ordinary caller and helper MIR, and the same expression-DAG emitter can select
native fusion for the helper. No new runtime ABI or MIR instruction is required.
The existing pure whole-function planner remains separate; already borrowed raw
functions and multi-output, cross-block or escaping regions are not outlined.
`--escape-report` disables outlining and native fusion so it describes original
allocation sites. Independent loan and slot checks see the outlined caller and
ordinary helper reference; native helper roots are checked directly by ARC.
The outliner selects the numerical type at each region endpoint in a single
backward scan, so integer and floating regions can coexist in one function.
Outlining may delay input credit reclamation or add a call in the reference
path. Outlined integer and floating helpers use the same guarded result reuse as
whole-function kernels.

**Consuming array-field regions:** before ownership elaboration, an eligible i64
or f64 region may absorb a private nonconsuming `ReadField` selecting an ordinary
array field or SoA column (and its private receiver snapshot, if present) and
the immediately following `SetField` of that same field. All operations lie in
one basic block; the projection and arithmetic result have no outside reads,
and the original receiver is lexically live. Scalar arguments of the matching
numeric type may precede the projected field, but it must be the first
contributing array argument. The region's numeric helper is unchanged.

For ordinary records and SoA, a second ordinary typed
helper accepts the complete owned aggregate. It extracts the unchanged siblings
using `ReadField`, consumes the aggregate at the selected field's final read,
transfers that field credit explicitly into the numeric `Call`, and reconstructs
the result with `MakeRecord` and managed operand transfers. The caller transfers
the receiver when last-use permits and writes back the returned aggregate.
The ordinary consecutive consuming projection optimization can eliminate the
siblings' retain/release pairs. Ordinary record fields can resize; reconstruction
of a multi-column SoA checks the result against the unchanged sibling lengths.
All of this helper's instructions go through the normal verifier, ownership
elaboration, native emission and independent loan/slot audits, even when the
numeric helper is not fused. Shared siblings and snapshots remain protected by
reference counts and the numeric kernel's alias guard. `SIRIUS_ARRAY_FRESH_RESULT`
forces a new numeric result; `SIRIUS_FIELD_RETAIN_REFERENCE` restores retaining
sibling projections; `SIRIUS_ARRAY_UNFUSED_REFERENCE` selects unfused arithmetic.

A single-column SoA cannot validate replacement length by reconstruction alone.
The closed numeric-region outliner proves extent preservation when the selected
field is its only array argument: scalar operands and intermediate arrays
with that same extent cannot change it, even for zero-length inputs. This
conservative proof is independent of native fusion. Other array arguments
may change a singleton's extent through broadcasting. For that case the same
ordinary helper saves the old extent with `ArrayLength` before consumption,
compares the new extent after `Call`, and branches to a diagnostic `Trap` on
mismatch before reconstructing the aggregate. Shape traps inside the arithmetic
retain precedence. The generic `Trap` instruction now carries a diagnostic
message. The private native column wrapper and its reference flag have been
retired; all aggregate helpers are covered by ordinary ownership and loan/slot
verification. The numeric kernel itself remains a separately audited native
optimization. The extent proof is deliberately limited to closed numeric regions,
not general array-returning functions.

For explicit SoA and ordinary records, the ordinary field-array MIR loop is the only emitted reduction path. The shared range proof eliminates bounds checks when the selected storage extent is stable, and the target C compiler can vectorize the resulting typed cell loads. The former explicit-SoA whole-function sum kernel was retired after matched measurements found comparable throughput and vectorization; do not extend narrow source-pattern recognizers without measured benefit. `SIRIUS_ARRAY_RANGE_CHECKED` restores checked access for differential testing, and independent loan/slot audits now cover the ordinary emitted loop directly.

### 8.1 Strategy: lenient, with optional strictness

Array buffers are reference-counted with copy-on-write. Reference counts are non-atomic, and execution is initially single-threaded. Uniqueness analysis removes the count and the check wherever it can prove sole ownership. The count lives on whole buffers, not elements, so the runtime cost is low even when the analysis fails. Compiler-managed buffer reuse and private mutable buffers for building immutable values (such as string builders) use the same machinery.

**Nested updates (proposed).** An update such as `state.items = state.items.append(x)` can run in place only if the compiler moves the child buffer out of its parent for the duration of the update and puts the result back. MIR therefore needs field-level ownership (take a field, leaving the parent partially empty, then restore it), not only whole-binding moves. Where the compiler cannot do this, the runtime uniqueness check and copy remain correct.

**Thread confinement (proposed, D5).**

- Ordinary buffers are confined to one thread, so their counts stay non-atomic.
- A parallel operation (`map`, `filter`, `generate`, reductions) runs in parallel only when its element, result, and captured-value types are flat, with no managed children: scalars, inline records of scalars, and columns of those. Workers read borrowed input columns and write disjoint parts of freshly allocated outputs, so they never retain or release a shared buffer.
- Managed temporaries created inside a callback cannot escape it and stay thread-local. MIR verification can enforce the rule by rejecting `dup` and `drop` of any value derived from an input borrow inside a parallel callback.
- Operations over managed element types run sequentially and report a performance diagnostic, not an error (principle 3).
- Widening the rule later (deep copy at the boundary, or a frozen mode for specific buffers) is a separate decision.

### 8.2 Ownership of everything else

- Owned values use **scope-based deterministic drop**. There is no tracing GC. Cycles cannot form, because there are no mutable shared objects and no escaping closures.
- Drop timing is not observable (there are no finalizers) but sets peak memory. Scope-exit drops are a prerequisite for scratch regions that reset at block boundaries.
- **Regions** (proposed) provide bulk lifetimes: bump allocation for the backing buffers of values the compiler proves do not escape a frame, block, or loop iteration. They are a compiler-internal allocation strategy first; no source syntax is committed. **Pools** (`Pool[T]` with `Handle[T]`, 6.7) are a different thing: a library type over arrays with generation counters, with no lifetime problem. The two should not share a name.
- Region buffers keep ordinary headers, so the runtime must tell them from heap buffers (a flag or sentinel checked on release, or static elision of reference counting for proven nonescaping buffers), and a region buffer cannot grow in place. Proposed (D5, D21): one immortal, non-owned sentinel in the reference-count header serves region buffers, static literals, and frozen `Shared[T]` contents, so a single check on release covers all three. Regions are not exposed in v1; the source syntax and escape rules below stay design notes until measurements justify them.
- If regions are ever exposed (`with frame_region as r`), escape is a copy, not a type error (proposed): a value that leaves the block is copied into the enclosing allocator. Values have no identity, so this changes cost, not meaning. It is reported as a certain-copy diagnostic (8.4) and can be promoted to an error in strict mode. That rank-2 scoping needs no lifetime syntax is a design goal, not a guarantee, until D21 settles how region-allocated values pass through callees and parameter conventions.

### 8.3 Parameter conventions

- Each function parameter is inferred to be **borrowed** (read only) or **consumed** (the callee may reuse its storage in place, so the caller gives it up). Parameters stay immutable in source (section 4); consumption is what lets `var local = param` be a move.
- The convention is stored in the module interface so separate compilation works (section 11).
- Conventions are inferred from function bodies, so a body edit can change the interface (proposed handling). Interface fingerprints must include conventions (D31), and a change that adds a copy at a caller should be visible through the diagnostics of 8.4 rather than silent (D3).
- **Inference only (proposed, D3).** Monomorphization already specializes per concrete types, so a convention is a property of each specialization's body, and no uniqueness polymorphism is needed. Recursive groups start with every parameter borrowed and iterate to a fixed point. An `Fn` value does not encode ownership conventions. Dynamic calls borrow by default, with adapter retains for consuming parameters, or transfer a proven last-use credit under the conditions below. Whether exported signatures may carry an explicit convention annotation to freeze the interface stays open.
- If escaping closures are ever added, closures that capture consumed values are call-once.

### 8.5 Shared data

- `Shared[T]` is the single opt-in form of shared ownership. It holds frozen, immutable data (assets, level geometry, lookup tables).
- It is reference-counted and readable from any thread. Its count is the one atomic count in the language (proposed, 8.1): reading through a `Shared[T]` borrows and touches no count, and only storing or dropping a `Shared[T]` handle does an atomic retain or release.
- Retaining an ordinary buffer inside frozen contents (for example storing `shared.name` in a local) would mutate a non-atomic count reachable from other threads. Proposed (D5): mark frozen contents immortal with the shared sentinel of 8.2, so retain and release on them are no-ops and cost the one flag check the release path already performs. Copy on extraction remains the fallback if that check proves too costly.
- It is the only place reference counting is visible in the language. Cycles through it are impossible because the contents are frozen.

### Functional lowering and library representations

`Fn` descriptors are canonical ordered parameter/result signatures over
supported concrete runtime types. A function reference is a non-owning 64-bit module-local function
identifier. Typed `FunctionRef` and `Invoke` MIR validate signature and
argument compatibility; a C11 switch dispatcher for each invoked signature
uses only verified address-taken functions. The module verifier checks purity
transitively for every referenced function. No function identity participates
in type interning, and no function handle has ARC traffic of its own.

Before ownership and numerical region planning, the callback pass identifies
slots with a single static definition (including known entry parameters),
propagates references through copies, rewrites known invocations to direct
calls, and caches specialized callee clones by original function plus known
argument identities. Recursive instances reuse the cache. A 64-clone / 8192
instruction bound retains ordinary dispatch when exhausted. The original
functions remain valid dynamic fallbacks. `Invoke` returns an owned result.
Known invocations become ordinary `Call` instructions before ownership inference.
Dynamic invocations borrow by default: each dispatcher case retains arguments
for the selected target's consuming parameters and passes borrowed arguments
unchanged. `Fn` identity does not encode ownership conventions.

Last-use analysis can attach the same `OperandOwnership` position metadata used
by `Call` and aggregate construction to `Invoke` (position zero is the handle,
not an argument). A transferred slot must be owned, dead after the call, distinct
from the result, have managed children, and occur only once with no implicit
loan dependency. MIR verification independently checks these requirements.
Typed dispatch helpers are generated only for used signature/position sets.
The caller clears the moved cell; each selected case passes the credit directly
for consuming parameters or keeps it in dispatcher-owned storage for borrowed
parameters, releasing it after the call. Explicit dynamic transfers do not
constrain target parameter inference. Repeated slots and borrowed/live arguments
retain the ordinary adapter path. No new runtime representation is required.

MIR loan auditing captures each nontransferred ownership-bearing operand at the
original `Invoke` site. A dispatcher-owned credit lent to a borrowing target
has a temporary typed ARC root range and a local loan token anchored to its
argument cell. The dispatcher forwards the selected target's borrowed tokens
in parameter order, checks and frees local and original tokens before dropping
its retained credits, and returns the owned result before the caller stores it.
Only dispatcher-owned borrowed arguments are registered in the temporary ARC
frame: consumed credits belong to the callee, and nontransferred credits remain
in the caller. ARC and slot verification account for transferred inputs as
consumed. Escape reporting conservatively marks both borrowed and owned call
exposure for managed dynamic operands. The [dynamic fold benchmark](../benchmarks/ownership/README.md#dynamic-callback-accumulation)
compares allocation counters with a known callback. For a uniquely owned,
preallocated accumulator and a consuming selected target, transfers remove the
per-iteration CoW clones even when other compatible targets borrow; shared
backing still requires copying.

Named generic signatures carry a flat, prefix-ordered arena of type patterns.
Fixed leaves are canonical type IDs; variable leaves are declaration-local
indices, and aggregate nodes describe type applications. This is not a
runtime descriptor extension. Matching a call's concrete arguments binds
variables consistently and materializes the declared result in the canonical
type table, or requests concrete-body inference for an omitted result. A selected body gets concrete parameter bindings and a local type
namespace for the same variables. The declaration signature remains unchanged
throughout checking, including recursive calls; only the checked instance
published to lowering carries its concrete signature, stored as a single entry
with `Checked.signature_base` preserving its defining-module index. The
full-module signature array is not cloned per selected instance. Result-only
and failed checks retain the declaration table without publishing an instance.
Both named and blind
instances reuse the existing defining-module/argument-ID specialization cache.
`Std.Functional.map` uses this path with `Array[R]` construction; no
`ElementwiseCall` or callback-specific type query is needed. Contextual generic
function references also reuse the same result worklist and specialization cache;
see [contextual references](generics.md#contextual-generic-function-references).

Module declaration preparation is separate from checking concrete bodies.
The linker registers one immutable declaration environment for each module with
generic templates or omitted ordinary results and reuses it with the current
append-only type table. Once an ordinary-only module has been checked, lowered
and exported, its resolver environment payload is released. Modules with
templates retain their defining namespace for late specialization. Stable
slot IDs and persistent result keys remain. An ordinary-only module uses a
local array indexed by declaration ID for omitted result signatures and active
resolution markers; that array is discarded with the environment after its
concrete exports have been published. Generic results (including those demanded
by the ordinary module) and results needed by retained template environments
stay in the persistent signature cache. The CLI passes the validated postorder
unit array directly to `lower_units`, whose local indexed replacements release
processed source units rather than holding a borrowed graph until linking ends.
Ordinary modules can release their parsed payload before later modules are
lowered; template environments retain the source needed for late specialization.
If a caller retains a graph snapshot, CoW preserves its units. The loader still
parses the complete graph before lowering, and retired location metadata remains.
Matched self-compilation and multi-module profiles show lower peak requested
heap, not a streaming loader or a bound on process RSS. Semantic call requests carry effective argument types
and source origins; the reachable MIR worklist uses these requests after
pruning to assign concrete function IDs.

Omitted ordinary and generic results are inferred with the concrete checker,
not a second symbolic rule engine. Both result-only attempts and concrete
selected-body checks use function-local node, type, reference and parameter
storage. `Checked.node_base` maps absolute source IDs to checked-array offsets
without rebasing syntax operands, scopes, fact maps or specialization requests.
The full-module checker uses base zero. An unresolved dependency suspends
the attempt; an explicit depth-first worklist resolves it and retries only
that body. Repeated suspensions can resume from one transaction-local body
checkpoint, retaining lexical and semantic prefix facts but not a type-table
or resolver snapshot. The two mutable i64 prefix arrays (types and references)
are held separately from the borrowed continuation and transferred to the
checker through ordinary inferred ownership; the worklist releases its old
credits before resuming. The first suspension and nested jobs while a checkpoint
is occupied replay normally. Active signatures detect recursive inference cycles, while cached
signatures avoid rechecking completed dependencies. There is no native checker
nesting limit. The inferred generic and reachable MIR budgets remain independent
128-instance limits. The resolver publishes updated types and results only on
success; an error rolls back the transaction. Successful ordinary result
checks contribute their node rewrites, types, references, conversions,
constructor/match facts and call requests to one module-local checked arena.
The ordinary module check skips those completed bodies and fills the remaining
body intervals, preserving source-order requests for lowering. This arena
is temporary, not a persistent instance or type-table cache. Generic bodies
are still checked again for lowering, but only within their selected node
interval. The selected concrete signature is also body-local. The declaration
table and defining-module metadata remain module-wide during checking; this
does not eliminate all module-size-dependent work. Bounded resumption reduces
repeated prefix work without retaining a full chain of suspended bodies.
Named generic parameters replace the removed provisional callback-result query. See [specialization assessment](generics.md).

The target specializes higher-order calls and inlines callbacks without heap closure allocation. Under the D2 proposal, a scoped closure is specialized on its body or passed with a stack-allocated capture environment. Purity inference can be a hidden per-function bit; `Fn` values need no runtime purity flag. Specializations are cached by concrete signature; different record layouts receive separate specializations. Monomorphization enables SoA and transparent layouts at a code-size cost.

The array optimization target fuses expressions such as `a * b + c` into a single loop with no temporary arrays. Elementwise conditionals may lower to masked selects. `map`, `filter`, `reduce` and any adopted comprehension fuse across inlined calls. `reshape` may share storage; transpose initially copies. The eight virtual lanes proposed in D16 are intended to hide FMA latency while preserving the same reduction tree on different hardware. These transformations must preserve the design's shape, ordering, trap and numeric semantics.

A candidate library dictionary uses a key column, value column and `u32` index table. `Dict` requires structural key equivalence and order-independent content equality, not any physical iteration order; dense entry storage may preserve insertion order internally without promising it. A separate deferred `OrderedDict` must preserve insertion order independently of its hash index. Neither collection commits the language to a specific representation. A private unique array can implement a string builder.

The proposed D31 interface hash includes exported signatures, canonical descriptors, parameter conventions, layouts and compile-time results; a separate implementation hash covers private details. Compiled libraries are deferred; the intended design carries packed AST bundles for exported generics, including the context needed for downstream specialization, and provides hooks registering compiled contents. The bundle format, registration mechanism and ABI require further design. Do not treat the removed compiler's package format as supported or required for compatibility.

Longer-term implementation possibilities include more precise FBIP and ARC optimization, advanced fusion and SIMD, code deduplication, and alternate native backends or JIT only with supporting measurements. These are not scheduling priorities; see [TODO.md](../TODO.md).

### Compiler and backend plan

#### 13.1 Pipeline

1. Lexer with INDENT and DEDENT tokens (tabs only).
2. Recursive-descent parser to an AST.
3. Name resolution and type checking (HIR), including constraint resolution.
4. Monomorphization, with specializations cached by concrete type signature.
5. Lowering to a **typed middle IR (MIR)** with explicit `dup` and `drop` operations.
6. MIR passes: SoA lowering, fusion, uniqueness analysis, auto-boxing.
7. C11 emitter, kept deliberately simple.

The middle IR is the key structural decision. Parsing is a small fraction of the work, and the hard parts all run on the IR.

#### 13.2 MIR interpreter

##### Partial MIR interpreter

`src/mir_interpret.sirius` executes typed MIR prepared by the same default
`mir_pipeline` used for native C emission. It does not emit C.
`./sirius --interpret path/to/file.sirius` runs the single-file lowering path;
`./sirius --interpret-modules source-root Entry` uses the ordinary source graph
loader and linked specialization path. Both prepare and verify the resulting module,
then reject
unsupported instructions/types before producing output. The verifier remains
shared with the native backend. Compiled artifacts are not supported in this mode.

The execution domain includes `i64`, `bool`, `f64`, strings, enums, optionals,
tagged unions, dictionaries, recursively nested inline records and ordinary rank-one arrays
nested through array elements or record fields. Values use preorder scalar/aggregate
nodes with subtree sizes, array lengths and active optional/union tags. This representation contains **runtime data only**: canonical
`Types.TypeTable` descriptors define field order and element types, and the
shared typed MIR verifier remains responsible for instruction legality. The
interpreter represents projected subtrees as shared views, so projecting a column does not
copy its elements; a view may retain the enclosing node buffer until dropped.
Elementwise operations traverse operands sequentially and build a single result
buffer. Updates preserve snapshots by constructing or copying the affected value.
The representation does not model C layout, native buffers or ARC counters. Record construction,
copies, field reads/updates and calls use Sirius value semantics, preserving snapshots
when another record copy changes. String literals, concatenation, formatting of
scalars and optional integers, length, comparison, slicing, prefix/suffix tests and text
output are implemented. Scalar arithmetic/conversions/comparisons, integer
bitwise operations, jumps, short-circuiting, local loops and recursive calls
remain supported. Trap cases include division by zero, signed division overflow,
invalid shift counts, and nonrepresentable f64-to-i64 conversion. Integer
operations use Sirius's wrapping semantics; floating constants are decoded
from the already-rounded IEEE-754 binary64 MIR bit patterns, including signed
zero, subnormals, infinities and NaNs. Floating NaN payload bits are not
preserved because the language has no user-facing bitcast or payload operation.

Array construction, length, signed checked reads, functional append,
copying, in-place local replacement, and capacity construction are supported;
copy-on-write snapshots follow from Sirius value semantics of the evaluator
arrays. The capacity argument is checked for negativity and blatantly oversized
reservations, but no backing storage is reserved by the interpreter; ABI-sized
capacity overflow checks are not yet modeled exactly. Arrays of records containing
arrays, nested arrays with variable-width elements, and array-valued record field updates are supported. Shared
`IR.field_update_type`, `Types.field_path_type` and canonical field descriptors
are used for typed projection and in-place local update semantics; value
navigation walks recorded subtree sizes without duplicating type layouts.
Optional indexing (`[?i]`) produces present/absent interpreted values. Enum tags,
optional constructors/copies/defaults/unwraps, union construction/copies/index
and tag tests (including grouped matches), and single/grouped payload field
projections use shared typed MIR and `Types.TypeTable` for descriptor identity,
variant order and payload fields. `IR.RewrapValue` recursively converts supported
record-to-union, optional and array values; no second type checker or runtime
layout description is introduced. Equality recursively covers optionals and
unions, including managed payload snapshots. Dictionary entries use key and value
subtrees, with linear lookup and independent value snapshots. Construction, insert
and replacement, checked and optional lookup, length, iteration, field updates,
recursive conversion and order-independent content equality are supported for
both `i64` and string keys. Iteration order is unspecified and may differ from
native C; tests compare order-independent results.
Named noncapturing function values store verified module-local function IDs;
indirect calls use the same value argument and execution path as direct calls.
They may be stored in supported aggregates and retain snapshot semantics.
Explicit SoA values use the same record-of-columns storage and ordinary MIR
operations as native compilation; the shared preparation inserts any required
column-length checks before execution.
String byte lookup and substring search return interpreted optionals, and join
reads ordinary string arrays, including snapshots and empty arrays. These
operations use the same byte-oriented string semantics as native execution.
Arguments are supplied by the interpreter driver, with the source path or module
entry as `argv[0]`; text file operations use the compiler's ordinary runtime.
Rank-one integer and floating arithmetic, `fma` and named scalar maps validate the
full broadcast shape before evaluating any cells. Singleton operands broadcast
to zero-length arrays; checked integer arithmetic and callback traps propagate
from the first evaluated cell. `fma` uses the same single-rounding operation as
native code for both scalar and array results.

A preflight pass rejects `inline C` blocks and `extern C def` declarations
before any program code runs. Each external declaration lowers to a wrapper
containing `IR.ForeignCall`, which is not executed by the interpreter; ordinary
Sirius calls and built-in I/O have separate supported MIR instructions. The
preflight also rejects unsupported slot types or instructions and checks the
entire prepared module, including unused functions.
String values (including in records) rely on the compiler's ordinary immutable
string implementation; the interpreter executes ownership-rewritten MIR with
value semantics and does not model native ARC. The evaluator preserves array CoW
results, but does not model native buffer uniqueness, capacity or ARC/drop.
More collection shapes and their lifetime audits remain
future work. The runner has explicit safety limits of 128 nested calls and 1,000,000 instructions per call, reporting a capability error
rather than changing language semantics. All limits and unsupported cases are
interpreter limitations, not restrictions on native programs.

`tests/test_rewrite_mir_interpreter.py` compares source programs executed by
`--interpret` against native C11 emission, and tests traps,
unsupported operations and invalid sources. This remains a partial executor;
a REPL, compile-time staging, artifact formats and mixed native/interpreted
execution remain future work. C interop remains native-only under D33.

The interpreter and native output share MIR transformations, so their comparison
checks execution and C emission but cannot independently validate those shared
transformations. The interpreter is not yet a REPL.

#### 13.3 MIR execution modes (design target)

Typed MIR shares Sirius value semantics across native C11 output, unrestricted compile-time interpretation, saved-MIR runtime interpretation, and eventual mixed native and interpreted calls. Compile-time evaluation is pure by default; effects (I/O where the host supports it) require an explicit per-package opt-in (accepted, D28), because effectful compile-time code can make builds non-deterministic and its results unfingerprintable. Arbitrary native C is not an interpreter operation. The syntax and staging of explicit compile-time execution are unresolved.

Portable library metadata must expose exported type and signature identities and packed AST bundles for downstream specialization of generics. Compiled libraries are intended to register their contents for both compilation and interpretation; calls from the interpreter require adapters to the compiled Sirius ABI. Sirius native/interpreter ABI compatibility does **not** imply C FFI layout compatibility. Artifact formats, registration, call adapters, host/target distinctions and staging remain design work (D28–D33).

The scalar native FFI boundary is implemented in the source frontend and typed
MIR. The parser retains only raw token spans and a scalar presence flag;
`Parser.native_blocks` materializes the slices at lowering, and `IR.Module`
carries them through emission preparation. Source graph linking collects each module's
blocks once in postorder. `extern C def` enters the ordinary signature table,
then lowers to a typed scalar adapter with a `ForeignCall` and `Return`.
The ordinary call ABI, liveness and ownership verification apply to the
adapter; the foreign instruction accepts only valid scalar slots and a C
identifier. The backend emits file-scope C prototypes and direct-call bridges
before generated Sirius functions, converts word-storage `i64` to signed
`int64_t` at the C boundary, and lets the C compiler/linker check the native ABI.
No runtime callback dispatch or effect inference is added. Named scalar foreign functions can be lifted by `map_intrinsic` or ordinary library `map`; mapped callbacks remain
fusion boundaries pending trap-preserving optimization. The trusted purity
contract is in the [design](../LANGUAGE_DESIGN.md#131-c-interop-d33).

#### 13.4 C backend requirements

| Concern | Setting |
| --- | --- |
| Signed overflow | `-fwrapv`, or emit unsigned arithmetic |
| Floating point | `-ffp-contract=off`, never `-ffast-math` |
| Diagnostics | Emit `#line` directives so C errors map back to source |
| Windows users | Bundle `zig cc` or clang (Zig's C toolchain is optional elsewhere) |

Proposed (D30): retain the C backend while array kernels and ownership analysis mature. The MIR interpreter is the fast-iteration backend; consider Cranelift only if interpretation is too slow, and LLVM only if release benchmarks justify it.

#### 13.5 Bootstrap and self-hosting

The active compiler is written in Sirius, with a committed generated C seed and an independently reproducible native fixed point. The original Python bootstrap and legacy compiler are historical, not build dependencies. Python remains build/test tooling. See [tooling](TOOLING.md) for seed regeneration and validation.

The compiler-authoring subset needs only enough syntax, collections, strings, types, specialization and I/O to express the compiler. Do not make unrelated language features prerequisites for self-compilation. Compiler workloads favor arenas and handles; avoid introducing language features solely for compiler convenience.
