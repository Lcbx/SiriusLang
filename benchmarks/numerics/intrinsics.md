# Elementwise intrinsic refactoring

The preceding FMA implementation is the baseline. Ordinary call parsing,
checked intrinsic metadata (name, arity, cell type), operand-list MIR and
DAG nodes replace the dedicated FMA syntax and fixed ternary representation.
Unfused array traversal is generated once per used intrinsic; shape checks
precede allocation and direct scalar calls evaluate the cells. Standalone
array calls still return fresh storage. Multi-operation kernels retain the
existing ownership guards. The public spelling remains the reserved builtin
`fma`; library-level intrinsic declarations are a separate design task.

## Matched numerical measurements

Clang 17, Linux x86-64, `-O2 -march=native -ffp-contract=off`, 262147 elements,
32 transformations, retained snapshot. The paired comparison runs the
same generated benchmark under the baseline and refactored compiler/runtime,
rotating the three variants and alternating compiler order, pinned to CPU 4.
One warmup and 21 measured process executions per configuration; exact stdout
checked each time. Other regression processes ran concurrently on other CPUs.

| Workload | Variant | Baseline median ms | Refactor median ms |
| --- | --- | ---: | ---: |
| Equal length | Unfused | 23.505 | 25.617 |
| Equal length | Fused, fresh | 16.237 | 17.096 |
| Equal length | Fused, reuse | 16.257 | 16.063 |
| Singleton | Unfused | 17.649 | 17.565 |
| Singleton | Fused, fresh | 15.063 | 14.914 |
| Singleton | Fused, reuse | 12.004 | 12.325 |

Both versions have 66, 34 and 3 array creations respectively, with zero
CoW clones. Peak requested heap is unchanged (equal length: 12583184 bytes
fresh/unfused, 10485952 reused; singleton: 8388888 and 6291656 bytes).
Separate nine-repeat measurements record the counters and generated C hashes.
Reproduce them in the corresponding baseline and refactored checkouts:

```sh
python tools/benchmark_array_fusion.py --cell f64 --fma --native --compare-reuse --json .build/intrinsics.json
```

The paired timing data are in [intrinsics-paired.json](intrinsics-paired.json),
with [baseline](intrinsics-baseline.json) and [refactor](intrinsics-refactor.json)
profiles. There is no demonstrated speedup; equal-length unfused execution
may be about 9% slower. An uncommitted pointer-stride helper experiment did
not consistently improve the two cases and was discarded. Its
[raw results](intrinsics-helper-experiment.json) are retained for context.

## Compiler comparison

Both compilers compile the preceding FMA compiler's source graph with
`--compile-modules <baseline>/src main <output.c>`. Three measured runs after
warmup, alternating order, CPU 4, peak RSS from `/usr/bin/time -f %M`.
Median time: 3.392 to 3.492 seconds; median peak RSS: 35016 to 35132 KiB.
Generated output is byte-identical (SHA-256 recorded in
[intrinsics-compiler.json](intrinsics-compiler.json)). Small samples and
concurrent activity limit conclusions about compiler overhead.

## Validation and scope

All 96 regression scripts passed across the complete inventory, including
independent self-hosting fixed point, compiler-process ARC reconciliation,
loan/slot checks and unchanged parser/semantic allocation budgets. FMA
and reuse also passed under Clang and GCC with ASan/UBSan. New tests cover
invalid intrinsic kinds, arities and operand slots, helper deduplication,
scalar-only output and argument evaluation order. No new intrinsic, public
library syntax, dynamic callback dispatch, interpreter implementation or
heterogeneous operand typing is introduced. Windows and independent GCC
bootstrap were not tested. Previously emitted C referencing the removed
runtime helper requires regeneration against the new runtime.
