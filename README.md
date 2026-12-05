# Sirius compiler

This repository contains the active self-hosted compiler implemented in
Sirius. [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) is authoritative for intended
semantics; this README describes the **implemented subset**, including temporary
differences from that design. Source and tests establish current behavior.
[TODO.md](TODO.md) tracks the remaining work. The compiler has an independent committed [C seed](bootstrap/compiler.c).
[Historical feature inventory](docs/history/FEATURES.md) and Appendix B describe the removed original compiler. There is no interpreter yet.

## Layout

The former `rewrite/` directory has been promoted to the repository root. The
original compiler and its interpreter are no longer included. The old examples
and standard-library modules are retained as porting material only.

- [`src/`](src/) — rewrite compiler modules, with [`main.sirius`](src/main.sirius) as the entry point.
- [`bootstrap/compiler.c`](bootstrap/compiler.c) — independently regenerable C seed.
- [`runtime/`](runtime/) — independent C11 runtime and ABI for rewrite-emitted programs.
- [`tests/`](tests/) — Python native/ARC/invalid-program regression suites; [`tests/drivers/`](tests/drivers/) contains standalone Sirius IR and frontend drivers.
- [`benchmarks/`](benchmarks/) — Sirius lexer throughput drivers, invoked by `tools/benchmark_rewrite_lexer.py`.
  [Native ownership benchmarks](benchmarks/ownership/README.md) measure accumulation costs before MIR ownership changes (`tools/benchmark_rewrite_ownership.py`).
- [`LANGUAGE_DESIGN.md`](LANGUAGE_DESIGN.md) — intended semantics and unresolved decisions.
- [`README.md`](README.md), [`TODO.md`](TODO.md), [historical reuse notes](docs/history/reusable.md), [feature inventory](docs/history/FEATURES.md) — current behavior, active plan, reuse guide, and original-compiler inventory.

Run `python tools/build_compiler.py` to build the current source graph,
`python tools/test_all.py` for the default rewrite suite, or
`python tests/test_rewrite_match.py` for a single suite.
`python tools/generate_bootstrap.py --check` verifies the independent seed;
omit `--check` to regenerate after source changes. The legacy implementation, runtime and tooling have been removed.

### Test configuration

The regression runner and individual suites require Python assertions (`-O` and
`PYTHONOPTIMIZE` are rejected). Select an executable C compiler with `--cc` or
`CC` (an executable name on PATH or an explicit path, not a command with flags).
For example:

```sh
python tools/test_all.py --cc gcc
python tools/test_all.py --compiler ./sirius --match '*ownership*'
python tools/build_compiler.py --cc clang
```

`--compiler` (or `SIRIUS_COMPILER` for standalone tests) selects the compiler
used for both source fixtures and internal Sirius drivers. The historical
`SIRIUS_REWRITE_COMPILER` environment variable remains a fallback. Override
built drivers are isolated to the test process rather than reused from the
persistent cache. The clean-tree bootstrap test intentionally ignores the
Sirius override so it still verifies the committed seed independently.
The build and seed-regeneration commands always use the committed seed.

For **compiler-process ARC auditing** (as distinct from auditing generated
programs), use:

```sh
python tools/test_all.py --audit-compiler
python tools/generate_bootstrap.py --audit-compiler --check
python tools/build_compiler.py --audit-compiler --output sirius-audit
python tools/test_all.py --audit-compiler --compiler ./sirius-audit
```

The audited build links both the seed/current compiler and every bootstrap
generation with `SIRIUS_ARC_AUDIT`. The runner selects the audited compiler
through the same override mechanism for source fixtures and internal driver
compilation; the clean-tree bootstrap remains independent but uses audited
generations in this mode. A standalone suite can select an already audited
binary using `SIRIUS_COMPILER` and `SIRIUS_COMPILER_AUDIT=1`. The harness
requires a clean audit completion marker on every registered compiler command,
including expected compile errors (exit 1) and usage/I/O errors (exit 2).
Missing markers, credit errors, leaks, crashes and panics fail the suite rather
than masquerading as expected diagnostics. Ordinary compiler builds and
fixture runtime choices are unchanged. Override binaries must support the
current audit completion protocol; older binaries must be rebuilt.

This mode checks tracked heap credit transitions and zero live ARC objects at
normal process exit. It also supports independent heap-edge scans at generated
function boundaries. Enable a scan at the first entry and then every N entries
or returns by setting `SIRIUS_ARC_AUDIT_EDGE_INTERVAL=N` (unset or 0 disables
scans; 1 checks every boundary). For example, on a POSIX shell:

```sh
SIRIUS_ARC_AUDIT_EDGE_INTERVAL=100000 python tools/generate_bootstrap.py --audit-compiler --check
SIRIUS_ARC_AUDIT_EDGE_INTERVAL=100000 SIRIUS_ARC_AUDIT_EDGE_REPORT=1 ./sirius-audit --compile-modules src main output.c
```

The optional edge report writes the checkpoint count to stderr on clean exit;
use it for direct invocations, not suites with exact diagnostic assertions.
Scanners count actual buffer references in arrays and dictionaries, recursively
through records, present optionals and active union alternatives. They check
that every child is tracked and has at least as many credits as incoming heap
edges. Exact equality including live physical stack roots remains open; this
is not a general memory-safety sanitizer. Frequent whole-heap scans are costly,
so use interval 1 for small tests and sample compiler-sized workloads.

`tools/test_support.py` provides shared subprocess and runtime-build helpers;
`tools/build_support.py` checks that successful compiler invocations produce
fresh, nonempty C. Native runtime objects are cached by toolchain, build recipe,
source, headers and flags (plain, ARC-audited and profiled variants remain
separate). Test-specific outputs, diagnostics and ownership counters remain
in the individual suites.

### Native runtime boundary

The compiler seed, compiler and IR drivers use the same runtime. The rewrite C emitter includes `sirius_rewrite_runtime.h` and calls `s_rewrite_init`
in native `main`; link generated C with `runtime/sirius_rewrite_runtime.c`
relative to the repository root. The runtime ABI is unchanged by the relocation. See
[runtime/README.md](runtime/README.md).

