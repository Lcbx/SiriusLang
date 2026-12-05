# Rewrite native runtime

This C11 runtime is the sole runtime of the current compiler. It retains the rewrite's existing ABI, including `sirius_rewrite_runtime.h` and `s_rewrite_init`.

From the repository root:

```sh
cc -std=c11 -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program
```

The committed C seed and compiler/IR drivers link this same runtime.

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
not of all runtime metadata. Do not treat successful checks as proof of
ordinary sparse initialization or promote a policy on their basis alone.
The next step is independently emitted logical origin/lifetime metadata and
call-boundary tokens, retaining separate dynamic allocation identity checks.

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
