# Ownership-aware fused integer-array results

## Implementation and proof boundary

The existing bounded expression DAG is now shared by MIR ownership analysis
and the C emitter (`IR.plan_array_fusion`). When fusion is enabled, the
borrow-inference fixed point starts with one preferred owned argument: the
first contributing integer-array parameter of an eligible plan. Other arguments
remain subject to ordinary demand inference. Existing explicit ownership maps
are not overridden. The cheap `array_fusion_candidate` gate avoids empty plan
allocations for unrelated functions. This is a calling-convention preference,
not a promise that the input is unique; callers may need to retain a live value.
The ordinary last-use machinery decides whether to transfer a credit. The
pre-inference plan is not cached, and native emission independently rechecks
eligibility after ownership elaboration. The final plan may reject a function
that was initially eligible.

All broadcast lengths are computed in original DAG order before storage
selection. After these checks, the kernel may transfer an owned contributing
parameter to its result if it has exactly the result length, refcount one,
and no equal pointer among any other array parameters (including unused and
borrowed parameters). Immortal empty sentinels fail the refcount test. Local
read aliases are captured before clearing the selected parameter root. Because
all cell operations are nontrapping wrapping arithmetic and a full-length
leaf is accessed at the current index before writing that index, reuse cannot
change another element's computation. A length-one leaf which expands cannot
be reused. No capacity, length, or array ABI change is necessary. A failed
check selects a fresh exact-length result. Other owned parameter credits are
released once. Allocation-failure ordering remains outside the proof.

Exact native ARC frames check the actual input and result roots at entry,
after selection, and exit. Independent loan and slot tools still verify the
retained labeled MIR reference, not the native kernel's local aliases.
`SIRIUS_ARRAY_FRESH_RESULT` disables buffer reuse while keeping the same
inferred convention and fused computation. `SIRIUS_ARRAY_UNFUSED_REFERENCE`
selects the ordinary MIR path; escape reporting still disables outlining and
native fusion and does not request the preferred owned kernel argument.

## Reproduction

```sh
python tools/generate_bootstrap.py --check
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_reuse.py
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_fusion.py
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_regions.py
python tools/benchmark_array_fusion.py --cc clang --region array --compare-reuse --json .build/reuse-array.json
python tools/benchmark_array_fusion.py --cc clang --region soa --compare-reuse --json .build/reuse-soa.json
```

Add `--previous-fused-compiler /path/to/preceding-compiler` for the previous
region-fusion compiler baseline. Both compiler binaries were built from their
committed bootstraps using Clang 17 `-O2`, linking the same runtime. The
benchmark records the current bootstrap and generated C digests. The measured
programs update `a = a * 3 + b - 1` or `a.mass = a.mass * 3 + b - 1`, with a
retained original snapshot, 262,147 elements, 32 passes and nine rotating
repetitions pinned to CPU 4. RHS `b` is full-length or singleton. All variants
check the same expected result and snapshot. Timings include construction and
updates, and overlap the final compiler-audit run, so are directional rather
than an isolated performance guarantee.

## Measurements

Linux x86-64, Clang 17 `-O2`, baseline ISA. Requested heap bytes exclude
allocator bookkeeping and RSS. Cumulative requested allocation bytes exclude
growth requests.

| Workload | Previous fused | Forced fresh, current | Reuse enabled, scalar | Reuse enabled, auto |
| --- | ---: | ---: | ---: | ---: |
| Array, equal | 9.732 ms | 10.487 ms | 9.704 ms | 9.263 ms |
| Array, singleton | 13.206 ms | 12.462 ms | 10.217 ms | 9.535 ms |
| SoA, equal | 14.424 ms | 14.059 ms | 17.282 ms | 14.698 ms |
| SoA, singleton | 12.335 ms | 12.258 ms | 11.758 ms | 12.302 ms |

| Workload | Previous / fresh peak bytes | Reuse peak bytes | Integer array allocations, previous → reuse |
| --- | ---: | ---: | ---: |
| Array, equal | 12,583,056 | 10,485,856 | 34 → 3 |
| Array, singleton | 8,388,760 | 6,291,560 | 34 → 3 |
| SoA, equal | 16,777,384 | 16,777,384 | 35 → 35 |
| SoA, singleton | 12,583,088 | 12,583,088 | 35 → 35 |

Ordinary array result allocations fall from 32 to one; the first update must
allocate because the snapshot is still live. The remaining 31 passes reuse
the uniquely owned result. Cumulative i64 allocation requests fall by
65,013,200 bytes in either array case (excluding growth). This is not a
reduction in CoW clone volume. Peak heap falls by 2,097,200 bytes. Clang
reports two-lane vectorization with interleaving for the contiguous fast
path. No separate SIMD benefit is established for the singleton branch.

The enclosing SoA retains the original column through the call, so projection
leaves a second ownership credit and the uniqueness guard always falls back.
The SoA workload has unchanged allocations and peak heap, with mixed timing
and no speed improvement established. The next meaningful target is safe
column extraction/writeback for self-transformations, not further kernel
recognizers. Prefer preserving the equal-length invariant and existing loan
proofs over forcing transfer. The ordinary-array timing benefit varies by
workload, and some callers may pay additional ARC traffic to supply an owned
argument. The first-parameter preference does not try to predict runtime
broadcast shapes or choose an input from call-site liveness. Retained capacity
can be greater than a fresh result's exact capacity.

Raw measurements: [array](array-reuse-array-clang17-O2.json),
[SoA](array-reuse-soa-clang17-O2.json).

## Compiler process and validation

The final compiler and the preceding region-fusion compiler generate
byte-identical C for the exact preceding source graph under all six ownership
policies. On that graph, using Clang 17 `-O2` with the runtime memory and
ownership profiles, default peak heap is 24,889,614 → 24,889,608 bytes and
combined peak is 26,504,848 → 26,504,842 bytes. Allocation calls change from
4,770,491 to 4,770,539 (default) and 5,372,245 to 5,372,290 (combined).
The first version of the refactor added 1,956 requests on both policies from
allocating empty plans; the final cheap gate removes almost all of that
increase. Compiler execution speed was not measured. See the
[matched compiler profile](array-reuse-compiler-clang17-O2.json).

The broad 32-script array/SoA/ARC/loan/ownership regression selection passed
before the final cheap candidate-gate refinement. The final five-script
selection passed (fusion, regions, reuse, independent bootstrap, compiler
process ARC), including ASan/UBSan for the focused kernel tests. The new
compiled-function probe checks actual ARC allocation identity and capacity,
shared snapshots, borrowed and expanding singleton fallback, a defensive
repeated-pointer case, and the unchanged original input at a shape trap.
The ordinary bootstrap reaches generation two. Native fusion tests compare
reuse, fresh fused and unfused execution under all six ownership policies.
The independent slot and loan audit exclusions remain explicit. Full-suite,
GCC bootstrap, Windows and MemorySanitizer validation were not performed.