### Default ownership optimization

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
No partial-ownership state or aggregate wrapper count is needed. See [measurements](benchmarks/ownership/README.md#inline-aggregate-transfers-december-4).
The transfer families share the same unique-operand and last-use eligibility
checks, including transitive owner reads. Last-use and edge drops share an
owned-slot mask; collecting fallthrough drops visits the existing inputs and
then the destination without copying their operand array. Slot-list remapping,
construction values and dictionary insertion emission also share helpers.
The current explicit `Take` variants and slot-ID lists remain unchanged;
see the [consolidation plan](TODO.md#ownership-transfer-consolidation) for a
staged migration to per-operand transfer metadata.
Managed parameter conventions are inferred across the linked call graph, starting
recursive groups borrowed and propagating ownership demand to a fixed point.
Results remain owned. `BorrowCopy`, `BorrowField` and `BorrowPath` create explicit
non-owning slots with owner dependencies; nested uses keep transitive owners live.
Local loans require a single static definition and a stable owner throughout
the CFG region connecting that definition to all uses, including transitive
uses. Both slots must remain within their lexical lifetimes. Branches without
a later use do not constrain the loan; a loop may refresh it by reexecuting
its definition. Invalidated or unproven snapshots retain ownership. The
verifier checks the loan region and rejects consumption,
mutation and cleanup of borrowed cells. C emission uses separate non-owning
cells, without entry zeroing or exit cleanup. No runtime record reference
count or borrow flag is introduced. Explicit MIR conventions are preserved.
Before last-use analysis, verified `BorrowCopy` chains are propagated to their
nearest surviving same-value representative (owned slot, borrowed parameter or
field projection). Eliminated slots become `NO_TYPE` and their definitions
become `Nop`; lexical coordinates and CFG edges remain unchanged. The pass
rebuilds affected decoded inputs and transitive owner dependencies, preserving
explicit operand multiplicity for transfers. A second pass flattens nested
record projections into `BorrowPath(dst, root, path)`, discarding intermediate
loans only if they have no independent reads. The root is an owned slot or
a borrowed parameter, and paths contain canonical record field indices.
Owned snapshots remain boundaries; root mutations conservatively invalidate
all paths. Final MIR verification independently validates the field types,
ownership and lifetimes. See the [matched measurements](benchmarks/frames/README.md#canonical-field-loan-paths).
Scalar projection scheduling moves a non-consuming scalar `ReadField` before
an earlier owned managed field projection of the same stable record. A bounded
basic-block scan rejects intervening writes, consumption, mutation, destination
reads and jumps. The source must be owned; existing loan-owner dependencies
still constrain last-use transfer. The pass reuses decoded flows and block
boundaries, moving only pure scalar reads (not calls or checks). Scalar lexical
ranges can start earlier to cover the new instruction point; no managed
lifetime is extended. See [measurements](benchmarks/ownership/README.md#scalar-projection-scheduling-december-4).
Parser branch and scope fixups now use direct indexed `FieldReplace` updates
instead of manually detaching and reinstalling their arrays. Interpolation
reads the source through its current state, avoiding a long-lived loan of
an earlier arena owner. Expression parsing records the constructor kind
before advancing. Semantic resolution still updates a separate local arena
and preserves the original parsed snapshot for specialization and errors.
See the [matched measurements](benchmarks/ownership/README.md#direct-parser-fixups-and-short-source-loans).
Name-based primary parsing now commits recognized two-part qualified calls,
so recursive argument parsing does not retain the old arena for speculative
fallback. Ambiguous three-part paths still fall back to ordinary field parsing.
The repeated parser regression through 256 blocks has zero CoW copies;
malformed committed calls preserve the specific syntax error instead of
reporting an unsupported string method.
See [measurements](benchmarks/ownership/README.md#committed-qualified-primary-parsing).
The verification of elaborated MIR shares decoded flow facts with liveness.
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
This mode is experimental and replaces (rather than combines with) default
borrow inference and last-use optimization; temporaries
conservatively inherit lexical ranges. Physical slots are not reused yet.
See the [lexical-drop measurements](benchmarks/ownership/README.md#experimental-lexical-scope-drops-december-3).
See the [edge-drop study](benchmarks/ownership/README.md#experimental-edge-drops-december-3).
See the [ownership measurements](benchmarks/ownership/README.md#experimental-backward-liveness-and-early-drops-december-3): focused dead-alias and
peak-buffer reductions are substantial, but compiler time increased in the
initial same-source comparison. The historical experiments preceded call
transfers and the switch to default last-use optimization; the
[last-use transfer study](benchmarks/ownership/README.md#experimental-last-use-transfers-december-3)
measures subsequent retain/release reductions.

### Compiler I/O and bootstrap status

`arguments()` returns `Array[string]` including the executable name and empty
arguments. `read_text(string)` returns `Optional[string]` (empty files are
present, I/O errors absent), and `write_text(string, string)` returns `bool`.
The filesystem primitives borrow their inputs; read results own their data.
The inherited byte-oriented string and path behavior remains transitional.

R1 (seed-built) now compiles the complete rewrite source graph. The December 1
audit established byte-identical R2/R3/R4 C across Clang and GCC at the default
Linux 8 MiB stack limit. The default inferred-borrow ownership pipeline reaches a byte-identical native
fixed point (3,632,375 bytes after committed qualified primary parsing,
Clang and GCC C11, December 4), SHA-256
`13c6c0f3334b21d346d390d96f346486d1fc928a197dd55e921cdf54bb7a4e61`.
The [matched measurements](benchmarks/ownership/README.md#committed-qualified-primary-parsing)
compare the previous and updated compilers on the same source graph.
The legacy seed cannot compile the current graph (see TODO.md, historical
FieldReplace blocker). That dependency has been removed. The committed rewrite
seed, built with its own runtime, reproduces the same C under strict Clang and
GCC C11 checks. The new clean-tree bootstrap test copies only the rewrite seed,
sources, runtime and Python orchestration into an empty directory, builds the
compiler, verifies the fixed point and executes a generated CoW snapshot program.
Reproduce from the root:

```sh
python tools/build_compiler.py
python tools/generate_bootstrap.py --check
python tests/test_rewrite_bootstrap.py
```

The previous stack blocker is resolved on Linux by compacting generated C
slots by physical storage class. On the same updated compiler source graph,
Clang `-O0 -fstack-usage` reports a reduction in the largest generated function
frame from 6,431,080 to 218,168 bytes. All 61 current regression scripts
pass on Linux/Clang with the compiler-process credit/leak audit enabled
(including the clean-tree bootstrap and focused reruns). Audited generations
reproduce the committed C byte-for-byte; the dedicated compiler-audit suite
also passes on Linux/GCC. Recursive physical-root and heap-edge auditing, and
Windows validation, remain open.

## Design targets versus current implementation

| Area | Rewrite today | Design target |
| --- | --- | --- |
| IR and execution | Checked syntax, flat typed per-function IR, explicit buffer duplication/consuming append and insert, native C11 | Typed HIR/MIR, explicit `dup`/`drop`, MIR interpretation and compile-time execution (§13) |
| Numeric types | `i64`, `bool`; wrapping integer arithmetic | Strict scalar numeric types including narrower signed/unsigned integers and `f32`/`f64`; deterministic floating point (§6.1, §7.6) |
| Arrays | Rank 1, nested arrays, specialized integer storage and generic AoS buffers | Static rank, dynamic shape, SoA columns, bounds proofs, broadcasting, pure transformations and fusion (§7) |
| Ownership | Typed inline aggregate slots, retained string/array/dictionary storage, CoW, explicit buffer receiver transfers, explicit return transfer/cleanup, explicit copy/move overwrite cleanup | Scope-based drop, buffer RC, inferred borrowed/consumed conventions, arenas and copy diagnostics (§8) |
| Dictionaries | Native runtime, `i64`/`string` keys, hash-slot iteration | Library implementation over buffers, structural hashable keys, fixed seed and insertion order (§6.5, §7.6, §10) |
| Equality | Direct array/dictionary equality rejected; nested dictionaries currently compare contents | No dictionary equality specified; nested array comparison is defined, direct array equality remains open (D15, §6.5) |
| Strings | Byte-oriented slicing and storage; limited `str` | Validated UTF-8, code-point boundary slicing, Unicode APIs and `str` for all types (§9, D22) |
| Functions | Direct calls, bounded module specialization | Noncapturing first-class functions, pure functional callbacks with transitive effect checks, structural constraints (§5.5, §6.4) |
| Modules | Linked acyclic source graph; compile-time `i64` constant subset | General compile-time evaluation, re-exports, portable interfaces with layout and parameter conventions (§11, D31) |

This table is a gap inventory, not a commitment to implement everything before
self-compilation. `Any`, runtime reflection, general pointers and GPU execution
are non-goals. Do not assume that old compiler artifact formats or every old
language extension must be restored. Proposed features and open decisions in
§14 are not settled guarantees.

## Source modules and specialization

Source-module loading and initial linking live in
[`src/modules.sirius`](src/modules.sirius), [`src/semantic.sirius`](src/semantic.sirius)
and [`src/lower.sirius`](src/lower.sirius). `import Path.Module alias Local`
resolves modules under `source-root/Path/Module.sirius`. Acyclic dependencies
are checked in source order and linked dependency-first. Private declarations
are not visible through aliases; exported function signatures, record types,
record constructors, enum types, union aliases and integer constants can be referred to from the
importing module where supported. Types share one canonical descriptor table;
function IDs are stable in traversal/source order, not dictionary order.
The source-module CLI is:

```sh
./sirius --check-modules source-root Entry
./sirius --compile-modules source-root Entry generated.c
```

For example, `import Util alias U` permits `U.make(3)` and a
`let value: U.Box = U.Box(3)` for an exported record `Box`.
Exported enum and tagged-union aliases use three-part names for labels:
`U.Color.Red()`, `U.Value.Number(U.Number(3))`,
`U.Color.index(U.Color.Red())`, and match arms such as
`(U.Value.Number | U.Value.Word)(n, text)` when their payload binder types
agree. Index expressions also accept bare module-qualified labels such as
`U.Color.index(U.Red)` and `U.Value.index(U.Number)`, with no runtime payload
construction. This subset requires the receiver and label qualifiers to name
the same defining module (different aliases are allowed), and a two-part
union label must refer to an exported record constructor. Local value bindings
still shadow the argument's import alias. General cross-module label resolution
and three-part bare label arguments are not implemented. A public union's private record alternatives remain matchable via
`U.Value.Alternative`, but private record *constructors* are not exported.
Direct enum calls such as `U.Red()` are also supported when exactly one
exported enum declaration in `U` has that label. Multiple public declarations
with the same label are ambiguous, even if structurally identical; use
`U.Color.Red()` to disambiguate. Private enums do not contribute direct labels.
The defining module's alias environment is retained for generic specializations.
The existing parser restrictions on intrinsic method spellings in two-part
calls still apply. Direct module-qualified patterns (`U.Red`, `U.Number(n)`)
resolve exported enum labels and record constructors, including grouped and
mixed two-/three-part patterns. Enum labels must be unambiguous and compatible
with the scrutinee type; record alternatives must have the matching label and
compatible payload shape, even when ignoring the payload. Private record
alternatives still require the public union's three-part name when qualified.
Imported positional match bindings use the declaring module's constructor
field order; canonical descriptor field order is never substituted.
Imported function calls are statically checked (including nested and
transitive dependencies); exported functions may accept and return records,
arrays, optionals and dictionaries. C emission, ownership and CoW are shared
with the single-file compiler. The original two-argument single-file CLI is
unchanged, and deliberately rejects sources that contain imports.

Module-level `let` supports the bootstrap subset of compile-time integer
constants: signed decimal `i64` literals, references to previously declared
local constants, and qualified references to exported constants in dependencies.
For example, `export let LIMIT = 32` exposes `U.LIMIT` to importers of `U`.
Functions (including generic specializations) see constants in their defining
module; local bindings shadow them. Integer values are lowered into ordinary
IR constants, without runtime globals or initialization. Unused declarations
are checked too. General initializer expressions, non-integer constants,
annotations and forward constant references are not supported yet; `let A = B | C`
continues to declare a union alias in this subset.

The module-linking path supports a first stage of **generic specialization**:
parameters may omit their type annotations and the result may be omitted when
it has a statically determined result rule. For example:

```sirius
# Utility.sirius
export def identity(value)
	return value
export def length(values)
	return len(values)
```

A result may be inferred from a returned parameter (including an imported or
local forwarding call), an integer/string/Boolean literal, `len`, a comparison,
string formatting or string predicates, integer operators, or an addition whose
left operand has an inferable result rule. Parameter-dependent results can also
follow checked index reads (`values[!0]`, including dictionaries) and record
fields (`box.items[!0].name`) across multiple levels. Inferred projection
paths carry field **names**, not physical field offsets, and can be composed
through local or imported forwarding calls. Immutable local bindings can
carry these rules across several declarations (`let item = box.items[!0]`;
`return item.name`). Inference follows source order and respects conditional,
match-arm, and loop scopes, including shadowed names. For parameter-dependent results,
the caller's concrete argument type determines the result type *before*
checking the caller; every instantiated body is checked against that type.
Invalid projected types are diagnosed rather than treated as unspecified
results. Inference also works through forward local function declarations.
Multiple return paths must agree for each instantiated type. Mutable
aliases, explicitly annotated local bindings (which can perform conversions),
local aggregate literals without an inferable rule, and optional/unchecked
index reads (`values[?0]`) still require an explicit `-> Type` in these
cases. Cyclic inferred-result dependencies without an anchored
rule are also rejected; annotate a return type to break the cycle. `main`
still requires the explicit signature `main() -> i64`.

An instance is cached by defining function identity and canonical concrete
argument types; recursive calls of the same signature reuse the instance.
Template bodies are checked in their defining module's scope, including private
helpers and types. The linker removes unused templates before IR verification
and C emission. A conservative limit of 128 new instances per linked program
rejects runaway polymorphic recursion. Generated C is deterministic, and
managed values retain ARC and CoW semantics. See
[`tests/test_rewrite_generics.py`](tests/test_rewrite_generics.py) and
[`tests/test_rewrite_inferred_generics.py`](tests/test_rewrite_inferred_generics.py).

This is **not** general return type inference: arbitrary derived values and
result-dependent recursive inference remain deferred, as do generic
specialization in the two-argument single-file CLI, source-to-source re-exports,
and some constructor/type forms. Even unused generic functions with omitted
results must have a resolvable result rule, but their full bodies are not
checked until instantiated; ordinary concrete functions continue
to be checked eagerly. Modules must form an acyclic graph. See
[`tests/test_rewrite_modules.py`](tests/test_rewrite_modules.py),
[`tests/test_rewrite_linked_modules.py`](tests/test_rewrite_linked_modules.py),
and [`tests/test_rewrite_imported_unions.py`](tests/test_rewrite_imported_unions.py).

## Lexer and executable subset

The lexer with compact integer kinds derived from
`TokenKind.index(label)`. These indices are internal to the rewrite, not
compatible with the existing compiler's serialized codes. Token positions are
byte offsets. Test with `python tests/test_rewrite_lexer.py`.
For paired native lexer timings run `python tools/benchmark_rewrite_lexer.py`;
this does not measure end-to-end compilation.

The current compiler requires one entry `def main() -> i64`. Function bodies accept integer
expressions (`+`, `-`, `*`, `/`, `%`, `&`, `|`, `<<`, `>>`, unary `-`, and parentheses), `let` and `var`
bindings, assignments (`=`, `+=`, `-=`, `*=`, `/=`), integer `print`,
`if`/`elif`/`else`, `while`, early `return`,
`break`, `continue`, `condition else return value` (also `break`/`continue`),
and `for i in start..end`. Guards evaluate the condition once and evaluate the
exit only when it is false. They reuse ordinary branch and exit nodes.

## Enums, unions, matching and equality

Payload-free enums support ordered labels and a dedicated scalar tag type:

```sirius
enum Color
	Red
	Green
	Blue

def main() -> i64
	let red = Red()                  # Color.Red() also works
	let green = Color.Green()
	let index = Color.index(green)   # 1: declaration order
	let fixed = Color.index(Red)     # 0: label without construction
	print(index)
	print(fixed)
	return 0
```

Enums have canonical structural types based on their *ordered* label sequences.
Matching sequences are compatible; reordering labels changes the type. Bare
constructors must identify an unambiguous label. Equality (`==`, `!=`), function
parameters/results, record fields, arrays, dictionaries, optionals and CoW
snapshots are supported. Unlike integers, enums cannot be used in arithmetic
or printed implicitly; use `.index` for an explicit integer representation.
The rewrite compiler sources use direct label calls with typed contexts,
including typed local bindings before enum reassignment for compatibility
with the original bootstrap. This does not change payload-bearing union
construction.
Record-based labeled unions support ordered alternatives and explicit
`Union.Label(record)` construction:

```sirius
rec Meters(value: i64)
rec Feet(value: i64)
let Distance = Meters | Feet

def main() -> i64
	let first: Distance = Distance.Meters(Meters(7))
	let second = Distance.Feet(Feet(8))
	print(Distance.index(first))   # 0
	print(Distance.index(second))  # 1
	return 0
```

The stored tag is the label's **declaration-order index**, even when record
payloads have identical structural types. Payloads are owned inline with the
tagged value, with retain/release for managed fields. Unions work as function
parameters/results, optional payloads, array elements and dictionary values;
copying preserves value semantics and CoW. Union descriptors are canonical for
the same ordered sequence of label names and payload types. Record-to-union injection is contextual: typed bindings, function arguments,
returns, optional construction, array literals/append/indexed updates,
dictionary inserts, and record fields accept a matching payload. A direct
constructor such as `Feet(5)` chooses its declared label even when another
variant has the same structural payload type; a stored record can be injected
only when **exactly one** alternative has its shape. Ambiguous stored records
produce an error instead of arbitrarily choosing a tag. Already-tagged unions
cannot be relabeled by an implicit or explicit conversion.

Record and union aliases resolve in declaration order, so records may contain
previously declared union aliases (`rec Holder(value: Distance)`). Forward or
cyclic references remain invalid. Contextually typed array literals accept
mixed union variants, including nested literals, while untyped literals stay
homogeneous. Converted records are copied into explicit typed union slots;
ARC, branch targets and CoW snapshots are preserved in native output.
Direct `.index` calls also accept contextually injected constructor expressions,
but not stored untagged records (even when their shape uniquely matches).
`tests/test_rewrite_contextual_unions.py` covers success and failure cases.
Already-constructed `Array[T]`, `Optional[T]`, and `Dict[K,T]` values can be
contextually rewrapped to the corresponding union-containing aggregate when
every recursively mapped record type has **exactly one** compatible union
alternative. For example:

```sirius
rec Number(value: i64)
rec Word(value: string)
let Item = Number | Word

def main() -> i64
	let raw = [Word("first"), Word("second")]
	let tagged: Array[Item] = raw
	print(Item.index(tagged[!0]))  # 1
	return 0
```

For a changed array/dictionary element type, conversion allocates a **new**
collection and recursively converts its elements; it is not a constant-time
CoW pointer cast. Optionals recursively convert their present payload and
preserve absence. Live or borrowed sources are copied; last-use owned sources
may move children without changing any observable snapshot. Nested arrays, dictionaries, and optionals may be rewrapped, but
structurally ambiguous stored records and already-tagged unions cannot be
relabeled. Distinct dictionary key types cannot be coerced. The typed
`RewrapValue` IR instruction is checked before code emission and uses
generated C helpers with owned results. Setting `take_input = true` requires
a distinct, managed, owned source with no surviving uses or loans. The runtime
uniqueness check applies at each nested collection; the private whole-buffer
release helpers require all stored credits to have moved and are never used on
shared storage. `tests/test_rewrite_aggregate_rewrap.py` and
`tests/test_rewrite_rewrap_take.py` cover these operations with ARC and
invalid-program checks.
`==` and `!=` compare records, optionals, enums and unions structurally:
records compare corresponding canonical fields, unions compare both their
label and payload, and optionals distinguish absent from present values.
Nested arrays and dictionaries currently compare their contents (dictionary
insertion order is irrelevant), without copying or consuming owned payloads.
Direct array and dictionary comparison remains disallowed. Nested dictionary
equality is a current implementation extension relative to §6.5 of the design;
its intended status needs clarification before broadening it. Ordered comparisons of
these aggregate types are rejected. `tests/test_rewrite_equality.py` exercises
native semantics, invalid programs and ARC; `tests/drivers/equality_ir_test_driver.sirius`
checks typed instruction verification.

Exhaustive `match` is supported for enums and record-based unions:

```sirius
rec Meters(value: i64)
rec Feet(value: i64)
let Distance = Meters | Feet

def length(value: Distance) -> i64
	match value
		Meters(n)
			return n
		Feet(n)
			return n * 2
```

Arms are checked by **label**, not by structural record shape, and every
alternative must appear exactly once. Positional binders follow each record's
constructor field order (the compiler maps them to canonical field storage),
are immutable and local to their arm, and own managed payload snapshots.
A bare tag ignores the payload. The scrutinee is evaluated once; unmatched
runtime tags trap rather than falling through. `match` also supports enum
labels without payload binders. A tag-only group, `Meters | Feet`, shares one
body even when the payload shapes differ. To bind fields across alternatives,
use a parenthesized group: `(Meters | Feet)(n)`. The checker verifies the
binding count for **each** alternative, requires corresponding binder types to
be identical, and resolves canonical field offsets separately for each label.
The shared body runs once for the selected tag and its managed binders own
CoW-safe snapshots. `(Meters)(n)` and `(Red | Green)()` are also accepted;
`Meters(n) | Feet(n)` is not a supported grouped pattern spelling.
Patterns may qualify alternatives with an existing type name, for example
`Distance.Meters(n)` or `(Distance.Meters | Distance.Feet)(n)`. The checker
requires that the qualifier describe the scrutinee's canonical enum/union
type; structurally equivalent type aliases are accepted. Qualified and bare
references to the same tag count as duplicates, including across grouped arms.
Shared binders retain the same positional and ownership rules. Imported
`Alias.Union.Label` and `Alias.Enum.Label` work with linked source modules,
including shared bindings for qualified union alternatives. Only exported type
aliases are accessible; a public union can nevertheless be destructured when
its underlying record declarations are private. Nested field patterns and
wildcard/default arms remain unsupported.
`python tests/test_rewrite_unions.py` covers the native subset and ARC;
`tests/drivers/union_ir_test_driver.sirius` checks type/IR verification.
`python tests/test_rewrite_enums.py` checks enum native execution, invalid
sources and ARC; `tests/drivers/enum_ir_test_driver.sirius` checks enum typed IR invariants.

## Functions, optionals and records

The compiler supports multiple functions with annotated parameters
and results (`i64`, `bool`, `string`, `Optional[T]` for executable payload types, record types, and
recursively composed `Array[T]` annotations over supported element types). It collects all signatures
before checking bodies, so direct calls, forward calls and mutual recursion work
natively. Parameters are immutable locals; functions have
separate scopes and typed slot storage. Checked calls retain resolved function
IDs and result types. The verifier checks call signatures, returns and definite
initialization in every function, including unused helpers. Arguments evaluate
once in source order. C declarations precede definitions. The internal direct-call ABI
passes owned parameters: ordinary calls retain managed arguments at the call
site; the last-use pass can instead select transfer positions on `Call` to
move eligible dead arguments into the callee, at most once per slot. The callee initializes its
parameter slots directly. Call results transfer ownership to the caller. Duplicate declarations, invalid arguments and mismatched
returns fail during checking.
`main` must remain `main() -> i64`; definitions of the builtins `len`, `str`,
`print` and `eprint` are reserved. Calls are currently expressions; standalone
call statements are not yet supported. Checked IR carries a shared `IR.TypeTable`:
type IDs index canonical descriptors, and an `Optional` descriptor contains its
payload type ID. Interning reuses equivalent types, including nested optionals;
there is no separate `OptionalI64` kind or optional bit in a type ID. Verification
checks descriptor/cache consistency and rejects invalid or cyclic payload links.
The compiler consults descriptors to select type-specific optional storage.
Executable optionals can contain scalars, strings, records, arrays, dictionaries
and nested optionals. Present optional values own their payload: copying, calls,
returns, unwrapping and defaults retain managed contents, while overwrites and
returns release them. Explicit optional constructors use `T?(value)` for a present
`Optional[T]` and `T?()` for an absent one, where `T` is a supported type
expression: `i64?(5)`, `Binding?()`, `Array[string]?(names)` or
`Optional[i64]?(i64?())` for `Some(None)`. They evaluate the payload exactly
once, require its type to match `T`, and preserve ownership across calls and
aggregate updates. `Optional[T]` remains the type annotation syntax; `T?`
without a constructor call is not yet valid in annotations. `items[?index]` and `dict[?key]`
return `Optional[T]` without trapping; `items[!index]` and `dict[!key]`
remain checked and trap when missing. Optional values can also be stored
inside records, arrays and dictionaries, including as nested optionals. Record
descriptors contain canonical fields; `Array[i64]` and `Array[string]`
have canonical element descriptors. Dictionary descriptors are canonical for `i64` or `string` keys and any supported acyclic value type.
Run `python tests/test_rewrite_frontend.py` and
`python tests/test_rewrite_functions.py` from the repository root for checking,
native execution, string snapshots and ARC coverage.
`python tests/test_rewrite_types.py` covers canonicalization, malformed tables,
type-table snapshots and optional IDs that differ from the default table,
including native execution, C emission and ARC auditing.

`rec` declarations support `i64`, `bool`, `string`, previously declared
record types, and recursively composed arrays of these types as fields, positional
construction, field reads, local bindings/assignment, and function parameters
and results. Declarations may appear after their uses. Constructors evaluate
arguments in declaration order; canonical layouts sort fields by name. Different
record names and declaration orders share a type when their field names and types
match. Concrete annotations require matching field sets, as in the original
compiler. A `var` record binding supports direct field assignment (`p.field = x`)
and compound field updates (`+=`, `-=`, `*=`, `/=`) for the existing field
types. The root must be a mutable local, not a function parameter or `let`.
Field/index paths such as `outer.inner.text`, `outer.inner.values[!i]` and
`records[!i].inner.text` update copied intermediate values and write them back
to the root. Index expressions are evaluated once; compound assignments read
the selected element before evaluating the right-hand side. Fields are updated in the
binding's owned record slot, with retain/release for replaced strings, arrays, and
nested record values. Other copies retain their previous values. Nested
records, strings and arrays preserve snapshots across copies, calls,
reassignment, loops and early returns. C emission uses typed structs and the
existing string/array retain/release operations. IR verification checks constructors, field indices,
copy and update types and initialization. Nested records must refer to earlier
declarations (cycles and forward references are not supported).
Recursive or forward record references, record literals, constructor bodies,
direct record formatting remains unimplemented.
`python tests/test_rewrite_records.py` covers native behavior,
canonical aliases, constructor order, invalid records and managed-field ARC.

## Arrays and dictionaries

`Array[T]` supports arbitrary acyclic nesting where `T` is `i64`,
`bool`, `string`, a previously declared record, or another supported array
type (for example, `Array[Array[Token]]`). Nonempty
literals (`[1, 2]`), `Array[T]()` for explicitly typed empty arrays, annotations, function
parameters and results, `len(array)`, `.append(value)`, checked `[!index]`
reads, `for item in array`, and mutable local indexed updates (`a[!i] = value`,
`a[!i] += value`, etc.) work through the native backend. Negative indices count
from the end for both checked `[!index]` and optional `[?index]` reads.
An empty literal `[]` takes its element type from an expected array type in an
annotated binding, reassignment to a mutable array binding, typed return,
typed function argument, record constructor, nested contextually typed array
literal, explicit optional payload, or
collection method argument (`.append([])` on `Array[Array[T]]` and
`.insert(key, [])` on `Dict[K, Array[T]]`). The resolved receiver supplies
the argument context before checking its literal, including nested array
literals and contextual union elements. This works for chained calls and
specialized generic bodies, and the original contexts also work for imported
signatures and constructors. Unconstrained `[]` is rejected; there is no
default element type. Plain reassignment uses the existing binding type,
including in shadowed scopes and specialized generic bodies; this does not
yet propagate context from field or indexed assignment targets.
Out-of-range optional reads return `None` while checked reads and writes trap. Array iteration snapshots
its receiver once and binds an immutable element on each iteration. Copies and
function parameters preserve prior values through reference counting and CoW.
`Array[string]` supports inferred nonempty literals (`["a", "b"]`),
`Array[string]()` empty construction, annotations, function calls, iteration,
checked reads and value-preserving append/set operations. Generated C uses the
existing generic `S_Array` storage with copy/drop callbacks derived from the
canonical element descriptor; `Array[i64]` keeps its specialized `S_Array_i64`
representation. C emission derives managed element copy/drop and reads
from the canonical element descriptor instead of enumerating nesting depths.
Arrays of records use `S_Array` with layout-specific copy/drop callbacks. They support
records containing `i64`, `bool`, `string`, primitive-element array fields, and
record-valued fields, positional literals, `Array[RecordName]()` construction, snapshots, append, checked indexing,
assignment of whole elements, iteration, parameters and results. Record-array
reads return owned record values; CoW updates do not mutate other copies.
Mutable arrays also support `tokens[!index].field = value` and compound
field updates on record elements. The index is evaluated once; the element
is read as a value, updated, and written back through the array CoW path.
Generated C retains and releases array values across copies,
function calls and returns.

`Dict[K,V]` supports `i64` and `string` keys, recursively composed record,
array and dictionary values, empty `Dict[K,V]()` construction, `.insert(key,
value)` returning a new dictionary, `len(dict)` and checked `dict[!key]` reads.
Checked reads trap on missing keys; `.get(key)` and `[?key]` instead return `Optional[V]`
for any supported dictionary value type, including managed records and nested
aggregates. Generic native dictionary storage retains/drops managed keys and
values and uses CoW when an earlier snapshot exists. Dictionaries can be passed
to functions and embedded in records or arrays. `for key in dict` iterates
over keys (not values), with owned string keys and a stable snapshot of the
source dictionary even if a mutable binding is subsequently reassigned.
Iteration order currently follows hash slots and is not specified; do not rely on
it for deterministic output. This is a known gap against the insertion-order,
fixed-seed dictionary target (§7.6, §10). Dictionary literals are not yet implemented.
Run `python tests/test_rewrite_dictionaries.py`
and `python tests/test_rewrite_optionals.py` for ARC, snapshots, missing-key
behavior, invalid types and managed defaults.

The empty literal `[]` is not yet accepted; use `Array[T]()` at any
supported depth. Array-valued fields in records can be constructed, read,
replaced and recursively updated, including paths such as
`state.nodes[!i].right = target` and `forest.trees[!i][!j].text = value`.
Generated C reuses generic array copy/drop callbacks. Direct array formatting and general
array methods remain unsupported. Run `python tests/test_rewrite_nested_text_arrays.py` for two-level managed string array ARC and CoW coverage. Run `python tests/test_rewrite_arrays.py` for integer-array regressions
and direct array IR verification, and `python tests/test_rewrite_managed_arrays.py`
for string-element native execution, ARC auditing, invalid program
rejection and bounds traps. `python tests/test_rewrite_record_arrays.py`
exercises record elements, including managed fields, CoW, invalid operands,
function calls, loops and bounds traps.
`python tests/test_rewrite_nested_updates.py` covers indexed record-field
updates, compound operators, snapshots, invalid targets, and bounds traps.
`python tests/test_rewrite_recursive_updates.py` covers arbitrary paths through
supported record and array fields, including ARC, invalid types and bounds.
`python tests/test_rewrite_nested_arrays.py` covers two-level integer arrays, nested CoW updates, record fields, functions, invalid programs, bounds and ARC.
`python tests/test_rewrite_arbitrary_nesting.py` covers deeper arrays,
boolean elements, arrays of records, recursive assignment, invalid types,
checked bounds and audited native ownership.
`python tests/test_rewrite_record_array_fields.py` covers array-of-record
fields in nested records and arrays, CoW updates, invalid programs, and ARC.
`python tests/test_rewrite_composed_records.py` covers array-valued record
fields, records in arrays, calls, aliases, CoW, ARC, invalid types, and bounds traps.
`python tests/test_rewrite_nested_records.py` checks nested record construction,
field reads/replacement, copied snapshots, function frames and bounds traps.
The `tests/test_rewrite_arrays.py` suite preserves integer-array regressions, while
`tests/drivers/array_ir_test_driver.sirius` verifies integer, string, nested integer and record-array IR.

## Control flow, strings and arithmetic

Ranges are ascending and
half-open and bind an immutable local `i`. Bound expressions are evaluated
before iteration; for compatibility with the existing compiler, a bare mutable
upper-bound name remains live (use `end + 0` to snapshot its value).
`continue` advances the range counter before retesting. Every reachable exit
path must return a value matching the function's declared result.
String literals, `string` annotations, bindings, assignment, `+`/`+=`,
comparisons, `len(string)` (UTF-8 byte length), and printing are supported.
`str` formats integers (including minimum `i64`), booleans (`true`/`false`),
strings (unchanged), and `Optional[i64]` (`Some(value)`/`None`).
`eprint` writes integers, booleans and strings to stderr
with a newline, using the same ownership rules as `print`.
Both lower to `Output(input, type, stderr)`; the C emitter chooses the specialized
runtime function.
Single/double quotes and escapes `\n`, `\t`, `\r`, `\\`, `\"`, `\'`, `\0`
work; embedded NUL bytes retain their length. Native string slots own runtime
references, release overwritten values, and are cleaned up on every return.
IR verification rejects mixing string and scalar storage. String `.slice(start,
end)`, `.starts_with(prefix)` and `.ends_with(suffix)` support chaining on any
string expression. Slice offsets are bytes and must satisfy
`0 <= start <= end <= len(text)`; empty slices and empty prefixes/suffixes work.
The current byte-oriented runtime does not establish the design’s validated
UTF-8 and code-point-boundary invariants (§9, D22).
`separator.join(Array[string])` assembles strings in one runtime operation,
preserving UTF-8 bytes and embedded NULs; an empty array produces an empty
string. The separator is inserted only between elements.
`python tests/test_rewrite_join.py` covers native execution, managed
argument ownership, CoW, malformed calls and byte behavior.
String `.byte_at(index)` and `.find(needle)` return `Optional[i64]`; inferred
or annotated optional bindings support copying and assignment. `optional or fallback`
evaluates its fallback only on absence, including when a present payload is zero
or false; fallback must have the optional payload's type.
Byte indices outside the string return absence; search returns the first byte
offset, with zero for an empty needle. Postfix `optional!` unwraps or traps on
absence. `let value = optional else return expression` (also `var`) unwraps
on success and evaluates the return expression only on absence. The new binding
is visible after the statement; its annotation describes the unwrapped payload type.
`f"...${expression}..."` and `f'...${expression}...'` evaluate embedded
expressions once from left to right and insert their `str` representation.
Nested interpolation, quoted strings and ordinary expressions work inside `${}`;
`\${` escapes the marker. Other braces/dollars and ordinary strings stay literal.
Expressions retain the surrounding scope and original source positions. Strings
remain single-line, without inline format specifiers. Interpolation lowers to
formatting and ordinary string concatenation, with the same ownership rules.
The typed lowering pass fuses nested string additions within a single expression
(including interpolation) into `StringConcatMany` with at least three operands.
Leaf expressions still run left to right, and optional defaults remain lazy.
The runtime borrows the evaluated strings and allocates one result byte buffer;
no managed operand array is allocated. Two-operand additions retain their
binary implementation, and separate statements are not fused.
Direct optional printing remains unsupported.
`str(Optional[T])` is currently available only for `T = i64`. The general
recursive formatting contract in §9 is a target, not implemented yet.
Scalar-only C
programs need no string slots.
Boolean literals, bindings, `not`, printing, and scalar comparisons can
supply conditions. Nested blocks have local scopes.
Integer addition, subtraction, multiplication and negation wrap modulo 2^64.
Division truncates toward zero; remainder has the numerator's sign. Both trap
on a zero divisor or minimum `i64` divided by `-1`, including remainder.
Shifts require counts from 0 through 63; left shifts wrap and right shifts
zero-fill, including for negative integers. Generated C uses unsigned shifts.
Compound assignments to local names reuse variable reads, arithmetic and
ordinary assignment; mutability checks and arithmetic traps apply unchanged.
`%=` and bitwise compound assignments remain unsupported.
Field/index paths through supported types accept `=`, `+=`,
`-=`, `*=`, and `/=`.
Integer literals must fit in the positive `i64` range; in particular, a literal spelling of the
minimum `i64` is not yet supported. The compiler checks names, duplicate
bindings and mutability.

## IR, verification and testing

It lowers the checked flat syntax arena to typed per-function IR
used by C generation (`./sirius input.sirius output.c`).
AST nodes store `NodeKind` enum values, with exhaustive matches in semantic
analysis and lowering. IR instructions are labeled unions with exhaustive
matches in C emission.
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
They are never initialized or cleaned as owning roots. In both last-use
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
scope-drop emission retain full-frame zeroing and cleanup. Final verification shares
decoded flow information with interval construction; only interval envelopes
and sparse emission plans survive verification. Boundary extrema are computed
with packed-bitset sweeps and the first-fit search is grouped by compatible
storage. ARC/CoW policy is unchanged. Reuse is opt-in because it reduces frame
sizes but adds compilation time; see the
[frame measurements](benchmarks/frames/README.md).
`tests/test_rewrite_slots.py` exercises sparse typed IR, all storage classes,
multiple returns, joins, backedges, conditional clears and borrow dependencies,
including sequential/overlapping borrowed projections and mixed C types.
The emitter verifies slot bounds, jump targets, initialization on every
incoming path and return placement before execution or emission.
`IR.prepare_emission` validates the canonical type table at the raw MIR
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
Local names
are resolved through scoped dictionaries. Straight-line IR uses a linear
verification pass; control flow uses a worklist and initialization facts at
each instruction. Facts are bitsets with one `i64` word per 64 slots; joins
intersect words. CFG storage still grows with instructions times slot words.
Native frame and ownership benchmarks track changes during the rewrite.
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
targets, and verifies both the raw and expanded programs. The earlier conservative
elaboration preserved all 27 baseline counters in all 21 configurations. Direct
source-level transfers now eliminate clones in all five unshared accumulation
fixtures (see below). No aggregate wrapper reference counting is introduced. All six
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
Replacement uses an i64 index and passes the field cell directly to the
same checked runtime set helpers as `ArraySet`. Lowering recognizes the
reverse record writebacks of `state.child.items[!i] = value` and outer
writeback of `state.nodes[!i].field = value`, preserving earlier checked
reads and compound/RHS evaluation order. The verifier checks the record
path, leaf container and operand types, and definite parent initialization.
The parent remains owned. No record reference count or partial-ownership
runtime flag is needed. Paths not matching the verified field-only prefix,
conversions of the receiver path, chained append/insert updates, nonself
append/insert assignments and persistent iteration snapshots retain
conservative lowering. Argument expressions run
before the update, and other genuine or temporary aliases still trigger the
runtime uniqueness check. All five unshared benchmark fixtures have zero
clones and copied elements at all three sizes. The four plain-container cases
also have zero receiver-buffer retains; aggregate field reads remain owned.
Both shared cases retain their original clone/copied counts. The default pass
adds general last-use moves, aggregate transfers and earlier drops, including
managed indexed extraction from a dead receiver. Field-array replacement
reuses this analysis to move a dead replacement credit at position two.
See [matched measurements](benchmarks/ownership/README.md#checked-field-replacement-december-4).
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
share a physical cell. The same plan provides ordered instruction indices
for whole-slot initialization without an overwrite release. The plan also
identifies possible-only ownership at a remaining release site: the emitter
zeros that slot's entire compatible storage group on entry. Other groups
need no entry writes. Unwritten storage is distinct from a written empty
representation and is never read by the specialized emission. The MIR
verifier and conservative emission keep their existing contracts.
See `tests/test_rewrite_ownership_ir.py` and
[ownership benchmarks](benchmarks/ownership/README.md).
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
Use `--bindings 1000` to exercise many distinct local names. In a historical measurement of this
workload (not rerun for the current snapshot), replacing linear name scans with dictionary lookup reduced median
rewrite compilation time from 0.065 s to 0.057 s (five runs each). This includes
the entire current compilation slice and process startup, not just lookup.
After adding branches and verification, this workload measured 0.063 s with
the linear verification path (0.274 s using the general CFG analysis).
