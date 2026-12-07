# Rewrite native runtime

This C11 runtime is the sole runtime of the current compiler. It retains the rewrite's existing ABI, including `sirius_rewrite_runtime.h` and `s_rewrite_init`.

From the repository root:

```sh
cc -std=c11 -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program
```

The committed C seed and compiler/IR drivers link this same runtime.

## Scalar binary64

`s_f64_from_bits` reconstructs a compile-time rounded binary64 literal;
`s_f64_from_i64` performs exact nearest-even integer conversion and
`s_i64_from_f64` checks the range before truncating. Printing and string
formatting use 17 significant digits and canonical nonfinite spellings.
Compile both the generated C and runtime without fast-math, under ordinary
binary64 evaluation and round-to-nearest. Use `-ffp-contract=off`; generated
floating-point functions request no implicit contraction, but Clang
`-ffp-contract=fast` can override source pragmas. Generic array cells of `double` need no
managed-child callbacks. Both generated floating C and the runtime reject
fast-math and non-binary64 evaluation. Explicit scalar FMA uses C11 `fma`
from `<math.h>`; it performs a single rounding, regardless of hardware
instruction selection.

## Numerical array arithmetic

`S_Array_i64` kernels (`s_array_i64_add`, `sub`, `mul`, `div`, `rem` with
that prefix) borrow both operands and return an owned exact-length result.
A null array pointer denotes its separate scalar argument. At least one
operand must be an array. Shapes must match or have a singleton operand;
length one broadcasts to zero as well. The shape check precedes allocation
and the element loops. No mutable aliases or input credits escape. The
kernels use portable C11 unsigned wrapping and checked signed division;
the compiler can auto-vectorize nontrapping loops. Each result participates
in ordinary integer-array allocation and ARC accounting. No additional
runtime flags are needed. `s_array_i64_broadcast_length` is the shared shape
rule for the unfused kernels and the emitter's straight-line expression DAGs.
`s_array_f64_add`, `sub`, `mul`, `div` borrow ordinary trivial-cell `S_Array`
buffers or scalar operands using the same broadcasting traversal. The separate
`s_array_f64_neg` kernel preserves signed zero. Float division follows IEEE
binary64, not the integer trap rules. Intrinsic array helpers are now generated in C by the compiler, with one
array/scalar pair per operand. They validate the entire broadcast shape
before allocation or cell evaluation and directly call the scalar intrinsic.
Unfused floating kernels allocate a fresh
exact-length generic buffer with no child callbacks. Fused floating kernels
use the internal `s_array_f64_data` read-only span and either `s_array_f64_make`
for fresh storage or `s_array_f64_unique_data` for a transferred unique buffer.
Both accessors check ordinary trivial-cell layout; the writable accessor also
checks uniqueness. Spans are local to the kernel and their owners remain live.

A fused integer function can allocate its final buffer with `s_array_i64_make`
or reuse a unique owned input and writes it using unsigned wrapping C11
expressions. A floating fused function writes fresh or reused `double` cells in the
original arithmetic dependency order under strict FP flags. Both reuse paths
can be disabled with `SIRIUS_ARRAY_FRESH_RESULT`. Native ARC builds register the
actual result and owned parameter roots. Define
`SIRIUS_ARRAY_UNFUSED_REFERENCE` when compiling generated C to select the
ordinary MIR reference instead. See [integer fusion](../benchmarks/numerics/array-fusion.md)
and [strict floating fusion](../benchmarks/numerics/f64-fusion.md).

## Inline trivial append

Generated C uses `s_array_i64_append_cell` and `s_array_trivial_append` for
independent trivial RHS cells. A unique array with spare capacity can write the
cell and advance its length without calling the out-of-line append runtime.
The generic helper checks the descriptor width and absence of ownership
callbacks; historical automatic SoA dispatches to the row scatter path.
Shared/full buffers and managed elements retain the original operations.
`SIRIUS_ARRAY_APPEND_SLOW` forces the original path; memory and site profiling
also use that path to maintain the capacity/length ledgers. Compile both
translation units with the same instrumentation flags. No new public runtime
layout or source-level operation is required.

