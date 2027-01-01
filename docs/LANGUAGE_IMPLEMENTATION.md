# Sirius — Language Implementation

The self-hosted compiler emits C11 and runs verified MIR in a partial interpreter. See the [implemented subset](LANGUAGE_SUBSET.md) for current language behavior, [design](LANGUAGE_DESIGN.md) for targets and [runtime](../runtime/README.md) for the C ABI.

## Architecture and status

`lexer.sirius` → `parser.sirius` → `semantic.sirius` → `lower.sirius` → `mir_pipeline.sirius` → `emit_c.sirius`. `modules.sirius` links acyclic source graphs; `escape.sirius` supplies optional backing-allocation reports. All are in `src/`. The compiler verifies typed per-function MIR and produces native C. The independent C seed is in `bootstrap/compiler.c`. The removed compiler's interpreter and portable artifacts are not supported by this compiler. A partial MIR interpreter for scalar, string, named function, enum, optional, union and recursively nested record/array/dictionary values lives in `mir_interpret.sirius`.

The MIR implementation uses acyclic, explicit module imports. `types.sirius`
contains canonical types, interning and type validation; `ir.sirius` contains
logical instructions, function/module records and shared instruction helpers.
The remaining modules separate the following responsibilities:

| Modules (`src/`) | Responsibility |
| --- | --- |
| `identity`, `function_symbols`, `literal_symbols` | Framing and bounded fingerprints; graph-independent function symbols and static literal identities |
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

## Native logical loan auditing (experimental)

