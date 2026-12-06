# Release decoded borrow-inference flows after each rewrite

`ir.infer_borrows_checked` first verifies the elaborated module, decodes all
bodies and computes a module-wide fixed point for ownership demand and call
conventions, including recursive groups. It then rewrites functions in their
original order. No later rewrite consults a preceding function's decoded
flows. Replacing that row with a shared local empty `Array[Flow]` releases
its backing allocation and managed children after the function has been
rewritten. No re-decoding, verification change, allocator ABI change or
runtime sentinel is involved. The empty placeholder is an ordinary typed
array value, not static storage. It needs no element payload under the lazy
allocation experiment.

## Reproduction

Use the preceding project archive (`sirius-array-sites.zip`) as the unchanged
workload and baseline host; use the current committed bootstrap as the second
host. For example, from the current repository:

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --json .build/mir-lifetimes-eager.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --lazy --repeats 0 --json .build/mir-lifetimes-lazy.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc gcc --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --lazy --repeats 0 --json .build/mir-lifetimes-lazy-gcc.json
```

The tool records source, host and runtime hashes, checks output hashes across
hosts and requires identical profiles on two executions per row. It uses
ordinary heap-string host C with the existing requested-byte and ownership
counters (no ARC frame initialization or array-site header instrumentation).
Dense and reuse refer to requested output, not host layout. The optional
ordinary timing path was not exercised in this experiment.

## Matched Linux x86-64 results

Clang 17 `-O2`, same preceding compiler input for both hosts. GCC 14.2 `-O2`
reproduces all four lazy profile rows exactly, including output hashes.

| Runtime policy / requested C | Peak heap before (B) | After (B) | Generic payload peak before (B) | After (B) |
| --- | ---: | ---: | ---: | ---: |
| Eager / dense | 33,414,005 | 29,606,452 | 28,923,968 | 24,294,160 |
| Eager / reuse | 33,414,017 | 29,606,464 | 28,923,968 | 24,294,160 |
| Lazy / dense | 33,411,445 | 29,603,892 | 28,921,408 | 24,291,136 |
| Lazy / reuse | 33,411,457 | 29,603,904 | 28,921,408 | 24,291,136 |

The overall peak falls by 3,807,553 bytes (3.63 MiB, 11.4%); the independent
generic payload peak falls by about 4.63 MB (16.0%). These category maxima
are not simultaneous. The i64 array contribution at the total heap peak
increases from 4,681,672 to 6,567,400 bytes in the lazy dense comparison,
consistent with a change in the composition of the peak. We have not located
the new peak at an exact compiler instruction or attributed it to a new
constructor lineage. The benefit is earlier release, not lower cumulative
payload creation or copy volume.

| Lazy dense ownership counter | Before | After |
| --- | ---: | ---: |
| Fresh allocator calls | 4,554,445 | 4,554,446 |
| Reallocation calls | 241,815 | 241,815 |
| Generic header creations | 47,437 | 47,438 |
| Generic array retains | 2,511,846 | 2,512,137 |
| Generic CoW clones | 3,361 | 3,361 |
| Generic elements copied | 1,014,490 | 1,014,490 |
| Peak live backing objects | 38,552 | 38,552 |

The 291 rewritten functions add 291 retains and 292 releases with one
shared empty row (one extra allocation under lazy, two under eager). An
initial separate-placeholder variant added 291 headers for effectively the
same peak reduction; it was replaced with the shared local value. Peak
live object counts, resize request volumes and CoW copies are unchanged.
String-byte totals can differ slightly due to executable and output names
in argv; object counts are identical. These are requested backing bytes,
not RSS, allocator overhead, fragmentation, or allocator-internal copy
volume. No new elapsed-time measurements were taken.

## Validation and follow-up

All six ordinary ownership policies emitted byte-identical C on the
preceding source graph using the final host. The regenerated bootstrap
reproduced its C at generation 2 and passed the independent bootstrap
`--check`. Seven selected Clang regression scripts passed on the final
version: ARC MIR checks, array sites, borrow inference, compiler-process ARC
(including self-compilation and negative cases), memory profiling, ownership
IR, and independent slot occupancy. The complete suite, GCC regression suite,
MemorySanitizer, native Windows execution and pooled host benchmarks were not
run. An interim test ran while source/seed were being updated and failed its
output equality check; rerunning against the finalized source and seed passed.

Original raw and elaborated module snapshots are still retained through
various stages. The next lifetime investigation should separate signatures
needed for cross-function validation from superseded instruction bodies,
without weakening verification or adding a large intermediate cache.
Independently, `decode_body` knows its nonzero final element count and is
still a leading resize-volume contributor; investigate exact-capacity
construction while preserving lazy payload allocation for genuinely empty
arrays. No ownership or empty-array policy is promoted by this change.