## Experimental SoA

Explicit `SoA[Record]` is an inline aggregate of ordinary independently
counted array columns. It requires no special native runtime flag. Integer
columns use `S_Array_i64 *`; other columns use generic `S_Array *` cells. Managed cells use the existing type-specific copy/drop callbacks and ARC scanners. Record fields remain ordinary AoS columns, and explicit nested SoA values are supported. The compiler emits type-specific row gather/scatter helpers
and ownership helpers; the container itself has no runtime allocation or
reference count. Ordinary array setters and append operations detach only
written shared columns. Row operations preserve the equal-length invariant;
empty values allocate ordinary empty array headers and follow the existing
empty-payload policies. Exact ARC scanners visit each column pointer in the
inline value, including in nested collections. Ordinary array profiling
counters include these allocations, copies and references, not `soa_*`.
First-class projection retains the existing ordinary array buffer, without
copying its payload; no extra runtime helper is needed. Whole-column
replacement uses the ordinary store helpers after a generated equal-length
check. Gathers retain managed children and consuming scatter releases the original row credit after the field copies. See [inline columns](../benchmarks/numerics/soa-inline.md).

### Historical automatic-layout reference

The compiler's `--experimental-soa` flag retains the previous opaque runtime
representation for eligible ordinary primitive record arrays, except array types used as columns of an explicit SoA. It requires
`-DSIRIUS_EXPERIMENTAL_SOA` for both C translation units. The following
runtime details and `soa_*` counters refer only to this legacy experiment.

The opaque `S_Array` handle owns a table of independently counted primitive
column buffers (one per flat `i64`, `bool` or enum field). The handle itself
is still counted. Copying a handle retains it; detaching a shared handle
retains its column edges, and changing a shared column then copies just that
column. Handle uniqueness is **not** column uniqueness. Append and row
replacement must detach every shared column they change. Each materialized
column has its own length, capacity, width and byte payload. All lengths
agree with the handle's row count at operation boundaries; empty handles
have null column entries until first append. Columns grow independently,
with no inter-column repacking. There are no managed element callbacks.
ARC audits scan actual handle-to-column edges and validate column extents;
exact root reconciliation includes each column buffer.

`s_array_make_soa` scatters independent rows using a static `S_SoaLayout`
with target-C field offsets and sizes; `s_array_read_soa` gathers into
independent caller storage (leaving it unchanged on a miss). The indexed
`s_array_read_soa_field`, `s_array_soa_field` and `s_array_set_soa_field`
APIs take the canonical field index and target-C cell width; both are
validated against the descriptor. This replaces the earlier packed-prefix
ABI. Regenerate previously emitted SoA C with the matching compiler.
`s_array_soa_field` returns a borrowed read-only byte span with logical
length. Empty spans have NULL data; the owner must remain live and unchanged
throughout the borrow. Fixed-size `memcpy` gives a well-defined scalar load
and permits C auto-vectorization; no typed-lvalue API is exposed. Generated
helpers use `s_soa_column_index` for checked negative indexing. Stores take
an independent scalar RHS by value in generated C, check bounds before CoW,
and acquire a writable cell only after both levels of uniqueness.
`s_array_at` rejects an in-range SoA read; no stable contiguous row exists.

SoA-specific profiling distinguishes handle clones (`array_clone`) from
physical column clones and bytes copied (`soa_clone`, `soa_copied`,
`soa_copied_bytes`). `array_copied` counts only ordinary AoS rows. The
optional `soa_header` category includes the pointer table and column headers;
`soa_data` counts actual column payload allocations once regardless of sharing.
Column allocations, growth and credits participate in total heap and ARC
object measurements. Constructor-lineage and escape-report tooling still
only describe ordinary array payload sites.

The narrow full-range modular i64 field-sum kernel retains a scalar reference
for ARC/loan/slot audit builds in both representations. See [independent
columns](../benchmarks/numerics/soa-independent.md), [grouped
baseline](../benchmarks/memory/soa-grouped.md) and [emitted
reduction](../benchmarks/numerics/soa-reduction.md).