`mir_audit.sirius` plans direct borrow reads, logical writes and consumes, projection origins, borrowed operand positions and lexical exits from final verified MIR. Under `--loan-audit`, the emitter tracks physical cell generations independently of logical loan IDs. Origins and caller-token snapshots check copied references without adding credits. Tagged projections select the active payload. [Runtime checks](../runtime/README.md#experimental-mir-driven-loan-audit)

## Independent physical occupancy checking (experimental)

`--slot-audit` annotates dense default or combined-drops C with logical operands, CFG edges, initialization, clears and return roots. Stripping the comments reproduces ordinary C. The checker recovers the logical-to-physical map from ordered storage occurrences in corresponding reused C, including repeated operands. It checks declared types and one-to-one dense coverage, ignoring audit-only initialization.

An independent forward worklist merges possible occupants (uninitialized, empty or logical IDs) at joins and revisits loop headers. Reads must see the required occupant on every incoming path. The checker rejects overlapping effects, lost owned values, bad consumes and cleanup errors. It relies on decoded logical effects, dense emission and helper contracts. ARC, loan audits and MSan cover different properties. [Commands](TOOLING.md#ordinary-emission-checks)

## Static string literal pool (experimental)

`--static-literals` names each distinct verified `StringConstant` byte string with a versioned content fingerprint and rejects collisions before emitting C. The emitter substitutes individually named static descriptors for heap constructors with ordinary ownership MIR, and registers each immortal leaf for auditing. Equal bytes in the linked program share one descriptor; references remain stable when other literals move. Declaration and registration order still follows the linked program. Use the same `SIRIUS_STATIC_STRINGS` ABI in both C units. This option composes with loan and dense slot audits. The escape report is a separate heap-site mode. [Static literal ABI](../runtime/README.md#experimental-static-string-abi)

## Backing allocation report (experimental)

`--escape-report` emits reporting-only comments from final verified logical MIR. Managed slots conservatively carry backing identities, including inline aggregate children. Copies, construction, projections, writes and calls create possible flow edges. Overwrites do not kill edges. A reverse worklist propagates four exposure bits (1 return, 2 borrowed call, 4 owning call, 8 update). Iterative Tarjan SCCs mark potentially repeated sites, including singleton self-edges.

`S_ESCAPE_FUNCTION id name` and `S_ESCAPE_SITE id pc kind extent flags cyclic` identify primary string, array and dictionary allocations. Extent is literal bytes or initial element count (-1 if unknown). `flags` is a bitmask of possible return (1), borrowed call (2), owning call (4) and receiver update (8). Call exposure is conservative. `cyclic` marks a site in a control-flow cycle that can execute repeatedly within a frame. Runtime clones, argument wrappers, file reads and internal allocations are outside site attribution. Flow-insensitive, field-insensitive, intraprocedural exposure establishes neither a lifetime bound nor region safety. Stripped emission matches ordinary C. [Measurement protocol](../benchmarks/escape/README.md)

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

The parser represents named fields, spreads and deletions in a reversed entry
chain. Semantic checking walks them in source order, resolves the final source
of each field and interns the resulting schema through `Types.intern_record`.
Explicit expressions and spread operands execute in source order, including
overridden and deleted values. Lowering reads the selected fields from the
spread snapshots, converts contextual field types when needed, and supplies
the values in canonical lexicographic order to `MakeRecord`. Owned projection
temporaries transfer into the result. Literals use the ordinary verification
and typed ownership helpers; they introduce no nominal type or constructor
label.

Named record patterns evaluate their source once, validate that it is a record,
and expand into ordinary field reads and immutable bindings. Collection loop
patterns read one element per iteration and bind its fields in the loop scope;
the body may shadow those bindings. The ordinary MIR field and ownership rules
therefore apply to selected managed values and snapshots.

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
For differential testing and profiling, explicitly select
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
and byte-identical ordinary C. The `tests/test_loan_mir.py`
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
lifetime is extended. A verified scalar field read of a stable owned record
is total, so it may cross a call or other effect; their relative order and
execution remain unchanged. This does not justify moving calls or potentially
trapping operations, even when a call's effect summary is pure.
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

Lowering converts checked syntax into typed per-function MIR. AST kinds and MIR instructions use exhaustive matches in compiler passes. For grouped matches, `TagAny` verifies distinct nonnegative tags. At four or more tags, emission can select an unsigned bounded range, a guarded positive bit mask over up to 63 positions or a bounded complement for a wide dense group. Other groups use equality chains. The tag bounds precede shifts.

### Verification and storage

`Pipeline.prepare_emission` validates the canonical type table at the raw MIR boundary and reuses it across the ownership and final verification passes. Standalone verifier and analysis entry points validate their own tables. Function IDs, instructions, jumps, operand types, initialization and returns are checked at their respective boundaries. `FlowSlots` packs up to three small operand IDs, spilling other sequences to full-width storage. It preserves ordered direct uses and duplicates ahead of implicit loan owner reads.

The straight-line verifier runs linearly. The CFG worklist intersects definite initialization and unions possible occupancy at block entries, then replays instructions to check operands and derive the sparse cleanup plan. Bitset storage scales with block count and the number of slot words. Loan stability walks predecessors from read-history seeds, sharing a visited bitset and a stack of deferred join alternatives. It tests individual writes, consumes and lexical validity even within a block. Interior instructions have one implicit predecessor.

Dense emission allocates one compatible cell per used logical slot, excluding eliminated or untyped holes. Reuse colors nonoverlapping intervals from verified may-occupancy and backward liveness, including clear writes and loan dependencies. It keeps borrowed and owned cells in distinct groups. Entry and exit boundary extrema come from packed bitset sweeps. Layout uses the verifier's converged owning rows instead of a second forward solver. The candidate mapping is checked while logical IDs remain stable. Only verified interval envelopes and cleanup plans survive. [Frame measurements](../benchmarks/frames/README.md)

Last-use layouts omit clears of proven-empty slots and release only possibly occupied roots at return, excluding the transferred result. Potential owners at joins or backedges remain in cleanup even when dead to value liveness. Proven-empty destinations can initialize directly. A group needs entry zeroing only when a possible owner at a remaining release/replacement is not definitely initialized. Borrowed cells are never zeroed or cleaned as owners. Conservative and standalone scope-drop emission retain full-frame cleanup and zeroing.

### Ownership instructions

Conservative elaboration changes borrowed `ArrayAppend` and `DictInsert` into `DupInit` of the buffer and a consuming append/insert. The receiver is consumed, other operands are borrowed by default and the result is owned. The caller clears the moved cell before storing the result, including same-slot updates. Raw and expanded MIR are verified, with remapped control flow and consumption removing definite availability before any new definition.

Copies and moves elaborate to `Clear` then `DupInit` or `MoveInit`. `Clear` also accepts an empty cell. Strict `Drop` requires an owned initialized value. `DupInit` borrows and retains, and `MoveInit` transfers. Both need an empty destination. Self-copy and self-move are identities. An immediately preceding unbypassable clear or a fresh update temporary consumed on every revisit path can prove emptiness locally. Distinct slots may hold independent credits for the same buffer.

`ReturnTake(input, cleanup_slots)` moves the return credit, clears its cell and ends the current path. Its logical cleanup list contains all owning managed slots in canonical order, including the result slot when managed. The borrow map excludes loans. Sparse native cleanup derives from verified possible ownership and never treats dead-but-owned aliases as empty.

### Direct update lowering and balanced restoration

Fresh values can move into bindings. Variable receiver length/index/get operations borrow directly. A self-update such as `v = v.append(x)` evaluates arguments before a same-slot consuming instruction. Inline paths use typed `FieldUpdate` with `FieldAppend`, `FieldInsert` or `FieldReplace`. An unused append key is canonically `-1`. Updates preserve the evaluated index, the original bounds check and compound RHS ordering.

Inline-field paths share representation and exact reverse-writeback checks across field reads, field replacement and paired growth. Nested self-growth can reuse matching parent extraction when root, selectors and indices agree. Separate source indices must use identical literal spellings or the same unconverted binding. A compound dot-call already has an evaluated path and can reuse it even with an effectful index. Direct indexed self-growth retains the final checked RHS read at its original evaluation point and writes back in reverse. Field-only paths read the old cell directly for compound assignment before evaluating the RHS. Unmatched paths, conversions, chained updates and iteration snapshots keep ordinary value-preserving lowering.

The backend can take a managed cell from unique parent storage when a bounded same-block proof verifies exact restoration. The proof uses decoded direct reads, consumes and projection selectors, independently of audit metadata. It checks at most 48 instructions in either direction. A larger limit found no extra candidates in measured fixtures.

- Match root and complete path and protect index and parent state. SoA column extent equivalence does not imply owning-cell identity.
- Admit selected scalar/string work, local record staging and cleanup before mutation. Consecutive leaf updates may take independent operands, but only verified self-growth consumes and reinitializes the active receiver. No new extraction or general local computation follows the first mutation. No leaf mutation follows the start of writeback.
- For nested extraction, restore enclosing cells in reverse order. A direct loan of an owned record's field may feed its paired indexed extraction and exact consuming restoration. Calls, parent observations, other borrowed operands, alternate entries and ambiguous origins retain the ordinary copy path.

The runtime checks uniqueness and bounds, clears the moved cell and uses ordinary child CoW plus the taking writeback. Shared parents keep the copying path. Exact ARC observes remaining credits and MIR loan audits model early invalidation. `SIRIUS_CELL_RESTORE_REFERENCE` disables the physical move. [Indexed update tests](../tests/test_cell_restore.py) · [Benchmark](../benchmarks/benchmark_indexed_field_updates.py)

### Emission lifetimes

The emitter completes type/helper, prototype and literal prepasses, then releases private verified function rows after writing their fragments. A call signature table survives, caller snapshots retain their contents through CoW, and the final string join occurs after releasing the prepared module. This saves emission overlap. Final generic ID remapping validates every target and rewrites only changed instructions. The specialization worklist also commits only changed rows, skipping template-free graphs.

Boolean short-circuiting uses a conditional-copy instruction to skip the right operand, while both operands are type-checked. `and` binds tighter than `or`. Ranges lower to scalar copies, comparisons and jumps. The flat checked arena and MIR are the current pipeline. [Target pipeline](#131-pipeline)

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

Section numbers and decision IDs refer to the [language design](LANGUAGE_DESIGN.md#14-decisions).

### 6.6 Layout

- Fields are **stored inline by default**.
- A type that contains itself (a list, tree, or AST) has its back-edge **auto-boxed** by a deterministic rule. A diagnostic shows where boxing happened. Proposed semantics (D9):
  - A recursive type is written through a name: a `rec` constructor or union alias whose field types refer to its own name. Within a strongly connected component (SCC) of the type graph, identity is the defining module and name; there are no anonymous recursive structural types. Indirections that already exist (`Array`, `Dict`) need no box.
  - A box is a reference-counted single-element buffer with the same uniqueness check and CoW as other buffers, because persistent updates must be able to share subtrees (5.1). Records without recursion stay free of reference counts.
  - The boxed edges are those that close a cycle in a depth-first walk of each SCC in canonical field order (6.2), with the walk **rooted at the SCC's canonically first type**, so layout never depends on which type a program mentions first or on source order. For mutual recursion `A -> B -> A` the same edge is boxed in every program.
  - No override annotation exists in v1; only the diagnostic format remains open.
  - Dropping boxed structures is iterative (a loop for one recursive edge, an explicit worklist otherwise), so long lists and deep trees cannot overflow the stack. Generated copy and drop helpers stop at a box instead of recursing through it.
- There is no user-facing `ref` or pointer. The design proposes shared immutable values through `Shared[T]` (8.5), and identity through resource and channel handles (6.7, 8.6).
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

### Numerical kernels, fusion and reuse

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
MIR graph walk rejects Sirius I/O and declared impure external calls in callbacks
(including recursive and nested calls), trusting other foreign calls under D33. Arbitrary callbacks remain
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

**Thread confinement and implicit parallelism (D5; not implemented).**

- Ordinary buffers belong to one task at a time and use non-atomic counts. Tasks and channels (accepted, not implemented) carry independent values, with transfer by move or freeze still proposed; see 8.5 below and [design 8.6](LANGUAGE_DESIGN.md#86-tasks-scopes-and-channels-d5-d35).
- A parallel operation (`map`, `filter`, `generate`, reductions) runs in parallel only when its element, result, and captured-value types are flat, with no managed children: scalars, inline records of scalars, and columns of those. Workers read borrowed input columns and write disjoint parts of freshly allocated outputs, so they never retain or release a shared buffer.
- Managed temporaries created inside a callback cannot escape it and stay thread-local. MIR verification can enforce the rule by rejecting `dup` and `drop` of any value derived from an input borrow inside a parallel callback.
- Operations over managed element types run sequentially and report a performance diagnostic, not an error (principle 3).
- Widening the rule later (deep copy at the boundary, or a frozen mode for specific buffers) is a separate decision.

### 8.2 Ownership of everything else

- Owned values use **scope-based deterministic drop**. There is no tracing GC. Ordinary immutable values cannot form mutable shared cycles; proposed channel handles require separate lifetime and cycle analysis.
- Drop timing is not observable (there are no finalizers) but sets peak memory. Scope-exit drops are a prerequisite for scratch regions that reset at block boundaries.
- **Regions** are a possible compiler-internal allocation strategy: bump allocation for backing buffers proven not to escape a frame, block, or loop iteration. There is no source region or lifetime syntax (D21). **Pools** (`Pool[T]` with `Handle[T]`, 6.7) are a separate proposed library type over arrays with generation counters.
- Region buffers need to be distinguished from heap buffers, for example by a flag or sentinel, or through static elision of reference counting for proven nonescaping buffers. A region buffer cannot grow in place. The representation and interaction with static literals and frozen buffers require separate evaluation.

### 8.3 Parameter conventions

- Each function parameter is inferred to be **borrowed** (read only) or **consumed** (the callee may reuse its storage in place, so the caller gives it up). Parameters stay immutable in source (section 4); consumption is what lets `var local = param` be a move.
- The convention is stored in the module interface so separate compilation works (section 11).
- Conventions are inferred from function bodies, so a body edit can change the interface (proposed handling). Interface fingerprints must include conventions (D31), and a change that adds a copy at a caller should be visible through the diagnostics of 8.4 rather than silent (D3).
- **Inference only (proposed, D3).** Monomorphization already specializes per concrete types, so a convention is a property of each specialization's body, and no uniqueness polymorphism is needed. Recursive groups start with every parameter borrowed and iterate to a fixed point. An `Fn` value does not encode ownership conventions. Dynamic calls borrow by default, with adapter retains for consuming parameters, or transfer a proven last-use credit under the conditions below. Whether exported signatures may carry an explicit convention annotation to freeze the interface stays open.
- If escaping closures are ever added, closures that capture consumed values are call-once.

### 8.5 Shared data

- `Shared[T]` is the proposed explicit shared-ownership type for frozen immutable data. Reading through it borrows; storing or dropping a handle manages shared ownership. It is not implemented.
- The design also proposes freezing values crossing task boundaries when they cannot be moved uniquely. Reachable buffers are marked shared with atomic counts; later writes follow CoW. Freezing is one-way per buffer, and nested buffers require traversal. Representation, safe transitions from non-atomic counts, and extraction from nested frozen contents need implementation work; do not assume one atomic count or immortal nested buffers.
- Scopes, tasks and channels are accepted for the first release but unimplemented. Scope exit waits for child tasks; channel operations are impure and closing is explicit. Pure scopes have sequential reference semantics; effectful interleavings are unspecified. Scheduling must release the running-task budget while a task waits. See [design 8.6–8.7](LANGUAGE_DESIGN.md#86-tasks-scopes-and-channels-d5-d35) for the contract and open decisions.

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

### Specialization and result inference

`semantic.sirius` prepares module declarations independently of concrete body checks. Named signatures store prefix-ordered type patterns with canonical fixed leaves, declaration-local variables and aggregate applications. The checker binds runtime arguments and any explicit type suffix, substitutes types into local annotations and constructors, and checks or requests the result. Unannotated parameters specialize independently. The namespace and template signature stay intact for recursive calls.

A concrete check publishes one signature in `Checked.signatures`; `Checked.signature_base` preserves its declaration ID. `Checked.node_base` maps absolute source IDs to body-local node/type/reference arrays while syntax operands, scopes and request origins retain original IDs. Result-only and failed checks publish no substituted signature. This avoids copying the template table per instance. Matched profiling showed less copying without establishing a reduction in peak requested bytes for large unused-template graphs.

A `SpecializationRequest` carries the caller, origin, target, effective argument types and result. The linker resolves local/imported declaration IDs and schedules only origins that survive MIR pruning. Direct calls and function references share the defining-declaration/canonical-arguments cache. Non-inferable named parameters require a key suffix of explicit arguments in declaration order. Fully inferable explicit calls share inferred keys. Runtime arity ignores that suffix. Unused templates are removed before final verification.

#### Contextual generic function references

A concrete `Fn` context fixes the input signature. For unresolved named `Fn` argument patterns, the enclosing call binds concrete arguments first, then resolves pending references with fixed input types. An inferred result may bind further variables. Lack of progress fails the call. Only a complete set of callback facts is committed, so retries do not duplicate requests. Deferred requests may be discovered out of source-node order, and the linker can seek back by origin. The same worklist, remap and MIR signature/purity verification apply to the resulting concrete function IDs.

#### Specialized sum-type patterns

`TypeTable.sum_origins` tracks canonical enum/union IDs and parent IDs independently of descriptor identity, runtime layouts and call keys. Conflicting roots mark an ID ambiguous across modules. Final specialization sees the completed declaration graph, so a later conflict is rejected even if a result was cached earlier. Alias-specific call keys are deferred.

Tag-only set operations use the alias resolver and project selected fields onto subject tags. Grouped sets reuse ordinary coverage, exact payload checks and narrowed binding/tag remapping without building a runtime value or intermediate descriptor.

#### Result resolution and module lifetime

Ordinary and generic result inference use the concrete checker. A blocked body emits a `ResultDemand` to a depth-first worklist. Active keys diagnose recursive cycles, while annotations anchor cycles. The first dependency suspension replays the body. After a repeat suspension, a single transaction-local `BodyContinuation` may retain lexical and semantic prefix facts at the blocked node. Nested demands replay while that slot is occupied. The worklist transfers owned type/reference prefix arrays back to the checker, avoiding measured CoW copies. Resumption uses the current append-only type table and retries idempotent argument conversions. Matched workloads reduced allocations and prefix work with no material peak-memory change. The generic result and reachable MIR instance budgets are independent 128-instance limits.

Ordinary module roots share a transaction for type interning, result caches and checked facts. Successful ordinary checks transfer nodes, types, references, conversions, pattern facts and requests into one module-local `BodyFacts` arena. Ready bits avoid rechecking those bodies and requests retain discovery order. Failures discard tentative state. Generic resolution caches signatures and rechecks just the selected body when lowering. Prior per-function dictionaries and range indices did not justify their cost.

`ResultResolver` retains prepared namespaces and persistent signatures needed by templates. An ordinary-only module uses declaration-indexed scratch when available and retires it with the prepared environment after lowering and export. A second unfinished environment uses persistent storage. The linker consumes the postorder source-unit array and empties processed slots, releasing parsed ordinary units while preserving stable location IDs and caller snapshots. Template environments keep their defining source. The loader still parses the full graph before lowering. [Benchmark protocols](../benchmarks/memory/README.md#specialization-and-inference)

The target specializes higher-order calls and inlines callbacks without heap closure allocation. Under the D2 proposal, a scoped closure is specialized on its body or passed with a stack-allocated capture environment. Purity inference can be a hidden per-function bit; `Fn` values need no runtime purity flag. Specializations are cached by concrete signature; different record layouts receive separate specializations. Monomorphization enables SoA and transparent layouts at a code-size cost.

The array optimization target fuses expressions such as `a * b + c` into a single loop with no temporary arrays. Elementwise conditionals may lower to masked selects. `map`, `filter`, `reduce` and any adopted comprehension fuse across inlined calls. `reshape` may share storage; transpose initially copies. The eight virtual lanes proposed in D16 are intended to hide FMA latency while preserving the same reduction tree on different hardware. These transformations must preserve the design's shape, ordering, trap and numeric semantics.

A candidate library dictionary uses a key column, value column and `u32` index table. `Dict` requires structural key equivalence and order-independent content equality, not any physical iteration order; dense entry storage may preserve insertion order internally without promising it. A separate deferred `OrderedDict` must preserve insertion order independently of its hash index. Neither collection commits the language to a specific representation. A private unique array can implement a string builder.

Linked MIR retains the defining module name for functions, including generic instances, callback clones and outlined numeric helpers, and the defining name and original text for each `inline C` block. Single-file and hand-built MIR use an empty module name. Ownership survives emission preparation and determines body placement in experimental module-split output. Native blocks remain together in graph order, once per loaded source module; retaining the owner does not isolate their C symbols.

`Types.structural_fingerprints` computes compact, versioned candidates for an interned or verified type table in one bottom-up pass. Each candidate uses the descriptor kind, ordered names and child candidates, independent of linked-table numbering. Its four bounded polynomial hashes are deterministic but can collide; they are not security hashes. A collision within one table is an error. When candidates from different tables or persisted data agree, `Types.compare_structural_fingerprints` checks the exact `Types.structural_identity` serialization and reports a collision instead of treating distinct types as equal. Exact checks traverse reachable descriptors and may be cached by a caller that makes repeated comparisons. Neither representation includes sum provenance, compiler version, ABI, compilation options or other facts needed for an interface or build-cache key. Their versioned representations are not yet a persistent cache format.

`Types.reconcile_structural_fingerprints` applies that exact comparison to matching candidates across a complete set of type tables, including types absent from function specialization arguments. It verifies each table and rejects malformed or duplicate candidates within a table. Its caller must supply candidates computed for those tables with the same fingerprint version and include every table in the prospective link; the helper does not authenticate candidate bytes or establish ABI or cache compatibility. Independently prepared graphs need both type and function reconciliation before sharing emitted names. Current emission uses one linked table and does not invoke this helper.

C emission computes fingerprints once for the final verified table after preparation, propagating collision errors before producing C. Aggregate names and type-dependent ownership, equality, collection, ARC scanning, rewrap and invocation helper names use these candidates. Rewrap names include both source and target candidates; invocation names also include the transferred parameter positions. Record and SoA descriptors remain distinct even when their physical fields agree. Type IDs still index descriptors and local storage groups.

Functions carry explicit origin metadata independently of diagnostic names. Ordinary declarations use the defining module and unqualified source name. Generic instances additionally retain the semantic cache arguments: effective runtime parameter types, followed by explicit type arguments when the template has non-inferable variables. Callback clones retain the original function and ordered known/unknown target bindings. Outlined array and column helpers retain their parent, region kind and local instruction boundaries before ownership lowering. Derived origins refer only to earlier functions. Every MIR reconstruction preserves this metadata; hand-built MIR must supply distinct declaration identities within an owner, even when diagnostic names agree.

`function_symbols.build` constructs versioned, length-framed symbol candidates once after preparation. Declaration frames use structural type candidates for specialization arguments; derived frames use already checked parent/target candidates, never graph indices. This avoids expanding transitive origin strings. The shared `identity` module supplies framing and the bounded polynomial fingerprint; emitted function names use `sf1_`, scalar map helpers include the target symbol and FFI bridges include the containing symbol and local instruction position. Duplicate origins, malformed origins and candidate collisions fail emission before any C is returned. These symbols identify origins, not implementations or ABIs: signature/convention changes still require dependency invalidation, and region names may change when their parent body changes.

Native function-value handles derive from a separate versioned fingerprint of each function symbol. Two bounded components form a nonnegative 62-bit word, used both at function references and in typed dispatch cases. Emission checks all handles for collisions and fails before returning C; it does not resolve a collision by assigning an order-dependent replacement. The interpreter retains its verified module-local IDs, and loan-audit frames retain graph-local function IDs. These handle candidates are not a persistent ABI: separately emitted modules must reconcile collisions across the complete linked set before exchanging handles.

`function_symbols.reconcile` checks candidate symbols and handles across a supplied set of verified graphs. For equal symbols it compares the exact declaration, callback and region origin DAGs, including structural identities of specialization argument types, and rejects unequal origins. It also rejects equal handles for different symbols and inconsistent handles for the same symbol. Compared origin and type pairs are reused within each graph pair, without expanding shared ancestors. The caller must supply candidates computed for each graph with the same identity version and include every graph in the prospective link; the helper does not establish implementation, signature or ABI compatibility. Current emission still prepares one linked graph and does not use this as a module-link or cache interface.

### Split emission and incremental builds

Diagnostic MIR IDs remain local to the linked graph. Module-split output places static literal definitions and registration in a link-owned unit and invocation helpers in the dispatch unit. Invocation helpers still depend on linked targets, and callback optimization budgets can change which clones are produced. Stable symbols and handles alone therefore do not make independently prepared module output cacheable. Cross-graph collision checks and the relevant interface and build facts remain to be integrated; the current formats are not persistent cache contracts.

The experimental `--split-dispatch` emission mode writes separate C sources and a shared header alongside the requested output: `output.c`, `output.c.dispatch.c`, and `output.c.shared.h`. Compile both C sources with the same flags and link their objects with the runtime. The sources include the header by basename, so the three files can be moved together. Output basenames containing a quote, question mark, backslash, or control character are rejected. Output writes are sequential; an I/O failure can leave an incomplete or mixed set, which must not be used. Both units receive identical aggregate definitions and helpers, and function and dispatcher symbols have external linkage. Native C blocks, literal descriptors and the entry point belong only to the body unit. Shared headers and generated aggregate definitions precede native C blocks so body-only packing directives cannot change their layout in just one unit. When loan auditing is enabled, the generated units share the pending-call state and site across the boundary; both must use the same audit and static-string flags. This is a whole-program experiment: prototypes, layouts, bodies and dispatch are still generated from one linked graph, and its C names and loan state are not a stable ABI or a per-module cache interface.

Experimental `--split-modules` extends this mode for module compilation. After the same whole-graph preparation, ordinary function bodies are grouped by their retained owner, including specialized and outlined functions. Each loaded source module gets a body file, even if it has no emitted functions. Its filename uses a domain-separated owner fingerprint, with collisions rejected within the graph. The `output.c.modules` manifest maps module names to suffixes of the requested output path; only listed module files belong to that build. Each body unit emits only the map and numeric intrinsic helpers its functions use, once per target or intrinsic kind. Entry-unit foreign wrappers follow the same rule, except that an entry unit containing inline C retains all graph-used numeric helpers before the native blocks, preserving their visibility to arbitrary native code. Helpers needed by the unfused fallback remain available even when a fused kernel is emitted. The main body keeps the entry point, loan state, all native blocks in graph order, and any function containing a foreign call. Keeping those wrappers alongside all native blocks preserves existing cross-module references to C symbols with internal linkage and checks foreign prototypes together. Inline C preprocessor state does not carry into the separate function body files; this experimental boundary is not a general isolation or compatibility guarantee for arbitrary native directives. The required `output.c.literals.c` file holds link-owned static literal definitions and a registration function called once by the entry point, including an empty function when there are no static literals. Equal bytes retain one descriptor; each body unit declares only the descriptors it references. All units must be compiled and linked with the runtime; floating-point units enforce strict numeric compilation. Output writes remain sequential and can leave stale or incomplete files on failure; a successful manifest identifies the current body files. Ownership partitioning is not independent emission: literals, dispatch and optimization decisions still depend on the linked graph. Cross-graph reconciliation, independent literal ownership, native-block placement and cache interfaces remain open.

Function prototypes also stay out of the module-split shared header. Each module body declares the targets of its direct calls and its own map helpers. The dispatcher declares its case targets, while the entry unit declares its dependencies and retains all graph prototypes when native C needs that visibility. Adding an unrelated function or changing another module's map target therefore need not change the module's source or the shared header, although changes to shared types, locally used helpers or graph-dependent emission may still invalidate it.

Before rendering functions, split-module emission scans all prepared function bodies for ordered dependencies on prototypes, static literals, map and numeric intrinsic helpers, rewraps and dispatch declarations, including uses in unfused fallbacks. It plans each unit's first-use resource order and transitive dependencies, literal facts, descriptor closure and storage helper families before rendering C. The renderer independently records direct uses and emission fails if they differ from the plan. Each body emits each resource once after its dependencies; a map helper depends on its target's prototype, and a nested rewrap on its child conversion. Function slot and prototype types seed the descriptor closure, emitted in stable dependency order with their ownership, equality, scanner and collection helpers. Storage and indexing helpers are selected conservatively from the closure's C storage families and placed before the layouts and function resources; this can include an unused helper for a selected family. Floating-point requirements are emitted only in units that need them. Entry and dispatch have separate dependency sets; an entry containing native C retains graph-wide storage helpers, layouts, prototypes, rewraps and dispatch declarations before those blocks. Split-unit MIR audit diagnostics use stable function symbols; loan calls use checked full-width function handles. Aggregate slot names use stable type identities rather than graph numbering. Independent graph preparation and cross-graph reconciliation remain open.

The D31 interface fingerprint includes exported signatures, canonical descriptors, parameter conventions, layouts, effects and compile-time results; a separate implementation fingerprint covers private details. Compiled libraries are deferred; the intended design carries packed AST bundles for exported generics, including the context needed for downstream specialization, and provides hooks registering compiled contents. Persisted interface and bundle compatibility versions change when their format or contract breaks compatibility, independently of compiler releases. Reject non-matching versions without compatibility readers; cache keys separately track compiler changes and other inputs that affect output, and a cache miss causes regeneration. Exact formats, registration and ABI require further design. Do not treat the removed compiler's package format as supported or required for compatibility.

For incremental emission, use the following conservative invalidation contract; it does not define the still-open external interface format. A module implementation fingerprint covers its source and all compiler, target, flag and resolution inputs that can affect preparation. Its interface fingerprint covers exported names and signatures, exact type and function origins, canonical descriptors and layouts, inferred borrow/consume conventions, effect and purity summaries, and exported compile-time values and their inputs. Include the bodies and declaration context of generics or overloads available for downstream specialization or inlining, including private declarations they reach. Until a component is represented and verified, hash its complete source and relevant dependency inputs instead of assuming it is unchanged.

`module_fingerprints` provides experimental in-memory implementation and interface candidates for a loaded source graph. Both currently include every module's exact source and name in graph order, the owner, and an opaque caller-supplied build context, with separate versioned domains and byte-length framing. This deliberately invalidates all modules on any source or ordering change, including private and unrelated edits; it retains generic bodies and potentially effect-changing code without claiming to extract their semantic facts. It rejects empty contexts, parse errors, duplicate names and missing or out-of-order imports. Its bounded hashes are candidates only: matching candidates must be checked against their exact framed inputs, and a mismatch is reported as a collision. The caller must supply all relevant compiler, target, flags, environment, resolution and other external inputs in the context. The helper does not establish that the graph or context is complete, serialize a persistent interface, or authorize cached resolution or independent emission; the split builder does not use it.

For whole-graph C reuse, the split builder's versioned emission record captures the invoked and resolved compiler paths and executable digest, source root and entry, compiler options, requested output path, working directory and a digest of the complete process environment. It passes the captured environment and directory to the compiler. Environment values are kept out of the record. Explicit `--compiler-input` files are fingerprinted before and after emission; the builder rejects detected changes before publication. Reuse is disabled by default because dependencies are not discovered automatically. `--compiler-inputs-complete` is the caller's assertion that the captured inputs completely determine compiler output, including external dependencies and other state. Builds without that assertion cannot populate a reusable record. Native toolchain, target and native flags participate in the native build stages.

The builder requests `--split-modules --record-module-sources`. Before lowering, the compiler writes a temporary `.module-sources` file with byte-length-framed pairs of module names and the source bytes supplied to the parser. Build support validates staged outputs, then the builder checks the receipt against the manifest and compares the recorded bytes' digests with the current source files. It also checks the compiler identity again. A mismatch fails before staging replaces the previous output set. The staging directory is removed and only the digests of the consumed source bytes go into the cache record. Older records miss. A later source edit causes the recorded digest to miss on the next build. The receipt covers the source reads during emission. Builds should use a stable source tree, since the work-directory lock only serializes builds that share that output set.

**Selective C emission after whole-graph preparation (planned).** Checking and preparation run for the whole graph. Function resources, per-unit dependency order, literal identities and facts, map and numeric helpers, module descriptor closures and dispatcher target and layout selection are planned before C rendering. For inline C, the entry unit also plans graph-wide descriptor order, nested rewrap dependencies and function prototypes. Function resources and dispatcher selections are checked against the renderer's uses. Complete the plan before using it for cache lookup, covering remaining graph-wide helpers, native visibility and shared-unit inputs. Check that the refactor preserves split output byte for byte.

Key each C unit on its complete verified inputs, including assigned MIR bodies and instances, referenced identities and layouts, inferred conventions, optimization decisions, the resource plan, emitter version and all output-affecting build inputs. The current prepared graph supplies the resolved facts directly, so this lookup requires no persisted module interfaces. Regenerate a unit if its inputs cannot be fully represented or its cached bytes fail validation. Refresh graph-dependent metadata even on a C hit.

**Independent preparation (planned).** To skip preparation, key the result on the module implementation, imported interfaces, complete requested instance set, inferred conventions, optimization inputs, compiler version, target and flags. Cross-function summaries flow from callee to caller. Recompute affected strongly connected call-graph components to a fixed point, then propagate changed summaries to callers. Include purity, inferred conventions and any optimization facts that callers consume. Specialization requests flow from callers to defining modules and identify the origin, concrete types and callback targets. Changes to requests or callback budgets invalidate the affected emitted instances even if the defining source is unchanged. Private edits may leave dependents reusable only after these facts and all bodies available to them are unchanged. Checking itself remains whole-graph until a separate checking cache implements these rules.

`lower_units` assigns function IDs in graph order and interns types in a shared table. Adding a private declaration can shift those IDs while leaving an imported interface unchanged. Persist enough information to resolve each reference by exact function origin or type identity in the new graph. Remap references throughout cached MIR, including calls, function values, signatures and specialization arguments, and verify the assembled module before use. A stale ID can name a different function with the same signature, so signature checks alone cannot establish identity. Recompute affected results if identity resolution, remapping or verification fails.

Before linking independently prepared units, reconcile their complete type and function origins and descriptors rather than trusting fingerprint equality. Verify symbol and handle uniqueness, literal bytes and ownership, dispatcher signatures and transfer patterns, and the ABI and build-option agreement of every referenced definition. Reject missing, duplicate or conflicting definitions; do not silently reuse a unit with incomplete metadata. The current split builder uses C produced by whole-graph preparation and can reuse that complete C set when its inputs are unchanged; it checks persisted literal, function, dispatcher and selected build-option facts but does not implement independent-emission keys or the remaining reconciliation guarantees.

The in-memory `function_symbols.reconcile_link` foundation checks exact type and function origins, candidate identities, signatures, borrow conventions, supplied effect facts, direct-call dependency metadata, and missing or duplicate function definitions across prospective units. A shared, exhaustive MIR scan collects direct function targets, distinct static-literal uses and dynamic invocations from assigned bodies; `function_symbols.reconcile_static_link` reuses that scan for function and literal checks. `literal_symbols.verify_requirements` checks supplied requirements for the exact bytes and their canonical identities. The emitter uses the same collection and naming logic over all prepared bodies, preserving first-use order and rejecting candidate collisions before generating the pool. `literal_symbols.reconcile_link` checks supplied static-literal definitions and requirements across a complete prospective link. It compares exact bytes for equal candidates, verifies names against those bytes, and rejects duplicate unit entries and missing or duplicate definitions.

`function_symbols.reconcile_static_dispatch_link` adds checks for each assigned MIR invocation's dispatcher requirement, using the exact structural function type and ordered transfer positions. It rejects invalid or duplicate metadata, missing or duplicate definitions, and inconsistent loan-audit settings. Its dispatcher owner supplies its own type table, allowing equivalent signatures with different local IDs. `reconcile_static_dispatch_targets` additionally checks declared cases for every dispatcher definition against address-taken functions in assigned bodies. Its dispatcher function graph contains declarations only; each case must match its signature, name a required function with a linked definition, and agree with other units on origins, handles, ABI and effects. Extra valid cases are allowed. The emitter's `dispatch_plan` derives definition and case metadata from the verified prepared graph; declarations and emitted switch cases use this same plan. The in-memory helpers require assigned, verified bodies, verified effects and literal definitions; they do not inspect generated C or reconcile other build options.

`link_metadata` provides an experimental versioned literal-unit encoding. It frames canonical names and exact values by byte length, retains definition and requirement flags, and ends with a required terminator. Decoding rejects malformed or truncated framing, trailing bytes, unsupported versions, invalid names and duplicate entries; decoded units can be passed to the existing literal reconciliation and MIR requirement checks. Split-module builds write a `.literal-meta` sidecar for the entry C file, each manifest-listed module body, and the literal pool C file. Requirements come from the prepared functions assigned to each body; the pool records definitions. Without static literals the sidecars contain empty units. Build support validates their presence and publishes them before the manifest; the split-build emission cache fingerprints them and regenerates missing or changed sidecars. Before compiling or linking objects, the split builder invokes the compiler's `--check-literal-metadata` command with a temporary versioned, byte-framed path list. The compiler decodes all listed sidecars and reconciles their literal identities, requirements and definitions; an error leaves the previous executable intact. Because Sirius string slices reject boundaries at UTF-8 continuation bytes, the codec rejects values beginning with such a byte, including arbitrary file data that is not valid UTF-8. The check relies on the emitted facts and does not establish that requirements match a body or that definitions match generated C. It is not a complete link manifest or a library interface.

The experimental `sirius-function-unit-v1` encoding is a sequence of byte-length-framed fields followed by `!`. It stores every type descriptor in local order, including ordered labels and physical SoA fields; rebuilding the lookup caches and verifying the table preserves exact structural identities while allowing IDs to differ between units. Each function stores its owner and declaration, callback or region origin, followed by its symbol and handle candidates, effect, definition and requirement flags, ordered parameter types and borrow flags, result type, and direct targets extracted from its assigned MIR body. Callback and region references point to earlier local functions; type IDs and function IDs are references within one unit, not cross-unit identities. Counts and numeric values use canonical decimal spelling. The decoder checks framing, ranges, descriptors, origin graphs, candidates, signatures and dependency requirements. It reconstructs bodies containing only synthetic direct calls so `reconcile_link` can compare decoded graphs and reject missing or duplicate definitions and conflicting facts. Split emission writes `.function-meta` sidecars for the entry and each module body, assigning foreign wrappers to the entry and extracting requirements before MIR bodies are released. The entry also requires the program entry function. Effect facts are inferred transitively over the prepared graph. Empty modules have empty function units. Nonempty units currently repeat the whole prepared graph. Build support stages and fingerprints the sidecars, and the split builder invokes `--check-function-metadata` before compiling or linking. These synthetic bodies are not executable MIR and cannot verify that persisted dependencies match actual code; opaque inline C references are not extracted. The format is not a library interface.

The experimental `sirius-dispatch-unit-v1` encoding stores byte-framed audit mode, per-unit invocation requirements and address-taken function values, or dispatcher definitions and cases. Type and function IDs refer to the accompanying function graph; the dispatcher uses the entry unit's graph. Split emission writes `.dispatch-meta` next to the entry, each body and the dispatcher C file. The build driver stages and fingerprints these sidecars and invokes `--check-dispatch-metadata` before native compilation, passing the selected loan-audit mode. The checker reconciles structural signatures and ordered transfer positions, requirements and unique definitions, audit mode, function identity and ABI, case target signatures and linked definitions, and case coverage for supplied address-taken values. The saved function bodies contain only synthetic direct calls, so the checker uses the separately persisted invocation and reference facts rather than claiming to rescan MIR. These facts do not prove that the emitted C contains the corresponding calls or cases, or that a producer did not omit facts.

Split-module emission also writes versioned `.build-meta` records for the entry, shared header, dispatcher, literal pool and every module body. Each records the static-literal and loan-audit modes selected at emission. The builder stages and fingerprints them, then checks every record against the requested modes before native compilation or linking. Missing, malformed, unsupported or mismatched records fail the check. Ownership and slot reuse policies are not treated as shared ABI settings. These records are producer-supplied facts, not proof of the C or native object contents. Target, runtime version, arbitrary native compiler flags and other ABI-affecting inputs still require a cross-unit compatibility contract; the builder's existing cache keys track its native inputs but do not validate arbitrary externally produced objects.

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

`mir_interpret.sirius` executes the default prepared MIR for both single-file and linked commands. A preflight pass rejects unsupported slot types or instructions across the entire module, including unused functions. It ignores C blocks and reports a capability error when execution reaches a foreign call, including through an indirect or elementwise call; earlier effects remain observable.

Values use preorder nodes with subtree sizes, lengths and active tags. Canonical descriptors supply types and field order. Projection shares a subtree view, which can retain the enclosing buffer. Updates operate on Sirius values and preserve snapshots. Dictionaries use linear lookup of key/value subtrees, with unspecified iteration order. Named function handles store verified module-local IDs. SoA uses the same prepared record of columns as native MIR.

The interpreter decodes rounded binary64 MIR constants, uses the same checked arithmetic and validates broadcast shapes before computing cells. Capacity limits model the host C ABI. Allocation, physical layouts, native buffer uniqueness and ARC are outside this model. Native/interpreter differential tests share MIR transformations and verify execution and emission. [Command limits and supported operations](LANGUAGE_SUBSET.md#reference-mir-interpretation)

Optional string formatting is a distinct typed `StringFormat` case: verification requires an `Optional[string]` input. It borrows that input and produces an owned string. Native emission calls the runtime's length-aware byte formatter; the interpreter implements the same escaping over byte values. Both handle absent values without reading the inactive payload.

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
`extern C impure def` carries an effect flag on `ForeignCall`. On verified MIR,
the purity check builds reverse direct and mapped call edges and propagates
direct effects through a worklist, including recursive cycles. Each function's
summary identifies a reachable directly effectful function, or records that no
effect is reachable. `Fn` and `map_intrinsic` targets must have pure summaries;
indirect `Fn` calls rely on that verified target contract. Summaries are derived
from the current module and must be recomputed after changing calls or bodies.
Ordinary externals remain trusted pure. Calls are retained in program order;
the remaining optimization audit is tracked in M1. Pure named scalar foreign
functions can be lifted by `map_intrinsic` or ordinary library `map`; mapped callbacks remain
fusion boundaries pending trap-preserving optimization. The trusted purity
contract is in the [design](LANGUAGE_DESIGN.md#131-c-interop-d33).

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
