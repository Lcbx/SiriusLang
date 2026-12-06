# Requested backing-allocation bytes

Run from the repository root:

```sh
python tools/benchmark_rewrite_memory.py --cc clang --json .build/memory.json
python tools/benchmark_rewrite_memory.py --cc gcc --cases compiler scratch array_shared dict_shared --json .build/memory-gcc.json
```

The runner builds the committed seed, checks the dense fixed point, and
compares both dense and reused output requests from dense compiler hosts
with the ordinary and pooled string ABIs. The eight smaller workloads use
ordinary ownership policy, at 1,024 and 16,384 iterations. It runs each
profile twice, checks the expected C hash or arithmetic checksum, requires
identical reports, checks conservation of bytes, and reconciles event counts
with the existing ownership profile. It does not time the instrumented code.

For the opt-in flat primitive-record SoA experiment, see [grouped SoA measurements](soa-grouped.md) and [single-column read measurements](soa-column-reads.md) (separate workload and representation).

## Linux x86-64 results

Clang 17 `-O2`, current graph and runtime (`linux-clang17-O2.json`), 36
configurations. GCC 14.2 `-O2` (`linux-gcc14-O2.json`) reproduced every
memory, capacity, ownership and peak-live-buffer counter, and generated C
hash, for its 16-config subset (compiler, scratch and shared accumulation).
Each configuration ran twice.

| Host ABI / requested C | Peak live MiB | Fresh requested MiB | Realloc requested MiB |
| --- | ---: | ---: | ---: |
| Heap / dense | 31.87 | 207.51 | 304.35 |
| Heap / reuse | 31.87 | 221.20 | 331.13 |
| Pooled / dense | 31.89 | 163.63 | 304.35 |
| Pooled / reuse | 31.89 | 178.22 | 331.13 |

At the simultaneous ordinary dense heap peak of 33,414,000 bytes, generic
array payloads account for 28,465,216 bytes (85.2%), i64 arrays (including
headers) for 4,681,672 (14.0%), strings for 141,912 (0.4%), and other headers
and dictionary storage for 125,200. The independent string maximum is
10,497,947 bytes; do not sum category maxima. Pooling lowers cumulative fresh
requests by 46,004,075 bytes (43.87 MiB) but slightly increases the simultaneous
peak (+25,637 bytes). Static storage is outside this accounting. Slot reuse
remains a stack optimization, not a significant heap-peak reduction.

Generic array payloads reach 28,921,408 bytes of logical reserved capacity;
20,065,362 bytes are occupied at the first occurrence of that maximum (69.4%).
The independent maximum unused capacity is 8,909,358 bytes. These measurements
include intermediate growth/clone states; they do not prove the slack can be
removed without a time or copying cost. Generic array payload reallocations
request 248,438,740 bytes cumulatively (77.8% of all realloc request volume).
The next investigation should attribute these peaks and growth requests to
actual allocation sites and element types before trying reserve/growth or
representation changes.

Ordinary heap-string workloads at 16,384 iterations:

| Case | Peak requested bytes | Fresh + realloc requested bytes |
| --- | ---: | ---: |
| Scratch | 179 | 3,991,860 |
| i64 array | 131,096 | 262,520 |
| Record array | 262,221 | 524,317 |
| Dictionary (i64) | 1,867,880 | 2,490,216 |
| Dictionary (record) | 1,966,205 | 2,621,309 |
| Shared array | 262,184 | 1,074,200,600 |
| Shared dictionary | 2,883,768 | 11,815,158,120 |
| Aggregate | 262,221 | 524,317 |

Scratch has a bounded peak (178 bytes at 1,024 iterations, 179 at 16,384),
but its cumulative requests scale with iterations. A scratch allocator might
reduce allocator calls, not the live-byte high-water mark. Shared accumulation
intentionally forces CoW each iteration: the shared dictionary exceeds 11 GiB
of total requests, with a peak under 3 MiB. Regions do not remove those copies.
The ordinary accumulation cases, in contrast, have zero CoW clones.

The counters measure requested backing sizes at runtime allocation hooks,
not allocator rounding, fragmentation, malloc metadata, process RSS or
stack usage. For realloc, the old requested size is replaced by the new
requested size; possible allocator-internal overlap or copying is not
measured. Fresh rehash allocations do include simultaneous old/new tables.
Peak reserved, peak used, and peak slack are independently sampled; only
`used_at_peak_reserved` corresponds to the first occurrence of the maximum
reserved size. Empty generic array placeholders occupy real requested bytes
but have zero logical capacity. Dictionary slot occupancy includes the whole
bucket, not just its key/value payload; separately allocated aligned entries
are counted in `dict_entry`.

Cumulative volume versus peak distinguishes churn from simultaneous storage
pressure, not the lifetime of individual allocations. No per-object age
histogram, region reservation, new RSS, or uninstrumented timing measurements
are part of this report. Windows filesystem scratch, libc and ARC ledger
allocations are not backing allocations and are excluded. Audit builds may
have larger managed headers, so compare like with like. All accounting is
single-threaded like the existing diagnostic counters.

The later [empty-array allocation experiments](empty-arrays.md) compare
static i64 empty headers and lazy generic payloads using these same counters,
with separate uninstrumented timing measurements.

The subsequent [generic array site profile](array-sites.md) separates lazy
payload allocation from the sentinel comparison, attributes the simultaneous
payload peak and growth to constructor lineages, and identifies the
whole-module MIR/decoded-flow snapshots as the next memory target.

The [MIR flow lifetime experiment](mir-lifetimes.md) releases decoded rows
after each borrow rewrite, reducing matched peak requested heap by 3.63 MiB
without changing CoW copies or resize volume.

The [MIR body lifetime experiment](mir-body-overlap.md) separates call ABI
metadata from bodies and rewrites an owned module progressively, reducing
the next matched peak requested heap by 2.55 MiB (9.0%) with unchanged CoW
copy counts. The independent generic payload peak is unchanged.

The [decoded-flow and generic remap investigation](mir-flow-cow.md) reduces
logical generic-array copy volume by 19.2% and matched default peak requested
heap by 16.5%. Exact-capacity construction remains a temporary experiment.