## Experimental static string ABI

`--static-literals` emits a deduplicated module-wide table of `S_String`
headers and C byte literals, requiring `-DSIRIUS_STATIC_STRINGS` in both the
emitted C and runtime translation units. Ordinary emission and the default
flexible-array ABI remain available. This is an experimental ABI, not a
language or ownership-policy change. See [measurements](../benchmarks/static_literals/README.md).

In this ABI, a string header stores its reference count, byte length and
`const char *data`. For heap strings the data immediately follows the header
in the same allocation; the pointer costs one extra word. A static string's
count is the reserved `SIZE_MAX` sentinel and its bytes are immutable,
NUL-terminated C storage. Embedded NUL bytes within the explicit length are
preserved. Static headers have process lifetime. Retaining and releasing them
is a no-op; heap counts cannot increment into the sentinel. Ordinary string
operations read either representation identically. Concatenation, slicing,
formatting, joining and reading files still construct ordinary owned strings.
The static descriptor table is not a region and does not permit mutation or
resize. The separately opt-in empty i64 array experiment also has an
immortal static header (see below).

`s_string_register_literals` is called before the generated entry function.
It is a link-time guard against accidentally linking a flexible-array runtime
and is a no-op in a matching non-audited runtime. In audit builds it registers
each actual static header address as an immortal leaf with a nonzero stable
identity and **zero** shadow ownership credits. Scanning a root/edge to such
an address validates registration but does not increment its incoming credit
count. Physical scans and normal-exit auditing verify the sentinel; retain
and release reject sentinel-valued addresses without immortal registration.
Unregistered addresses, duplicate registration, forged heap sentinels and
corrupted static refcounts fail the independent fault controls. Static nodes
cannot relocate or acquire child scanners. They are excluded from heap leak
counts and their ledger metadata is freed on normal exit. Loan identities
remain non-dereferencing lookups, including for static descriptors. Equal
pooled literal values intentionally share one identity; this does not prove
that the emitter selected the correct literal bytes.

Ownership profiling counts **heap** string creations, real retain/release
transitions and frees, not no-op operations on static references. Peak live
buffer counts exclude static descriptors. The static data and descriptor
bytes are not included in allocator/heap metrics. ARC reconciliation cannot
establish ownership-credit balance for static values because none is needed;
all heap-object checks and logical slot/loan checks still apply.

## Experimental empty-array allocation policies

Lazy payload allocation is the primary experiment; the i64 header sentinel
is an independent comparison rather than a requirement for it.

Two independently selectable runtime-only flags preserve the existing C
ABI and ordinary generated C. Both are off by default. For example:

```sh
cc -std=c11 -O2 -DSIRIUS_EMPTY_I64_SENTINEL -DSIRIUS_LAZY_EMPTY_ARRAY_DATA \
    -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program
```

`SIRIUS_EMPTY_I64_SENTINEL` returns the same statically initialized, typed
`S_Array_i64` header for every zero-length construction. It has `SIZE_MAX`
refcount, length and capacity zero, and no payload. It is not `NULL`:
null remains an absent owner. Retain/release check the actual singleton
address, not an arbitrary sentinel-valued header. Appending returns fresh
unique heap storage containing the new element; the singleton never grows,
relocates, acquires an ARC credit or exposes a valid element index. Bounds
checks still reject writes to empty arrays. All nonempty allocation, CoW and
ownership paths otherwise remain unchanged.

The ARC auditor lazily registers the actual singleton on first construction
as an immortal leaf, including a stable nonzero loan identity. Exact scans,
normal-exit checks and sentinel operations verify its count and zero extent.
Unknown addresses are not accepted as immortal. Distinct empty values share
an identity by design; this is not a proof of correct logical slot selection.
Audit registration remains single-threaded, as with the existing ARC ledger.

