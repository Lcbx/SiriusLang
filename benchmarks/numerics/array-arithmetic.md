# Rank-one integer array arithmetic

The existing specialized `S_Array_i64` representation suffices for ordinary
array and projected SoA column arithmetic. No new logical MIR variants or
SIMDe dependency are required. The semantic and typed-MIR type checker share
`IR.integer_arithmetic_type`; the emitter dispatches by the verified result
type and emits an owned store for array results. The legacy untyped Program
API remains scalar. Runtime kernels borrow the array operands, validate
lengths, and select the broadcast case before entering a contiguous loop.
The scalar argument is carried separately from its null array pointer.
A fresh result prevents aliasing with either input. All input lengths and
contents remain unchanged, including repeated operands and snapshots.

The supported shape cases are equal lengths, an ordinary scalar, or one
singleton array. Broadcasting a singleton against length zero produces
length zero. Incompatible lengths trap first; no individual cell operation
runs for an empty result. Wrapping addition, subtraction, multiplication and
negation use unsigned arithmetic followed by a bit-preserving conversion.
Division and remainder follow the current scalar traps, in index order.
Neither floating-point arithmetic nor implicit recursive arithmetic on
nested arrays or SoA values is introduced. Generic inferred results can
require annotations when they depend on two independent unknown operand
types. No general expression type-inference or kernel fusion pass is added.

Escape reporting identifies a distinct fresh dynamic allocation site for
an array arithmetic instruction. Ordinary generated code uses the same
runtime kernels when ARC, loan or slot auditing is enabled. As with other
runtime operations, the MIR loan tools check the call operands and owning
stores; they do not prove the internal C loop implementation.

## Measurements

Clang 17 `-O2`, baseline x86-64 ISA, 262,147 elements, 32 passes, nine rotating
wall-clock repetitions. The program builds two integer arrays, retains an
original snapshot and repeatedly computes a new array. Addition uses two
arrays; multiplication broadcasts scalar 3. All variants verify the same
first/last/snapshot values, including modular multiplication overflow.
The append reference implements equivalent arithmetic in a Sirius loop with
checked indexing and appends. The scalar kernel disables loop and SLP
vectorization in both generated C and the runtime; the auto build enables
ordinary `-O2` vectorization. Memory profiles are separate optimized runs.
The timing run was CPU-pinned but overlapped other regression work, so it
is directional evidence rather than an isolated performance guarantee.

| Operation | Append reference (ms) | Scalar kernel (ms) | Auto kernel (ms) |
| --- | ---: | ---: | ---: |
| Addition | 68.682 | 14.123 | 12.300 |
| Scalar multiplication | 47.000 | 12.884 | 11.358 |

| Metric (both operations) | Append reference | Kernel |
| --- | ---: | ---: |
| Peak requested heap (bytes) | 16,777,312 | 12,583,056 |
| Integer array allocations | 34 | 34 |
| Integer array growth requests | 680 | 40 |
| CoW clones | 0 | 0 |
| CoW copied elements | 0 | 0 |

The primary improvement is exact-size allocation and a contiguous loop
without per-cell runtime calls. The incremental auto-vectorization effect
is smaller: about 13% for addition and 12% for multiplication on this
workload. Clang reports vectorization width two and interleave two for all
three broadcast cases of addition, subtraction and multiplication. No
vectorization claim is made for division or remainder. Memory savings
come from reducing overcapacity, not from ownership transfers or fewer
result allocations. Timing includes process startup and input construction;
no general SIMD throughput conclusion follows. No in-place update or
intermediate allocation elimination has been implemented.

Raw timings, profiles, compiler remarks and source/ABI hashes are in
`array-arithmetic-clang17-O2.json`.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_arithmetic.py
python tools/benchmark_array_arithmetic.py --json benchmarks/numerics/array-arithmetic-clang17-O2.json
```

The focused suite exercises all six ownership policies, both operand
orders, singleton and empty cases, signed overflow, invalid types, trap
ordering, inferred and linked-generic results, SoA replacement, typed MIR,
independent slot/loan auditing, exact ARC checks and optional ASan/UBSan.
The report and benchmark are for the current unfused arithmetic milestone.

## Validation of this revision

The new arithmetic suite and 23 existing selected regression scripts passed
(24 distinct scripts). The independent generation-2 bootstrap fixed point,
compiler-process ARC audit and layout check passed. All six ownership
policies emitted byte-identical ordinary C on the preceding source graph.
The full suite, GCC bootstrap, Windows, MemorySanitizer and compiler-wide
resource profiling were not rerun. The independent loan and slot audits
check the kernel call operands; internal C loops are covered by differential
execution, exact ARC checks and sanitizers rather than a MIR-level proof.
