# Straight-line integer expression-DAG fusion

## Scope and proof

The C backend recognizes a bounded, straight-line, verified MIR function returning
`Array[i64]`. The value-version map and typed expression DAG preserve operand
identity independently of physical slot reuse. The planner accepts wrapping
addition, subtraction, multiplication and unary negation, scalar constants,
copy/move/clear ownership instructions and a single return. It rejects unsupported
operand types, dead array operations, division/remainder, calls, mutation and
control flow, and requires at least two contributing array operations. The 160-PC
limit is an implementation heuristic, not a language restriction.

Every needed array node has its shape computed in original instruction order.
The shared rank-one rule is used for array-array combinations. Scalar or identical
node operands cannot introduce a shape trap. If a valid final shape is nonzero,
each contributing leaf is singleton or has that final length. A zero-length
intermediate cannot later become nonempty. This allows one traversal of the final
length without intermediate buffers, including repeated DAG operands. The
contiguous equal-length path permits C compiler vectorization; the generic
singleton path repeats cell zero. Unsigned operations and bit-preserving result
stores preserve scalar wrapping. No cell operation can trap. Empty results read
no cells. Allocation failure ordering is not guaranteed.

Original owned parameter credits are held until exit and released once. Borrowed
inputs are not changed. The result is a fresh exact-length ordinary integer array.
Holding original credits can delay reclamation compared with the unfused MIR.
Native ARC builds register the actual output cell and original owned parameter
roots, checking exact frames at entry and exit when root auditing is enabled.
Independent loan and physical slot checkers use the labeled MIR reference and
report excluded fused kernels explicitly. `--escape-report` emits the reference
so reported allocation sites are real executed sites. The `SIRIUS_ARRAY_UNFUSED_REFERENCE`
C macro also selects the reference. This optimization does not yet fuse arbitrary
regions or direct column assignments in larger functions; callers can pass an
ordinary projected column to a fused expression function.

## Reproduction

```sh
python tools/generate_bootstrap.py --check
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_fusion.py
python tools/benchmark_array_fusion.py --cc clang --json .build/array-fusion.json
```

The benchmark compiles one source and the same generated C for each workload,
selecting the original MIR or the fused branch by C flags. The fused scalar build
disables loop and SLP vectorization. Requested heap bytes exclude allocator metadata
and RSS. Timings are end-to-end including input construction and output allocation.

## Matched results

Linux x86-64, AMD EPYC 9V74, Clang 17 `-O2`, baseline ISA, pinned to
CPU 0, after the selected regression run completed. 262,147 elements,
32 passes, nine rotating timing repetitions; retained initial array snapshot.
The workload is `a * 3 + b - 1`, with `b` either full-length or singleton.
Raw results: [array-fusion-clang17-O2.json](array-fusion-clang17-O2.json).

| Workload | Unfused auto | Fused scalar | Fused auto | Speedup (auto) |
| --- | ---: | ---: | ---: | ---: |
| Equal length | 27.334 ms | 10.652 ms | 9.204 ms | 2.97x |
| Singleton | 24.687 ms | 10.331 ms | 10.208 ms | 2.42x |

| Metric | Equal length, unfused → fused | Singleton, unfused → fused |
| --- | ---: | ---: |
| Requested heap peak | 14.00 → 12.00 MiB | 10.00 → 8.00 MiB |
| Result array allocations | 96 → 32 | 96 → 32 |
| All i64 array allocations | 98 → 34 | 98 → 34 |
| Cumulative i64 allocation requests (excluding growth) | 201,331,248 → 67,110,448 bytes | 201,331,256 → 67,110,456 bytes |
| Growth requests | 40 → 40 | 20 → 20 |
| CoW clones | 0 → 0 | 0 → 0 |

Clang reports two-lane vectorization with interleave count two for the emitted
contiguous loop. The singleton path does not receive a separate vectorization
remark; its timing improvement is predominantly fusion, not SIMD. The equal
length scalar-to-auto comparison is about 13.6% lower elapsed time. All variants
check the same expected wrapping results and retained snapshot. No universal
performance guarantee follows from these workloads. The allocation savings
are not CoW savings; the unfused baseline already uses exact-sized results.

## Validation

The new regression covers the compatible 0/1/3/5-length cross-product,
intermediate singleton expansion, repeated DAG operands, local reassignments,
wrapping limits, borrowed and owned parameters, unused parameters, aliased
arguments, snapshots and SoA column replacement through a fused helper. Both
native and unfused builds pass exact ARC root checks in all six ownership
policies. Shape traps, dead potentially trapping array computations, division
traps and observable side effects are exercised. The native branch also passes
ASan/UBSan and the optional empty-array sentinel configuration. Independent
loan/slot tools check the ordinary reference and report exclusions separately.

The regenerated seed reaches the independent generation-2 fixed point. On
the preceding array-arithmetic compiler source graph all six ownership
policies reproduce the preceding C byte-for-byte. The 36 selected code and
tooling regression scripts passed; the repository layout check initially
found the not-yet-written report link and passed on rerun after completion.
The full suite, GCC bootstrap, Windows, MemorySanitizer and compiler-wide
resource profiling were not rerun. Native fusion does not yet have independent
MIR-level provenance/slot auditing of the optimized branch; actual native ARC
roots are checked directly. No SIMDe dependency or experimental policy
promotion was needed.