`SIRIUS_LAZY_EMPTY_ARRAY_DATA` retains generic array headers (which carry
size and copy/drop callbacks) but skips their dummy element-sized payload
when the initial length is zero. The normal reserve path already accepts
NULL data from `s_array_new`, and allocates on first append. Under the byte
profiler, `realloc(NULL, n)` is still a resize request with zero old bytes.
This is not a generic header sentinel: eliminating those headers needs a
separate typed-descriptor design. Neither experiment changes dictionary
storage or the growth policy for nonempty arrays.

The heap ownership and memory profiles exclude the static header and no-op
sentinel retains/releases. Counts of empty-buffer clones may fall without
any reduction in copied elements. Both flags compose with either string ABI.
See [matched measurements and tests](../benchmarks/memory/empty-arrays.md).

## Compiler I/O

- `s_rewrite_init(argc, argv)` borrows the host argument vector for the lifetime
  of native `main`. `s_arguments()` constructs a fresh owned string array,
  including the executable name and empty arguments; no managed global root is
  needed. The current platform CRT's narrow `argv` encoding is inherited.
- `s_read_text` borrows a path and returns an owned `S_Optional_string` (absent
  on I/O failure, present even for an empty file). `s_write_text` borrows both
  inputs and returns a boolean success flag. These operate on bytes, including
  embedded NUL data; filesystem paths containing NUL are rejected. Windows
  filesystem operations use the inherited UTF-8 to wide-path conversion.
- `SIRIUS_ARC_AUDIT` enables shadow credits on allocation, retain, release and
  relocation, and rejects live credits on normal exit. The audit ledger uses
  an address-indexed hash table with a separate iterable live-object list;
  ordinary builds have no ledger or managed-layout changes. The compiler
  audit harness requests an explicit clean-exit marker with
  `SIRIUS_ARC_AUDIT_REPORT=1`. The marker is emitted even for a normal exit
  without any allocation, but never after a panic or an audit failure.
  The existing reserved audit-failure exit code is 86. Generated-program
  panic tests still receive the original panic diagnostic and do not require
  normal-exit cleanup.
- `SIRIUS_ARC_AUDIT_EDGE_INTERVAL=N` enables whole-live-heap scans at the
  first generated function entry and then every N function entries/returns
  (0 or unset disables them). `SIRIUS_ARC_AUDIT_EDGE_REPORT=1` additionally
  reports the number of checkpoints on normal exit. Scans are independent of
  copy/drop callbacks: type-specialized cell scanners traverse inline record
  fields, present optional payloads and active union alternatives. Arrays scan
  initialized elements and dictionaries scan occupied keys/values; every owned
  occurrence is counted, including aliases. Constructors register their
  scanners, CoW clones preserve them, and runtime-built string arrays also
  register them. A collection with copy/drop callbacks must be configured by
  the time a checkpoint runs; a NULL scanner explicitly denotes a leaf cell.
  Before scanning child edges, every live object's physical reference count
  is read from its registered field offset and compared with shadow credits.
  This covers all five managed buffer families, including leaves and moved
  allocations. The same check runs for exact root and MIR scans. It detects
  unhooked count changes at checkpoints, not between them. The offset is
  ledger metadata only; no common managed header or ordinary-build cost.
  Scans reject untracked children and insufficient incoming credits. An enabled
  edge interval with no executed checkpoints fails normal-exit auditing.
- `SIRIUS_ARC_AUDIT_ROOT_INTERVAL=N` enables exact reconciliation of heap
  edges and physical owning frame roots at the same function boundaries.
  `SIRIUS_ARC_AUDIT_ROOT_REPORT=1` reports exact checkpoint counts. A frame
  describes each managed owning storage group by its address, cell count,
  stride and typed recursive scanner. Borrowed storage is excluded; reused
  cells are enumerated once. In sparse emission modes, root auditing alone
  initializes all managed owning cells to empty before parameter assignment,
  so unwritten storage is never read. Transfers clear caller cells before
  the callee registers its owned parameters; return checkpoints precede
  result transfer and frame removal. Both intervals can be enabled; when
  due together the exact scan includes the heap scan. Exact mode rejects
  missing generated frames, unmatched frame exits and zero checkpoints on
  normal exit. Generated C and runtime must both define `SIRIUS_ARC_AUDIT`.
