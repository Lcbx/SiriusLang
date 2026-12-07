# Named scalar map: correctness baseline

The first named scalar `map` implementation shares the N-ary traversal generator
with numerical intrinsics. The compiler resolves a concrete scalar signature,
checks cell types and purity, and emits direct calls inside a fresh-result loop.
All shape checks precede callback execution. Arbitrary callbacks may trap or
diverge, so map fusion and buffer reuse remain deferred.

## Validation

`tests/test_rewrite_map.py` covers mixed cell types, scalar and singleton
broadcasting, empty arrays, imported and recursive functions, nested maps,
helper deduplication, retained snapshots, invalid signatures and transitive I/O
rejection. It also checks shape failure precedence, MIR verification and exact
ARC root reconciliation during callback execution. All six ownership policies,
Clang ASan/UBSan, independent slot and loan checks and the original parser-state
and semantic-arena allocation budgets passed. The compiler reached a generation-2
bootstrap fixed point.

GCC ASan/UBSan also passed. The full 98-script regression inventory passed,
including independent bootstrap and compiler-process ARC auditing.

## Matched standalone FMA comparison

Run `python tools/benchmark_scalar_map.py --native --json benchmarks/numerics/map-clang17-native.json`.
The two variants perform one explicit fused multiply-add per cell, either
through the existing intrinsic or through `map` over a scalar C external.
Both retain a snapshot and perform 32 passes over 262,147 elements. Clang 17
uses `-O2 -march=native -ffp-contract=off`; nine repetitions alternate variants.
The exact-rational reference rounds once per cell and checks the first and
last results and the retained snapshot.

| Workload | Intrinsic median | Foreign map median | Peak requested bytes (both) | Array allocations (both) |
| --- | ---: | ---: | ---: | ---: |
| Equal length | 21.32 ms | 21.22 ms | 12,583,184 | 34 |
| Singleton | 15.05 ms | 15.15 ms | 8,388,888 | 34 |

No numerical difference, allocation difference or material timing difference
was observed. This is a standalone fresh-result comparison, not a comparison
against fused multi-operation kernels. It does not establish that arbitrary
callbacks can be fused or that all C compilers inline equivalent wrappers.

## Compiler overhead on a graph without map

The preceding C-interop compiler and the new compiler (Clang 17, default
unoptimized compiler build) each compiled the exact preceding source graph
with `--compile-modules <preceding-source-root> main <output.c>`. After one
warm-up each, five alternating measurements used `/usr/bin/time -f "%e %M"`.
The output C was byte-identical across both compilers and all repetitions.
Median compilation time was 3.14 s before and 3.26 s after (+3.8%); median
peak RSS was 34,688 and 34,792 KiB respectively (+0.3%). The extra MIR
purity/emit scans are a potential cost; this small experiment does not
establish statistical significance or isolate the cost of each pass.
Raw measurements are in `map-compiler.json`.
