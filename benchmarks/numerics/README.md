# Numerical benchmarks

See the [implemented subset](../../docs/LANGUAGE_SUBSET.md) for numerical semantics and [runtime](../../runtime/README.md) for storage contracts. The historical automatic-layout SoA prototype is a differential reference, not the current explicit `SoA[T]` representation.

Run from the root (all runners support `--help`):

```sh
python tools/benchmark_array_arithmetic.py --cc clang --json .build/arithmetic.json
python tools/benchmark_array_fusion.py --cc clang --compare-reuse --json .build/fusion.json
python tools/benchmark_array_fusion.py --cc clang --cell f64 --fma --native --compare-reuse --json .build/fma.json
python tools/benchmark_explicit_soa.py --cc clang --json .build/explicit-soa.json
python tools/benchmark_soa_kernels.py --cc clang --native --json .build/soa-kernels.json
python tools/benchmark_function_values.py --cc clang --json .build/function-values.json
```

| Runner (in `tools/`) | Comparison |
| --- | --- |
| `benchmark_array_arithmetic.py` | Rank-one arithmetic vs ordinary loop and scalar C |
| `benchmark_array_fusion.py` | Fused/unfused, scalar/vectorized, guarded reuse, array or SoA regions |
| `benchmark_array_cells.py` | Checked cell access against a prior compiler |
| `benchmark_array_capacity.py` | Reserved/unreserved ordinary map result |
| `benchmark_scalar_map.py` | Named scalar intrinsic map |
| `benchmark_function_values.py` | Intrinsic vs ordinary generic library loop |
| `benchmark_explicit_soa.py` | Explicit SoA row and column operations vs Array |
| `benchmark_soa_column_writes.py` | Direct column writes vs row replacement |
| `benchmark_soa_reduction.py` | Emitted reduction vs ordinary loop |
| `benchmark_soa_kernels.py` | Isolated scalar/auto-vectorized AoS/SoA C kernels |
| `benchmark_rewrite_soa.py` | Historical automatic layout comparison |

Keep numerical checksums, shape/trap behavior, snapshot and ARC checks. For floating point use strict FP settings and compare explicit FMA separately; never enable fast-math to obtain a speedup. Isolated kernel timings exclude setup and are not whole-program timings. Compare scalar and auto-vectorized paths on the same inputs, including tails and odd lengths; a vectorized loop is not necessarily faster. Record baseline ISA versus `--native` separately. Prefer portable C11 first, evaluating SIMDe only where evidence justifies it.

For fusion, reuse and audit commands see [tooling](../../docs/TOOLING.md#array-fusion-and-reuse). For ordinary mapping, retain the intrinsic reference until general array/loop optimizations are competitive.