- `SIRIUS_ARC_AUDIT_MIR_INTERVAL=N` enables exact reconciliation at the
  first executed prepared-MIR instruction label and then every Nth label
  (0 or unset disables it). This independently enables typed frame
  registration and audit-only sparse initialization, even with the function
  root interval disabled. Checkpoints run before each complete instruction,
  after the preceding instruction's stores, transfers and clears, including
  CFG edge drops and returned call results. The function and MIR label are
  printed on a failed scan; the IDs refer to the prepared IR used for C
  emission, not source line numbers. `SIRIUS_ARC_AUDIT_MIR_REPORT=1` reports
  the executed scan count on normal exit; requesting checks but executing
  none is an audit failure. Function-boundary and MIR sampling counters are
  independent; enabling both may scan twice at adjacent boundaries.
  These checks are outside runtime helpers; they do not audit transient
  states, validate borrowed-pointer lifetimes independently or prove ordinary
  sparse initialization correct. Ordinary builds compile out scanner metadata,
  audit-only initialization and checkpoints, though emitted C includes the
  checkpoint macros. `S_MIR_FUNCTION` declares the diagnostic function ID
  once and `S_MIR_LABEL` combines each branch target with its checkpoint.
  Edge, root and MIR intervals share sampling logic but retain independent counts.

The initial fork intentionally retains inherited functions not yet used by the
rewrite. Remove or redesign these when the corresponding ABI changes are made;
there is no compatibility requirement for the old compiler.

## Experimental native loan probe

The ARC ledger now assigns a nonzero monotonic identity to each registered
allocation, preserved by relocation and never reused on release. The audit-only
`s_arc_audit_identity` lookup does not dereference the address or change credits.
Ordinary builds retain the same runtime layout and code.

`tools/instrument_rewrite_loans.py` adds an opt-in observer to a temporary copy
of generated C; it does not change compiler emission, MIR or the bootstrap.
Use it with `SIRIUS_ARC_AUDIT`, including both the runtime and generated C:

```sh
python tools/instrument_rewrite_loans.py bootstrap/compiler.c .build/loan.c
clang -std=c11 -O0 -DSIRIUS_ARC_AUDIT -I runtime -I tools .build/loan.c runtime/sirius_rewrite_runtime.c -lm -o .build/loan
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 SIRIUS_ARC_AUDIT_REPORT=1 .build/loan --compile-modules src main .build/loan-output.c
cmp bootstrap/compiler.c .build/loan-output.c
python tests/test_rewrite_loan_audit.py
```

The observer uses generated type scanners to capture exact ordered managed
reference occurrences (address and allocation identity), including nulls and
aliases, in the source projection at a borrowed definition. It then verifies
that the actual borrowed cell matches the snapshot. Each observed read checks
both source and value, physical owning-cell write epochs, and transitive
borrowed-parent definition epochs. It checks only inline managed fields, never
dereferences the managed allocation itself, and does not add ownership credits.
Known generated assignments, store helpers, array setters and releases advance
source-cell epochs. Dead loans are not scanned at unrelated checkpoints.
Failures exit with status 87 and a function/label/cell diagnostic. The native
fixture test uses every-MIR ARC reconciliation alongside loan observation.

This is deliberately an investigation tool, not an independent proof of the
MIR's logical origin: expected source expressions come from emitted C, so an
incorrect origin already present in that C can be accepted. Pattern coverage
is specific to the current generated-C format, and is not an exhaustive C
write analysis. A reused physical borrowed cell has no logical-slot identity;
borrowed parameters begin a local origin at the copied C parameter rather than
carrying a caller-origin token. A lexical exit with no emitted write is not
observed, and scalar payload differences, arbitrary native mutations and
unexecuted paths are outside coverage. The probe shares the ARC allocation
registry and type scanners, so it is independent of credit reconciliation,
not of all runtime metadata. Retain the external probe as a complementary
observer of actual emitted C reads and writes.

