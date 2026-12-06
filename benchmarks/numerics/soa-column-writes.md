# Explicit SoA column writes and array review

## Review and implementation

Ordinary Array and explicit SoA have distinct canonical type identities; retain
that separation and the specialized packed i64 ABI. Generic contiguous rows
and grouped SoA share the counted handle, uniqueness operation and growth
contract. SoA never exposes a contiguous row pointer. No new representation
or default layout policy is introduced.

The review found repeated field classification, mutation dispatch and column
address validation, and a synthetic mutable-root target that needed resolving
to the binding slot for compound column assignment. The new ColumnSet MIR
instruction uses the same canonical field lookup as ColumnRead, has three
read operands and an owned in-place mutation receiver (no consumed operands).
Escape reporting now shares the verifier's mutation classifier. The lowering
resolves direct owners and omits synthetic writeback of a column projection,
while preserving actual nested writeback. Ordinary direct column reads no
longer need an intermediate owned array snapshot when the owner is available.
The independent generated-C loan instrumentation now recognizes the typed
column store call, rather than silently omitting this new mutation.

The runtime verifies column range and index before uniqueness, then acquires
the destination address after CoW. The scalar argument is an independent
value passed by the typed generated helper; no stale pointer may survive
uniqueness. Negative indices and trap order are preserved. For compound
assignment the checked old-value read precedes RHS evaluation; simple
assignment evaluates RHS before the checked store. No writable borrowed span
or new SIMD store is introduced. Shared arrays still clone every column;
unique arrays store only the selected cell. The range descriptor is an
internal compiler contract, not arbitrary language-visible byte offsets.

Remaining refactoring candidates: duplicated signed-index normalization
across array ABIs and exhaustive instruction dispatch updates. Do not merge
packed integer and generic array ABIs without evidence. The grouped SoA
representation is not the independent-column target. Prioritize column-level
CoW with explicit ownership/audit contracts over new special-case kernels.

## Matched update workload

262,147 three-i64 records, one retained snapshot, eight passes incrementing
one field of each row. Construction and final checksum included. Clang 17 -O2,
Linux x86-64, nine rotating wall-clock process repetitions, no LTO. Separate
instrumented runs measure requested runtime backing heap and ownership counts.
All variants produce the same checksum. Raw samples and counters:
`soa-column-writes-clang17-O2.json`.

| Variant | Median ms | Peak requested bytes | CoW clones | Logical rows copied |
| --- | ---: | ---: | ---: | ---: |
| Array row | 43.427 | 18874568 | 1 | 262147 |
| SoA row | 75.706 | 18874568 | 1 | 262147 |
| SoA column | 27.870 | 18874568 | 1 | 262147 |

All three have 18 growth calls and identical allocation and CoW counters.
Direct column writes are 2.72x faster than grouped row updates and 1.56x
faster than AoS updates here. No SIMD or column-only CoW benefit is claimed.
This is one workload, not a general throughput or promotion result.

## Validation and reproduction

34 selected regression scripts passed, including independent generation-2
bootstrap, compiler-process ARC, arrays, nested updates, managed collections,
loan MIR/operands and slot occupancy, SoA reduction and kernel tests. The
extended explicit-SoA test was rerun after fixing the positive-control MIR
fixture's cleanup list (trivial records are still ownership slots). It now
asserts a valid loan and the exact two mutation rejection diagnostics.
The final column-write suite additionally executes independent loan
instrumentation and ARC audit; sanitizer-enabled runs passed. The six ordinary
ownership policies emit byte-identical C on the preceding source graph.
Full suite, GCC bootstrap, Windows, MemorySanitizer and compiler-wide resource
profiling were not rerun. No current interpreter exists; no experimental
policy is promoted. Native read-only kernel span provenance remains a separate
audit gap inherited from the earlier reduction experiment.

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_explicit_soa.py
CC=clang SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_soa_column_writes.py
python tools/benchmark_soa_column_writes.py --cc clang --json .build/column-writes.json
```
