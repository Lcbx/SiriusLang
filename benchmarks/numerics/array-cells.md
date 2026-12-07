# Ordinary checked array-cell access

Expose checked ordinary trivial-cell reads and unique writes to the native C
optimizer using the verified layout descriptor, without recognizing specific
loops. Shared writes retain the original CoW runtime path; managed elements,
optional and consuming reads, and explicit SoA row/column operations retain
their existing paths. The old automatic SoA storage scatters through its
original helper rather than treating packed columns as a padded C row.

The `SIRIUS_ARRAY_CELL_SLOW` build uses the original checked access/update
calls after validation for differential execution. There is no escaping
interior pointer, and no loop-wide uniqueness or bounds proof.

Reproduce the paired measurements with:

```sh
python tools/benchmark_array_cells.py --baseline-compiler /path/to/preceding/compiler --json .build/array-cells.json
```

## Matched end-to-end comparison

Clang 17, `-O2 -march=native -ffp-contract=off`, 262147 elements, 32 passes,
11 alternating repetitions after warmup. Input construction and full output
and retained-snapshot validation are included. Both compilers' emitted C
links the same final runtime. The slow-cell reference uses the current
emitted C and additional layout validation, so it is not precisely the old
emitter. See [raw samples, hashes and byte/ownership counters](array-cells-clang17-native.json).

| Workload | Previous (ms) | Current (ms) | Slow-cell reference (ms) |
| --- | ---: | ---: | ---: |
| f64 generic library map | 133.884 | 33.011 | 120.592 |
| i64 indexed updates | 30.717 | 10.715 | 37.427 |
| Trivial record (i64, bool) updates | 196.012 | 166.378 | 196.354 |

Every ordinary-loop variant allocates two arrays and detaches one snapshot
(262147 copied cells). For each workload the full memory, ownership and
peak-buffer reports are identical across the three variants. Peak requested
heap is 6291592 B (f64), 6291528 B (i64), and 12583072 B (record). The
existing fresh-result f64 map intrinsic takes 26.017 ms, allocates 33 arrays,
and peaks at 8388824 B in the same workload. Ordinary map is now about 27%
slower, with one fewer live buffer at peak. This does not compare N-ary,
mixed-type or fused map variants, nor establish general SIMD throughput.
The speedup is chiefly removal of calls and temporary-cell preparation, not
an allocation elimination or a proof that every array access is in bounds.

## Compiler process

The optional `--compiler-graph /path/to/preceding/src --compiler-repeats 5`
argument measures both compilers on the same preceding source graph after a
warmup; the compilers themselves use the project's normal `-O0` build flags.
Median compilation time is 3.462 s before and 3.374 s after; median peak RSS
is 37060 and 36600 KiB respectively. Output is deterministic per compiler
and differs between emitters because of the new helper calls. This small
sample indicates no obvious compilation-time regression, not a general
compiler speed claim.

## Correctness and limitations

The new focused suite exercises all six ownership policies, both helper
paths, exact ARC root checks, independent slot and loan checks, Clang and GCC
ASan/UBSan, array growth, snapshots created before and during a loop, bool
cell layout, trivial records, enum/function cells, managed-array fallback,
negative/extreme indices, empty arrays and ABI mismatch traps. The automatic
SoA fallback validates the descriptor's padded row size rather than its
packed byte count; the new packed-row regression caught and then verified
that correction. Both original allocation-budget tests, independent
bootstrap fixed point and compiler-process ARC audit passed. The broad
100-script inventory passed, counting the corrected new test's rerun.

The initial helper-name experiment was regenerated from the preceding seed
when its intermediate bootstrap referred to now-renamed helpers. No
intermediate ABI is shipped; the final committed bootstrap has an independent
generation-2 fixed point. Windows, MSan and an independent GCC bootstrap
were not tested. No loop-level bounds/uniqueness hoisting, mixed-type result
preallocation, managed callback signatures or intrinsic removal is claimed.