## Experimental MIR-driven loan audit

The compiler also accepts an explicit `--loan-audit` prefix before any native
emission mode (single-file or linked modules). It builds the audit plan from
final verified logical MIR, before using the physical layout to emit checks.
Ordinary emission does not build the plan, include the probe header, or emit
any of these checks. This audit variant requires `SIRIUS_ARC_AUDIT` in the
runtime and generated C, and `tools/loan_probe.h` on the include path:

```sh
python tools/build_compiler.py --output .build/sirius
.build/sirius --loan-audit --combined-reuse tests/drivers/loan_scopes.sirius .build/loan-mir.c
clang -std=c11 -O0 -DSIRIUS_ARC_AUDIT -I runtime -I tools .build/loan-mir.c runtime/sirius_rewrite_runtime.c -lm -o .build/loan-mir
SIRIUS_ARC_AUDIT_MIR_INTERVAL=1 SIRIUS_ARC_AUDIT_REPORT=1 .build/loan-mir
python tests/test_rewrite_loan_mir.py
```

The logical plan independently decodes direct borrowed reads, writes,
consumption, in-place mutation, the expected source and field path of each
loan definition, borrowed argument positions, CFG successors and lexical
exits on each edge. C emission maps these facts to actual storage. Each
logical loan has its own snapshot and generation; all occupants of a tracked
physical cell share a write epoch, including logical slots that are not loan
sources themselves. Logical scope epochs are separate from physical epochs:
leaving the scope of an old occupant must not invalidate a different active
occupant. The executed predecessor/label pair is checked against the MIR CFG,
then the corresponding lexical invalidations run before the next instruction.
Loan checks run before instruction effects; definitions capture the expected
projection and compare the actual copied managed references after the store.

For direct calls, the caller captures a non-owning token for every borrowed
parameter in parameter order, from the intended logical argument (with its
own parent loan or physical owner epoch). The callee accepts a pending frame
with the correct function ID and token count, verifies its actual C parameter
against the token and links its own loan to that token. The frame is consumed
at entry, so recursive calls can supply new frames. Tokens remain alive in
the caller until the call returns; they are checked and freed afterwards.
This adds no ownership credits. The current pending frame and ARC registry
are single-threaded; they are not a concurrent ABI.

The two observers share the native allocation identity registry, type scanners
and snapshot implementation. Fault injection demonstrates that a wrong
emitted nested field and swapped live borrowed arguments can pass both exact
ARC and the C-derived probe but fail the MIR-driven audit. The latter also
rejects stale logical reads after physical reuse, reads injected after a real
lexical exit without an overwrite, and executed CFG edges absent from MIR.
Diagnostics report status 87 and the prepared function/PC (plus logical slot,
argument position or parameter where applicable).

This is independent of the C assignment expression and ARC credit balance,
not an independent implementation of MIR semantics or slot layout. It trusts
the prepared MIR, decoded effect/operand metadata, shared layout mapping and
ARC registry. A wrong actual ordinary C operand can still escape if the
expected operand remains valid; unmodeled native writes that preserve the
same references may also escape. It checks managed reference occurrences,
not scalar equality or arbitrary C memory accesses. The external C probe
remains useful for observing actual borrowed reads/writes. Neither is a proof
of unexecuted paths or ordinary sparse initialization (exact ARC scans still
initialize otherwise unwritten owning cells).

Complementary tools check ordinary emission without executing the loan
instrumentation. `tools/check_rewrite_loan_operands.py` compares separately
emitted ordinary and `--loan-audit` C for the same graph and ownership mode.
At each prepared MIR label it compares the set of actual borrowed cells with
the MIR-derived logical reads mapped to physical cells, verifies exact borrow
projections and parameter assignments, and rejects unexpected direct borrowed
assignments. It also checks recognized owner-cell writes against expected
physical epoch changes. This last check is one-way (sparse-elided clears can
have an epoch change without an actual write) and excludes return cleanup.
A substituted live string operand can pass both exact ARC and native MIR loan
checks but fails this check. It is format-specific and trusts the shared
physical mapping: it does not prove repeated operand positions, general
memory effects, helper internals or initialized logical occupancy of a reused
cell. Comments and literals are ignored, not interpreted as C accesses.

