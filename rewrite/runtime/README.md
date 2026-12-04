# Rewrite native runtime

This C11 runtime is owned by the rewrite compiler. The files are initially a
fork of the original runtime (`../../runtime/`), retaining its tested allocation,
reference-counting, copy-on-write and platform support. There is no source or
header inclusion from the original runtime. Future rewrite ABI changes do not
need to be reflected in the legacy compiler or its bootstrap C.

From the repository root, link C emitted by the rewrite with:

```sh
cc -std=c11 -I rewrite/runtime output.c rewrite/runtime/sirius_rewrite_runtime.c -lm -o program
```

Seed-built Sirius tools, including R1 and existing IR test drivers, still link
`runtime/sirius_runtime.c`, because their C is emitted by the original compiler.
Do not link both runtimes into a single executable: most inherited symbols
currently have the same names. The rewrite-specific `s_rewrite_init` entrypoint
and header prevent accidental use of the original runtime for rewrite output.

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
- `SIRIUS_ARC_AUDIT` enables the inherited credit and leak checks. No change to
  the managed layouts, CoW behavior or ARC instrumentation is implied by the
  fork. Full root/edge auditing in rewrite-generated code remains separate work.

The initial fork intentionally retains inherited functions not yet used by the
rewrite. Remove or redesign these when the corresponding ABI changes are made;
there is no compatibility requirement for the old compiler.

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
