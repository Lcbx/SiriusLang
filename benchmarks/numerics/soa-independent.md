# Independent primitive SoA columns

## Implementation

Explicit SoA retains the counted opaque `S_Array *` ABI, but the handle now
owns a pointer table of separately counted column buffers. A buffer owns its
own byte storage, extent, capacity and field width. Empty handles have null
column entries. Detaching a shared handle retains the existing columns; a
store checks uniqueness of the selected column independently, and only that
column is copied if shared. Row scatter/append detaches every written column;
unique columns grow independently without repacking siblings. All lengths
agree at operation boundaries. Gather/scatter and column access use `memcpy`;
no writable span or typed row pointer escapes. The scalar RHS is independent.

The emitter now passes a canonical field index and target-C width instead of a
packed byte prefix. The indexed span/read/store functions validate both.
Old experimental C must be regenerated with the matching compiler/runtime.
The ordinary array ABI and logical MIR instructions are unchanged. The
separate column allocation no longer imposes packed-column misalignment, but
byte spans remain the access contract. The original C ABI prefix lookup
variant was tested first; it already achieved the copy reduction. Indexing
removes redundant prefix calculations and a linear field search, but timing
samples do not establish an independent speedup from this refactor.

The runtime registers column buffers with the ARC auditor and scans actual
handle-to-column edges, independently checking length, capacity and width.
Exact roots include every backing object. The new direct C probe verifies
pointer identities while both handles are alive, multiple column mutations,
row detach after column detach, shared append, empty snapshots and malformed
field width. The existing native suite exercises six ownership modes and
nested writeback. The kernel's native byte span still has only the prior
backend lifetime contract; ARC/loan/occupancy builds audit its scalar reference.

New optional ownership counters distinguish handle clones from column payload
copies (`soa_clone`, `soa_copied`, `soa_copied_bytes`). `array_copied` is now
ordinary AoS rows only. `soa_header` counts pointer tables and column headers;
`soa_data` counts actual shared storage once. The existing strict parsers
accept the additional fields/categories only as a complete extension; old
reports remain readable. Site attribution covers ordinary array payload only.

## Matched measurement

Clang 17 `-O2`, Linux x86-64, 262,147 rows with three i64 fields, eight
update passes with one retained original snapshot. Each baseline/current
compiler compiles the same Sirius fixture and links its own matching runtime.
Nine rotating timing repetitions, after the selected regression run. Profile
runs are separate. All checksums agree. Requested heap bytes exclude allocator
overhead and RSS; cumulative logical CoW bytes exclude realloc moves.

| Workload | Grouped revision time (ms) | Independent revision time (ms) | Grouped peak bytes | Independent peak bytes |
| --- | ---: | ---: | ---: | ---: |
| AoS row control | 38.473 | 39.595 | 18,874,568 | 18,874,568 |
| SoA row update | 69.272 | 86.130 | 18,874,568 | 18,874,856 |
| SoA column update | 25.293 | 28.598 | 18,874,568 | 14,680,424 |

The column update copies 2,097,176 logical bytes rather than 6,291,528
(66.7% less). Its peak falls by 4,194,144 bytes (22.2%). The original
snapshot has capacity 524,288, and the new column has exact logical length,
so the peak reduction is not 66.7%. Only one column is cloned; the row
workload copies all three and uses essentially unchanged peak bytes. Direct
column writes remain faster than row operations but are 13.1% slower than
the grouped implementation on this workload; the row update is 24.3% slower.
These are end-to-end timings, not SIMD throughput or isolated store timings.
In the column case allocation requests rise from 4 to 12, and resize requests
from 18 to 51; the independent buffers have separate growth and metadata.

The zero-update-pass control (construction and final extraction) has peak
12,582,976 versus 12,583,120 bytes for SoA; median direct-column fixture
7.632 versus 8.130 ms, row fixture 7.833 versus 8.234 ms. These process
measurements include startup, not just construction. They show a modest
construction cost; no performance promotion is justified. The change is
retained experimentally because it establishes column-level sharing.
Raw profiles: `soa-independent-clang17-O2.json` and
`soa-independent-construction-clang17-O2.json`.

## Validation and limitations

22 selected test scripts passed (bootstrap, exact ARC, loan and occupancy,
array/layout/profile tests and all SoA suites, including the new probe).
The ordinary compiler reached its generation-2 fixed point and emitted
byte-identical ordinary C on the preceding source graph in all six policies.
The column-write suite includes AddressSanitizer/UndefinedBehaviorSanitizer.
An additional full experimental ARC-audited self-host attempt timed out; no
experimental self-host fixed-point claim is made for this revision. The full
regression suite, Windows, GCC, MemorySanitizer and compiler-wide resource
profiling were not rerun. SoA stays opt-in. The target inline aggregate of
ordinary column arrays, shared Array/SoA backing ABI, zero-copy projections,
managed/nested columns and general kernels remain pending. A private column
buffer cannot simply be cast to an ordinary `Array[i64]` handle. Assess that
ABI before adding first-class projections.

## Reproduction

Build the previous compiler with its own sources/runtime, then run:

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_soa_independent.py
python tools/test_all.py --cc clang --match 'test_rewrite_soa*' --match 'test_rewrite_explicit_soa' --match 'test_rewrite_bootstrap' --match 'test_rewrite_memory_profile' --match 'test_rewrite_ownership_profile' --match 'test_rewrite_array_sites' --match 'test_rewrite_array_layout' --match 'test_rewrite_arc*' --match 'test_rewrite_loan*' --match 'test_rewrite_slot_occupancy' --match 'test_rewrite_managed_arrays' --match 'test_rewrite_nested_arrays' --match 'test_rewrite_trivial_arrays' --match 'test_rewrite_empty_arrays'
python tools/benchmark_soa_column_writes.py --cc clang --baseline-runtime /path/to/previous/runtime --baseline-compiler /path/to/previous/compiler --json .build/independent.json
python tools/benchmark_soa_column_writes.py --cc clang --baseline-runtime /path/to/previous/runtime --baseline-compiler /path/to/previous/compiler --passes 0 --json .build/independent-construction.json
```