`tests/test_rewrite_sparse_init.py` is an opt-in Linux x86-64 Clang
MemorySanitizer test, compiling both generated C and the runtime without ARC.
Twelve fixtures pass in six modes; ordinary default and combined-reuse
compiler self-compilation also reproduce their C under MSan at `-O0`.
Replacing the first initialization of an uninitialized string slot with a
release-before-store helper passes exact ARC (frame zeroing masks the bug)
but fails MSan. MSan observes executed uninitialized uses, not arbitrary
wrong initialized values or unexecuted paths. Neither result promotes a
policy. See [tooling commands](../docs/TOOLING.md#ordinary-emission-checks).

The independent slot occupancy checker uses dense `--slot-audit` C and
ordinary reused C, without consulting the candidate allocator's mapping or
intervals. It checks ordered actual operands, logical occupants of scalar,
borrowed and owned cells on all prepared CFG edges, and ordinary frame
initialization/cleanup. It detects a consistent wrong scalar allocation
that produces incorrect output while passing exact ARC and MSan. Unlike the
native loan checks it does not observe runtime object identities, and it
trusts the dense reference, logical effects and helper contracts. See
[compiler internals](../docs/COMPILER_INTERNALS.md#independent-physical-occupancy-checking-experimental).

## Consuming collection operands

`ArrayAppendTake` and `DictInsertTake` consume the receiver and normally borrow
other operands. The runtime helpers `s_array_append_item_take`
and `s_dict_insert_entries_take` transfer selected independent owned cells
without copy callbacks. The caller must clear each transferred cell after the
call, without dropping it again. A transferred operand cannot point inside
the container's allocation. Independent owning aliases of a child are allowed;
borrowed operands still have the ordinary copy contract. Copy-on-write clones
retain their existing elements, as before. On unique equal-key overwrite the
original dictionary key survives and the incoming taken key is dropped; on
shared overwrite the replacement entry owns the incoming key. All keys/values
have exactly one destination or disposal for each transferred credit. Key and
value may point at the same independent owned cell if at most one flag is
true; the runtime copies the borrowed occurrence before any operation that
can drop its source. The emitter clears that cell once after the call.

`s_array_make_take` accepts initial element bytes that already own one credit
per element: the emitter retains non-taking inputs before construction and
clears transferred source cells afterwards. Copy/drop callbacks remain installed
for subsequent cloning and destruction. `s_array_set_item_take` accepts a
separate owned replacement cell, checks the index, makes the receiver unique,
drops the old element, and moves the new bytes. The receiver itself remains
owned. `FieldUpdateTake` uses the existing append/insert helpers with a
receiver moved out of and restored to its inline record field in one MIR
instruction. No interior pointer may be passed as a taken operand.

`s_array_get_take` and `s_dict_get_take` consume one receiver credit on a
hit or miss. The caller supplies independent, uninitialized result storage.
On a hit with a unique receiver, the helper copies the selected value bytes
without retaining children and destroys the container, skipping only that
value's drop callback (all dictionary keys still drop). With a shared receiver
it invokes the usual copy callback, then releases the receiver credit. A miss
leaves result storage untouched and releases the receiver normally. The
lookup key is borrowed through lookup; it is not consumed. Emitters clear the
receiver and install the new result only after the call. Checked reads panic
on a miss; optional reads leave an absent result. No CoW clone or partial
ownership state is needed.

## Reference-credit transitions

The runtime pairs retain and decrement operations with their shadow-audit
hooks using two private macros, `ARC_RETAIN` and `ARC_RELEASE_LAST`. They
accept non-null, side-effect-free local pointers to the existing typed
buffers; no common object header is required. Each type retains its own
profiling and destruction policy. Generic arrays and dictionaries route
ordinary release and unique consuming extraction through one typed
`release_except` path: the moved cell, if any, is excluded from destruction.
Whole-container rewrap still requires uniqueness and suppresses all child
drops before consuming the last credit. Null slots remain no-ops.

## Ownership profiling

`SIRIUS_OWNERSHIP_PROFILE` enables optional whole-process counters for active
scalar/generic arrays, generic dictionaries and strings. One report is emitted
on stderr at exit after `s_rewrite_init`; ordinary builds compile out the
counters and report. This instrumentation counts reference-credit transitions,
CoW clones, cloned elements/entries, growth and selected allocation requests.
It does not add ownership tracking to inline records or unions. See the
[benchmark protocol and counter definitions](../benchmarks/ownership/README.md).

When `SIRIUS_OWNERSHIP_PEAK` is also defined, the runtime emits a second line
`S_OWNERSHIP_PEAK live_buffers=N`. This is the high-water mark of the sum of
array, dictionary and string new-minus-free counters at ownership hooks. It
measures live logical buffers, not capacity bytes, physical allocator memory
or inline record storage. The existing 27-counter format is unchanged without
the extra flag; both are compiled out in ordinary builds.

## Requested backing-memory profiling

Define `SIRIUS_MEMORY_PROFILE` independently of (or together with)
`SIRIUS_OWNERSHIP_PROFILE`, `SIRIUS_OWNERSHIP_PEAK` and `SIRIUS_ARC_AUDIT`.
After `s_rewrite_init`, stderr at exit includes `S_MEMORY_PROFILE live=N
peak=N` and ten `S_MEMORY_KIND` records. The hooks and report compile out
without the flag; there is no ABI change, allocation header or per-pointer
metadata in the profiler.

Each category records `live`, `peak`, `allocated`/`freed` (cumulative fresh
request/release bytes), `resize_in`/`resize_out` (new/old sizes of successful
realloc requests), `allocs`, `resizes`, `frees`, and `at_heap_peak` (its live
bytes at the first global high-water mark). `realloc(NULL, n)` is a resize
with zero old bytes, not a fresh allocation event. For each category:
`allocated + resize_in = freed + resize_out + live`. The report includes
specialized map storage, which the legacy ownership counters omit.

For array payloads and dictionary bucket tables, `reserved`, `used`,
`peak_reserved`, `peak_used`, `peak_slack`, and `used_at_peak_reserved`
measure logical slot bytes at construction/growth/occupancy transitions.
Separate header/payload allocations and, in the default runtime, the
zero-length generic array's minimum calloc are counted at their real
requested size. The opt-in lazy payload policy skips that calloc. Dictionary rehash
includes both tables in live heap bytes until the old one is freed. Unused
capacity excludes header and alignment padding and is not the difference
between unrelated category peaks.

This is diagnostic accounting of successful runtime backing allocations,
including large heap element temporaries, not an independent memory-safety
proof. Static strings and empty-array sentinels, stack, libc/OS allocations, ARC ledger memory and
allocator overhead are excluded. Possible internal realloc overlap and
actual copy volume are not measured. On panic, final live bytes can be
nonzero; the profiler does not require unwinding. Use the existing ARC audit
for ownership verification. See the [benchmark protocol and results](../benchmarks/memory/README.md).

## Generic array site attribution

`SIRIUS_ARRAY_SITE_PROFILE` (with `SIRIUS_MEMORY_PROFILE`) adds diagnostic
constructor lineage to generic array headers. The benchmark tool
`tools/benchmark_rewrite_array_sites.py` uses escape-report annotations to
tag generated constructors, and CoW clones inherit that site. Runtime-only
constructors use bucket zero. The exit report includes a simultaneous
generic payload peak composition, fresh/resize requests, occupancy, initial
empty births, first grows, maximum extents and logical CoW copy volume.
The added header word and statistics table are instrumentation, not a change
to production ABI. This measures payloads, not whole-heap memory or elapsed
time, and is not an independent allocator trace. See
[site measurements](../benchmarks/memory/array-sites.md).
