# Strict binary64 expression-DAG fusion

This report describes the fresh-result baseline. The subsequent [ordinary
floating buffer reuse and allocation-budget investigation](f64-reuse.md)
extends this implementation; its measurements are separate.

## Implementation

Generalize the existing verified homogeneous integer DAG planner and bounded
single-block region outliner to ordinary `Array[f64]`. Both numeric types can
occur in one caller. Addition, subtraction, multiplication, unary negation,
constants, value versions and ownership copies are supported. Division remains
an explicit boundary, as do calls, conversion, control flow and mutation.
Dead array computations must not be erased because they can trap on shape.
The shape DAG is evaluated in original operation order, including intermediate
mismatches before an eventual empty result. Each array node becomes a typed
`double` temporary in the final cell loop. Floating constants use their stored
binary64 bits, and unary negation is not implemented as subtraction from zero.
Scalar subexpressions remain outside the loop. No reassociation or implicit FMA;
normal nearest-even evaluation, `FLT_EVAL_METHOD == 0`, `-ffp-contract=off` and
no unsafe FP flags are required. NaN payload/sign and floating exception flags
are not language guarantees.

Floating kernels always return fresh results and do not request the integer
kernel's preferred owned argument or consuming column wrapper. `s_array_f64_data`
checks the ordinary trivial-cell layout and returns a borrowed `const double *`;
`s_array_f64_make` returns a fresh ordinary generic array with exact length and
its initialization span. Both are internal runtime interfaces, not source-level
pointers. No new MIR instruction or buffer layout is introduced. Native roots
are registered with exact ARC, and the independent MIR tools validate the
retained reference. The latter reject unrecognized native envelopes rather than
silently dropping them. `SIRIUS_ARRAY_UNFUSED_REFERENCE` selects the reference;
`--escape-report` continues to disable outlining and fusion.

## Matched measurement

Linux x86-64, Clang 17 `-O2 -ffp-contract=off`, baseline ISA, 262,147 elements,
32 transformations (`a * 3.0 + b - 1.0`), one retained snapshot, nine rotating
wall-clock repetitions pinned to CPU 0 after focused tests and before the broad
regression run. Both the preceding and current compiler outputs link the same
runtime. All checksums match the independent Python binary64 calculation.
`unfused` selects the current compiler's outlined reference, while `previous`
is actual output of the preceding compiler, which has no floating fusion.
Scalar disables loop and SLP vectorization.

| Workload | Previous ms | Unfused ms | Fused scalar ms | Fused auto ms |
| --- | ---: | ---: | ---: | ---: |
| Array, equal lengths | 20.927 | 21.381 | 17.509 | 16.359 |
| Array, singleton | 13.762 | 15.493 | 12.788 | 12.568 |
| SoA, equal lengths | 21.502 | 21.913 | 17.323 | 16.683 |
| SoA, singleton | 27.021 | 27.125 | 13.573 | 14.226 |

Clang reports width-two vectorization with interleaving of the contiguous
fused loop. The singleton branch does not receive a separate vectorization
remark; the measured singleton SoA auto build is slower than its scalar build.
Relative to the actual preceding compiler, fused auto is approximately 1.28x,
1.09x, 1.29x and 1.90x faster respectively. The outlined reference can retain an
additional intermediate allocation at peak and is slower than the previous
ordinary array code, so it is not the sole baseline. These end-to-end timings
include construction and replacement, and are not an isolated SIMD throughput
measurement.

| Workload | Previous peak bytes | Fused peak bytes |
| --- | ---: | ---: |
| Array, equal lengths | 12,583,184 | 12,583,184 |
| Array, singleton | 8,388,888 | 8,388,888 |
| SoA, equal lengths | 18,874,744 | 16,777,512 |
| SoA, singleton | 14,680,448 | 12,583,216 |

All workloads reduce numerical result creations from 96 to 32 and generic array
creations from 98 to 34. Cumulative requested `array_data` allocation bytes
fall from about 201.33 MB to 67.11 MB; growth requests and CoW clones are
unchanged. Ordinary array peak is unchanged; SoA peak decreases by 2,097,232
bytes. These are requested backing bytes, not RSS. Neither input reuse nor
new SIMD intrinsics contribute to these savings.

## Matched compiler-process profile

On the preceding compiler source graph, both hosts use Clang 17 `-O2` and the
same profiled runtime. Dense peak requested heap is 25,438,449 -> 25,438,448
bytes; combined is 27,232,019 -> 27,232,018 bytes. Allocation calls and CoW
clone/copy metrics are unchanged. Dense generic array retain/release counts
each increase by 562, and combined by 559. No compiler timing was measured.
The full counters and matching output hashes are recorded in
`f64-fusion-compiler-clang17-O2.json`.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_f64_fusion.py
CC=gcc SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_f64_fusion.py
python tools/benchmark_array_fusion.py --cc clang --cell f64 --region array --baseline-compiler /path/to/previous/compiler --json .build/f64-fusion-array.json
python tools/benchmark_array_fusion.py --cc clang --cell f64 --region soa --baseline-compiler /path/to/previous/compiler --json .build/f64-fusion-soa.json
```

Raw data: `f64-fusion-array-clang17-O2.json`, `f64-fusion-soa-clang17-O2.json`.
Without a preceding compiler the benchmark compares the same generated C's
reference and fused paths; only the former comparison measures outlining costs.

## Validation and limitations

The new regression checks compatible empty/singleton/equal shape combinations,
repeated intermediate nodes, strict multiply/add cancellation, signed zeros,
subnormals, infinities and NaNs, mixed integer and float regions, managed SoA
snapshots and intermediate shape and final column-length traps. All six ownership
policies pass with native and reference ARC; optimized native and reference runs
use baseline and native ISA, and the native kernel passes ASan/UBSan on both
Clang 17 and GCC 14.2. Independent slot and loan audits select the retained
reference, not the native cell loop. Malformed native envelope rejection is
also tested. The previous f64 arithmetic and integer DAG suites pass. The
bootstrap was regenerated at generation 2; the independent bootstrap and
compiler-process ARC self-compilation tests passed. Matched C generation on the
preceding source graph is byte-identical across all six ownership policies.

Floating input-buffer reuse and consuming SoA column wrappers are deliberately
deferred. Scalar/array division is legal but not part of fused regions. The
planner retains the existing bounded whole-function and single-block scope;
no multi-output or cross-block fusion. No compiler-wide timing improvement is claimed.

The 94-script Clang regression inventory was completed in batches: 91 passed
initially and three failed. All three failures were reproduced against the
preceding archive with its compiler and source modules. The record driver had
stale diagnostic expectations for `SetField` after SoA field replacement was
introduced; correcting both expected messages restores that suite (21 valid
ARC-audited and 28 invalid source cases, plus typed MIR). The resulting status
is 92/94 passing. The two remaining pre-existing failures are
`test_rewrite_parser_state.py` (2,824 string creations versus budget 2,800)
and `test_rewrite_semantic_arena.py` (6,481 versus 6,420). Their measured
counters agree exactly with the preceding revision at the failing cases. The
budgets have not been relaxed. Investigating these allocation regressions is
separate from floating fusion. Windows, MemorySanitizer and the independent
GCC bootstrap were not rerun.
