# Rank-one binary64 array arithmetic

## Implementation

`Array[f64]` accepts homogeneous scalar/array addition, subtraction,
multiplication, division and unary negation. The existing arithmetic MIR
instructions use the shared `IR.numeric_arithmetic_type` and
`IR.numeric_negation_type` predicates for both numeric types. A scalar must
match the array's cell type. Remainder remains integer-only. No mixed numeric
promotion, direct SoA arithmetic or multidimensional broadcasting is added.
The signature inference pass recognizes homogeneous numeric array literals and
explicit empty numeric arrays; the canonical float array type is interned
before inference when the module mentions f64 or floating literals. Generic
parameter-derived result inference is tested across module boundaries.

The emitter calls the appropriate ordinary ARC-aware store with a fresh
owned generic array result. Both integer and floating runtime kernels share
the rank-one broadcast-length rule and the three specialized traversal cases.
The float kernels use the ordinary generic exact-length allocator and trivial
`double` cells, with no child callbacks. Inputs are borrowed and can alias;
output is separate. Shape validation precedes allocation and cell evaluation.
Empty compatible shapes evaluate no cells. Negative zero requires actual
unary negation, not subtraction from zero. Float division is IEEE binary64;
zero divisors do not trigger the integer divisor checks. Separate array
operations preserve rounding boundaries. The runtime now also rejects
fast-math/finite-only builds and excess-precision evaluation, including builds
for integer-only programs. Both native translation units must use strict FP
flags and the normal floating environment. There is no new array ABI.

Escape reporting labels fresh float allocations `array-f64-computed` rather
than an integer array site. Scalar float arithmetic is no longer misreported
as allocating an array. Fusion, region outlining and input reuse remain
integer-only. Native ARC, loan and slot checks use the ordinary MIR path.

## Reproduction

```
python tools/generate_bootstrap.py --check
SIRIUS_TEST_SANITIZERS=1 CC=clang python tests/test_rewrite_f64_array.py
CC=gcc python tests/test_rewrite_f64_array.py
python tools/benchmark_array_arithmetic.py --cell f64 --json .build/f64-array.json
```

The benchmark compares ordinary Sirius append loops with fresh exact-length
kernels, both with and without C auto-vectorization. Inputs contain 262,147
binary64 cells, with 32 update passes and a retained input snapshot. There
are nine rotating timing repetitions, including input construction and result
allocation, using Clang 17 `-O2 -ffp-contract=off`, baseline ISA, Linux x86-64.
The reference is the same compiler and runtime. All variants compare expected
output and preserved snapshot values. The final timing run was pinned to CPU 4 after the regression builds completed.
These end-to-end timings remain workload-specific.

| Workload | Append reference | Nonvectorized kernel | Auto-vectorized kernel |
| --- | ---: | ---: | ---: |
| Array addition | 141.55 ms | 17.62 ms | 16.75 ms |
| Scalar multiplication | 129.25 ms | 16.73 ms | 15.81 ms |

Clang reports width-two loop vectorization for all three broadcasting cases
of add, sub, mul and div, and for unary negation. The speedup is predominantly
from removing per-cell runtime calls and allocating the exact result length;
auto-vectorization adds a smaller benefit. The benchmark does not isolate
individual loop execution from setup, and is not a SIMDe comparison.

| Metric (both workloads) | Append reference | Kernel |
| --- | ---: | ---: |
| Peak requested heap | 16,777,440 bytes | 12,583,184 bytes |
| Generic array creations | 34 | 34 |
| Generic array growth requests | 612 | 36 |
| Generic array CoW clones | 0 | 0 |

Memory figures are requested backing allocations, not RSS. There are still
32 fresh numerical results; savings are due to avoiding excess capacity,
not fusion or ownership reuse. Raw measurements: [JSON](f64-array-clang17-O2.json).

## Validation and limitations

The new focused suite passed with Clang 17 in all six ownership modes,
optimized strict FP builds (baseline and native ISA), exact ARC, independent
loan and slot checks and ASan/UBSan. It checks signed zeros, NaN and infinity,
subnormal underflow, overflow, the noncontracted multiply/subtract example,
scalar and singleton broadcasting, empty shapes, shape and SoA length traps,
operand evaluation order, snapshots, linked generics, invalid source and
malformed typed MIR. Fast-math compilation of the runtime is rejected. The same focused suite
also passed with GCC 14.2, including its sanitizer run.

All 31 selected existing regression scripts passed before the final scalar
predicate fast-path refinement. The final implementation passed eight focused
scripts (including the new floating array suite), independent bootstrap at
generation 2, and full compiler-process ARC auditing. All six ownership
policies reproduce the preceding compiler's generated C byte-for-byte on the
same preceding source graph. The repository-layout test passed. The full regression suite, independent
GCC bootstrap, Windows,
MemorySanitizer and compiler-wide resource profiles were not rerun.

Next extend the shared numerical DAG planner to strict floating-point
expression fusion. Preserve original shape checks, cell operation order,
rounding and signed zeros; do not silently contract FMA or reassociate.
Then integrate floating buffer reuse with the existing ownership conventions.
