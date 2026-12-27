# Native runtime

The C11 runtime and header serve emitted programs, the C seed, compiler and IR drivers. The generated entry calls `s_rewrite_init`. [Build and link commands](../docs/LANGUAGE_GUIDE.md#run-a-program)

## Scalar binary64

`s_f64_from_bits` reconstructs a rounded literal. `s_f64_from_i64` converts nearest-even and `s_i64_from_f64` checks range before truncation. Formatting uses 17 significant digits and canonical nonfinite spellings. Explicit contraction calls C11 `fma`. Build both units with strict binary64, normal rounding and `-ffp-contract=off`. The runtime and generated floating C reject fast-math and non-binary64 evaluation.

## Numerical array arithmetic

Integer kernels borrow `S_Array_i64` and return owned arrays. Float kernels use trivial `double` cells in ordinary `S_Array` buffers. Null array operands designate scalars. At least one operand is an array. The common shape check, including singleton-to-zero broadcasting, precedes allocation and cell operations. Integer loops use unsigned wrapping and checked division. Floating arithmetic preserves binary64 behavior, including signed zero and explicit FMA.

Fused kernels preserve dependency order. Float spans check trivial-cell layout and writable access also checks uniqueness. Owners remain live for all span uses. Fused results may reuse transferred unique storage or allocate fresh owned storage. `SIRIUS_ARRAY_FRESH_RESULT` disables reuse, and `SIRIUS_ARRAY_UNFUSED_REFERENCE` selects the ordinary MIR path.

## Inline trivial append

Generated C uses `s_array_i64_append_cell` and `s_array_trivial_append` for
independent trivial RHS cells. A unique array with spare capacity can write the
cell and advance its length without calling the out-of-line append runtime.
The generic helper checks the descriptor width and absence of ownership
callbacks.
Shared/full buffers and managed elements retain the original operations.
`SIRIUS_ARRAY_APPEND_SLOW` forces the original path; memory and site profiling
also use that path to maintain the capacity/length ledgers. Compile both
translation units with the same instrumentation flags. No new public runtime
layout or source-level operation is required.

## Explicit SoA

An inline SoA holds one ordinary counted array pointer per field. Integer columns use `S_Array_i64 *`; other columns use `S_Array *`, including ordinary AoS record-valued columns and arrays of nested SoA. Managed cells use typed callbacks and scanners. Gather retains managed fields. Scatter moves owned cells, and shared writes detach only affected columns. Empty columns follow ordinary array allocation. Column projection retains the existing buffer, and whole-column replacement checks equal length before storing it. The container has no allocation or count of its own.

## Experimental static string ABI

Compile pooled `--static-literals` output and the runtime with `SIRIUS_STATIC_STRINGS`. Headers carry length, count and a data pointer. Heap strings still use one allocation, with inline bytes after the extra pointer. Static descriptors use immutable C bytes, explicit lengths and a reserved `SIZE_MAX` count. Retain/release are no-ops for these process-lifetime values. Ordinary string operations behave identically on either representation.

`s_string_register_literals` guards linkage to the matching ABI and registers immortal leaf addresses under ARC. Each has a stable identity and zero shadow credits. Scans validate registration and the sentinel. Forged, duplicate and unregistered descriptors fail. Static leaves cannot relocate or acquire child scanners. Profiles exclude static bytes and no-op credit transitions. Emission gives equal literal bytes one descriptor and registers each descriptor once; its content-derived C name is independent of literal order within the linked program.

## Experimental empty-array allocation policies

These independent, opt-in runtime switches preserve the ABI and ordinary emitted C.

- `SIRIUS_EMPTY_I64_SENTINEL` gives zero-length constructions a typed static header with `SIZE_MAX` count, zero extent and no payload. Retain/release check the actual address. Null remains absent. Append allocates fresh owned storage. ARC lazily registers the singleton as an immortal leaf and validates its sentinel and extent.
- `SIRIUS_LAZY_EMPTY_ARRAY_DATA` keeps typed generic headers and skips the initial dummy payload. The first append allocates via the normal reserve path. `realloc(NULL, n)` counts as a resize with zero old bytes.

Both compose with either string ABI. Profiles exclude sentinel storage and no-op transitions. Removing empty clones can reduce counts without reducing copied elements.

## Compiler I/O

On POSIX, `s_rewrite_init(argc, argv)` borrows the process argument vector. Windows reads the wide command line with `GetCommandLineW`/`CommandLineToArgvW` and strictly converts it to UTF-8. Link `shell32` on Windows (`-lshell32` on MinGW, auto-linked by MSVC). Every `s_arguments()` call returns a fresh owned array including the executable name and empty arguments, with no managed global root.

`s_read_text` borrows its path and returns an owned optional string, present even for an empty file. `s_write_text` borrows both inputs and returns success. Text operations preserve arbitrary bytes including NULs. Paths reject NULs and use wide path conversion on Windows.

## ARC auditing

`SIRIUS_ARC_AUDIT` tracks shadow credits through allocation, relocation, retain and release. A hash ledger holds addresses and an iterable live-object list. Audit failure exits with status 86. Normal exit requires no live heap credits and can print a clean marker via `SIRIUS_ARC_AUDIT_REPORT=1`, including for programs with no allocations. Panics preserve their ordinary status and have no normal-exit cleanup requirement.

Heap, root and MIR scans compare physical counts to shadow credits and use typed scanners independent of copy/drop callbacks. They traverse initialized array cells and occupied dictionary entries, including inline record fields and active tagged payloads. Heap scans check that tracked children have at least as many credits as incoming heap edges. Root and MIR scans add each owned frame cell once, excluding borrows, and reconcile the total exactly with shadow credits. Sparse audit frames zero owning slots before assigning parameters. Transfers clear the caller before entering the callee. Return-boundary scans precede frame removal. MIR checkpoints run before the next instruction, after prior stores and edge cleanups.

Intervals sample independently and require at least one executed checkpoint. Checks are outside runtime helpers and cannot validate transient states, borrowed lifetimes or ordinary sparse initialization. `S_MIR_FUNCTION` and `S_MIR_LABEL` provide diagnostic IDs. Ordinary builds compile out scanners, checkpoints and audit-only initialization. [Configuration](../docs/TOOLING.md#arc-checkpoints)

## Experimental native loan probe

`tools/instrument_rewrite_loans.py` instruments a temporary C copy. Compile both units with `SIRIUS_ARC_AUDIT` and include `tools/`. Non-dereferencing allocation identity lookups survive relocation and do not change refcounts. The observer compares ordered managed-reference snapshots including nulls and aliases, physical write epochs and borrowed-parent definition epochs. Failures exit with status 87 and a function/label/cell diagnostic.

The C-derived probe trusts source expressions reconstructed from generated C. It cannot catch a wrong origin already in those expressions. It recognizes current C forms, starts a local parameter origin and cannot see lexical exits without writes. [Probe regression](../tests/test_rewrite_loan_audit.py)

## Experimental MIR-driven loan audit

`--loan-audit` derives logical reads, writes, moves, projections and valid CFG edges from final MIR. Generated checks require `SIRIUS_ARC_AUDIT` and `tools/loan_probe.h`. All occupants of one physical cell share a write epoch, while logical loan/scope epochs remain separate. The audit checks the executed edge and ends lexical loans at the edge before the next instruction. It captures the expected projection before stores and validates actual copied references afterwards.

For each borrowed call argument, the caller captures a non-owning token in parameter order, anchored to its loan or owner. The callee checks function ID, token count and its actual copied argument, then binds the new loan to that token. Pending frames are consumed at entry so recursive calls can create more. The caller validates and frees tokens after return. These checks are single-threaded and add no ownership credits.

Wrong nested fields or swapped live arguments can pass credit reconciliation and the C-derived probe but fail this audit. Invalid edges, stale physical generations and ended lexical loans can also fail. The audit trusts shared layout, decoded MIR and the ARC registry. It checks managed references in executed code. A mismatched actual operand can still escape if the expected operand is valid. Separate operand checks compare ordinary C with the audit, physical occupancy checks compare dense and reused C, and MSan checks executed uninitialized uses. [Commands and coverage](../docs/TOOLING.md#ordinary-emission-checks)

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
for ownership verification.

## Generic array site attribution

`SIRIUS_ARRAY_SITE_PROFILE` (with `SIRIUS_MEMORY_PROFILE`) adds diagnostic
constructor lineage to generic array headers. The benchmark tool
`benchmarks/benchmark_array_sites.py` uses escape-report annotations to
tag generated constructors, and CoW clones inherit that site. Runtime-only
constructors use bucket zero. The exit report includes a simultaneous
generic payload peak composition, fresh/resize requests, occupancy, initial
empty births, first grows, maximum extents and logical CoW copy volume.
The added header word and statistics table are instrumentation, not a change
to production ABI. This measures payloads, not whole-heap memory or elapsed
time, and is not an independent allocator trace.
