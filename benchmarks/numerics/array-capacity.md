# Typed empty array reservations

`Array[T].with_capacity(n)` separates allocation from initialization. It works
with ordinary array element descriptors, including managed elements. `len` is
zero until append initializes a cell; indexing and ARC scans use logical length,
not capacity. The integer and generic storage allocators share their normal
allocation path with a separate capacity parameter. The optional historical
SoA layout allocates exactly the requested capacity per primitive column.

## Matched mixed-type map comparison

Run `python tools/benchmark_array_capacity.py --json benchmarks/numerics/array-capacity-clang17-O2.json`.
The checked-in JSON records compiler/runtime hashes, compiler flags, every
sample, complete ownership counters and memory ledgers. Clang 17 `-O2
-march=native -ffp-contract=off`, 262,147 i64 input elements, 32 invocations of
`widen(x) = f64(x) + 0.5`, nine alternating timed repetitions. Every output
and original input cell is checked in each invocation; times include those
checks, input construction, startup and teardown. The input construction is
identical in all three variants. Requested bytes exclude allocator metadata.

| Variant | Median ms | Generic growth calls | Generic births | Generic clones | Peak heap bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary `map_append`, empty output | 218.393 | 576 | 32 | 0 | 8,388,688 |
| Ordinary `map_append`, reserved output | 219.222 | 0 | 32 | 0 | 6,291,560 |
| Named intrinsic | 148.306 | 0 | 32 | 0 | 6,291,560 |

Preallocation removes all 18 result-buffer growth calls per invocation and
reduces total peak requested bytes by about 25%; it does not reduce the number
of result array headers/payload allocations and shows no timing improvement in
this sample. All three profiles retain the same 20 input-array growth calls.
The reserved result's peak capacity is exactly 2,097,176 bytes versus 4,194,304
for the growing result. `resize_in` and `resize_out` are allocator request sizes,
not measured copied bytes. The remaining gap to intrinsic mapping motivates
investigating per-append work, not further map-specific compiler handling.

The library example supplies a concrete result type. Inferring a type and
constructing it from an arbitrary callback signature remains future work; no
first-class type value, uninitialized array API, or change to generic function
semantics is introduced. Capacity is a hint, not an observable part of value
identity, and a shared-array CoW detach need not preserve it.
