# Explicit binary64 fused multiply-add

`fma(a, b, c)` evaluates the exact product plus addend with a single
binary64 rounding. It is not a rewrite of ordinary `a * b + c`.
Scalar and rank-one `Array[f64]` operands share the existing homogeneous
numeric type rules. Scalars and singleton arrays broadcast; an empty
array with singleton operands yields an empty result, and incompatible
lengths trap. The ternary MIR instruction participates in the existing
DAG and region planner; a standalone array FMA allocates fresh storage.
Multi-operation fused DAGs may reuse a unique, owned, full-length array
if all other alias and shape checks pass. No floating consuming SoA
wrapper is introduced. C11 `fma` permits hardware FMA or the library
implementation under the existing strict FP flags.

## Validation

`tests/test_rewrite_fma.py` checks scalar rounding against exact rational
arithmetic independently of the C library, including overflow cancellation,
subnormals, signed zeros, nonfinite values, ternary shape combinations,
short and mismatched arrays, snapshots and SoA writeback. It compares all
six ownership modes with the unfused reference, checks slot and loan
metadata, and checks optimized and sanitized native execution. The typed
MIR driver rejects invalid input types, missing slots and result types.
The generic floating-buffer identity probe also exercises a fused FMA DAG.

## Matched performance experiment

Use the existing benchmark harness with the explicit FMA workload:

```sh
python tools/benchmark_array_fusion.py --cc clang --cell f64 --fma --native --compare-reuse --json .build/fma.json
```

The workload performs `fma(a, 3.0, b) - 1.0` over 262,147 elements for 32
passes, retaining one snapshot. The oracle computes endpoint FMA results
with exact rational arithmetic before rounding. Fused, unfused and
forced-fresh variants execute the same source operation and compare outputs.

Clang 17, Linux x86-64, `-O2 -march=native -ffp-contract=off`, nine
repetitions per variant, interleaved order. Times are median elapsed
process time (including input construction and teardown). Peak is
requested live heap bytes, not RSS. Raw evidence:
[fma-clang17-native.json](fma-clang17-native.json).

| Workload | Variant | Median (ms) | Peak (bytes) | Generic arrays created |
| --- | --- | ---: | ---: | ---: |
| Equal length | Unfused | 48.18 | 12,583,184 | 66 |
| Equal length | Fused, scalar | 27.93 | 10,485,952 | 3 |
| Equal length | Fused, automatic | 24.83 | 10,485,952 | 3 |
| Equal length | Fused, forced fresh | 28.31 | 12,583,184 | 34 |
| Singleton | Unfused | 30.31 | 8,388,888 | 66 |
| Singleton | Fused, scalar | 16.22 | 6,291,656 | 3 |
| Singleton | Fused, automatic | 15.26 | 6,291,656 | 3 |
| Singleton | Fused, forced fresh | 20.93 | 8,388,888 | 34 |

All variants agree with the exact-rational endpoint oracle and record zero
CoW clones. Fusion removes one intermediate array per pass; reuse removes
31 of the 32 final allocations because the retained snapshot prevents the
first overwrite. Clang reports vectorization width four, interleave four
for both emitted fused traversal loops. This is native-target evidence,
not a claim that the generic C11 runtime is equally fast on CPUs without
hardware FMA. The scalar and unfused reference branches remain available.
