# Explicit SoA as inline ordinary array columns

## Representation

The previous explicit SoA implementation used a counted `S_Array` handle
with a dynamically allocated column table and private counted `S_SoaBuffer`
objects. This revision changes only the C representation of `ColumnArray`.
The canonical type and existing MIR row and column instructions are unchanged.
The emitter uses its existing inline-record storage family, exact-type slot
groups, retain/release/store helpers and ARC scanner conventions. A generated
SoA value owns one ordinary array handle per canonical field: `S_Array_i64 *`
for integers, `S_Array *` with trivial cells for bool/enum fields. No extra
container allocation, runtime count or layout pointer is required. The C
compiler determines actual size/alignment. This is not a change to `Array[T]`
or a merge of the two ordinary array ABIs.

Generated helpers create ordinary empty arrays, append all fields in lockstep,
check and normalize the row index, gather a row, or replace its fields. A
scalar column operation addresses a statically known ordinary array; its CoW
uses that array's existing setter. Row operations still visit all columns.
Transferred row values contain only trivial fields; consuming extraction
reads the row before releasing the owning aggregate. Consumed inline slots
are reset to `{0}`, not `NULL`. Copying a whole owned SoA costs one retain per
column; moving or borrowing does not retain. ARC scanners enumerate each
physical column edge, including in an optional, record, union, array or dict.
The equal-length invariant follows from construction and row operations;
there is not yet a user-visible whole-column replacement or projection.
The empty collection creates ordinary empty headers; lazy payload and i64
sentinel behavior follow the ordinary runtime policies. Nonempty MIR literal
construction currently grows columns through append rather than reserving
exact capacity. Explicit SoA remains limited to nonempty flat records with
primitive i64/bool/enum fields.

The narrow existing modular sum kernel uses the ordinary integer-array pointer
once and walks its typed signed cells, converting each to `uint64_t` before
addition. The scalar MIR reference and audit envelope remain. Explicit SoA
requires no `SIRIUS_EXPERIMENTAL_SOA` native flag. The historical automatic
layout mode retains the old runtime and byte-span kernel as a differential
reference; it still needs that flag. No runtime source change is needed.

## Matched measurement

Clang 17 `-O2`, Linux x86-64, 262,147 rows of three i64 fields, eight update
passes and a retained original snapshot. Both compiler revisions compile the
same source and link the same runtime source with the historical SoA build
flag, so the control is directly comparable. Nine rotating process timing
repetitions after tests; profile and timing executables are separate. All
checksums agree. These timings include construction, mutation, extraction and
process startup, not isolated SIMD kernel throughput.

| Workload | Previous handle (ms) | Inline (ms) | Previous peak bytes | Inline peak bytes |
| --- | ---: | ---: | ---: | ---: |
| AoS row control | 39.158 | 39.099 | 18,874,568 | 18,874,568 |
| SoA row update | 85.299 | 25.984 | 18,874,856 | 18,874,584 |
| SoA column update | 28.533 | 14.173 | 14,680,424 | 14,680,184 |

SoA row updates are 3.28x faster than the preceding representation on this
workload, column updates 2.01x. The AoS control is stable. Peak requested
heap is essentially unchanged because column-level sharing was already
present. The column workload copies exactly 262,147 i64 cells (2,097,176
logical bytes), as previously, and the row workload copies all three columns
(6,291,528 bytes). The new counters are ordinary `i64_clone/i64_copied`, not
`soa_clone/soa_copied_bytes`. Do not interpret zero private SoA clones as
zero CoW copying. Column-update allocation requests fall from 12 to 4, while
resize requests increase from 51 to 60; row allocations fall from 16 to 6.
Peak excludes allocator overhead, RSS and stack size.

Zero-update-pass controls (construction and final extraction): AoS 6.007 ->
6.013 ms; SoA row fixture 8.126 -> 4.961 ms and column fixture 8.273 ->
5.040 ms. The reduced dispatch and reuse of the specialized integer ABI are
useful even without SIMD. These are three-integer workloads: they do not
establish performance for wide records, repeated whole-value copying, bool/
enum columns, or programs dominated by row operations. The old opaque runtime
remains in-tree only for the historical experiment.

Raw data: `soa-inline-clang17-O2.json` and
`soa-inline-construction-clang17-O2.json`.

## Validation

Both explicit SoA and direct-column write tests pass in all six ownership
modes without the historical runtime flag. A new suite tests SoA nested in
arrays, dictionaries, optionals, unions and records, repeated operands,
consuming row extraction, field append, structural equality and ARC
reconciliation. It also executes an independent C probe using the actual
generated helper definitions to check column pointer identities, ordinary
array retain/projection ABI, CoW detach and exact root reconciliation. That
probe demonstrates the ABI, not a Sirius-level first-class projection.

The final compiler passed the independent generation-2 bootstrap, full
compiler-process ARC audit, explicit/legacy SoA regressions, and native
column-write ASan/UBSan tests. A separate 257-row, three-pass generated
integer reduction produced checksum 98,688 with and without ASan/UBSan.
Clang 17 `-O2 -Rpass=loop-vectorize` reported width 2, interleave 2 for
the new typed integer-array loop. The generated-C scalar reference checks still
exclude the optimized reduction branch explicitly. All six ordinary ownership
policies produce byte-identical C on the previous source graph. The broader
26-script run passed on the initial inline candidate; final refinements were
retested with the nine focused scripts (including the new inline suite).
The full suite, GCC bootstrap, Windows, MemorySanitizer, experimental automatic
SoA self-hosting and compiler-wide resource profiles were not rerun. No
ownership policy was promoted. First-class column projection and length-
checked whole-column replacement remain the next milestones.

## Reproduction

```sh
python tools/generate_bootstrap.py --check
python tests/test_rewrite_soa_inline.py
python tests/test_rewrite_explicit_soa.py
python tests/test_rewrite_soa_column_writes.py
python tools/benchmark_soa_column_writes.py --cc clang --baseline-runtime /path/to/previous/runtime --baseline-compiler /path/to/previous/compiler --json .build/inline.json
python tools/benchmark_soa_column_writes.py --cc clang --baseline-runtime /path/to/previous/runtime --baseline-compiler /path/to/previous/compiler --passes 0 --json .build/inline-construction.json
```
