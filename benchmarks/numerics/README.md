# Numerical benchmarks

Run from the root. All runners support `--help`. [Numerical semantics](../../docs/LANGUAGE_SUBSET.md) · [Storage contracts](../../runtime/README.md)

```sh
python benchmarks/benchmark_array_arithmetic.py --cc clang --json .build/arithmetic.json
python benchmarks/benchmark_array_fusion.py --cc clang --compare-reuse --json .build/fusion.json
python benchmarks/benchmark_array_fusion.py --cc clang --cell f64 --fma --native --compare-reuse --json .build/fma.json
python benchmarks/benchmark_explicit_soa.py --cc clang --include-optional --json .build/explicit-soa.json
```

| Runner (in `benchmarks/`) | Comparison |
| --- | --- |
| `benchmark_array_arithmetic.py` | Rank-one arithmetic vs ordinary loop and scalar C |
| `benchmark_array_fusion.py` | Fused/unfused, scalar/vectorized, guarded reuse, array, record-field (`--region record`) or SoA regions |
| `benchmark_array_cells.py` | Checked cell access against a prior compiler; guarded managed-record reads with `--cases guarded-managed` |
| `benchmark_array_ranges.py` | Checked, proven bounds and guarded uniqueness, identical generated C |
| `benchmark_array_capacity.py` | Reserved/unreserved ordinary map result |
| `benchmark_scalar_map.py` | Named scalar intrinsic map |
| `benchmark_function_values.py` | Intrinsic vs ordinary generic library loop |
| `benchmark_explicit_soa.py` | Explicit SoA row and column operations vs Array; optional mixed-index row scan with `--include-optional` |
| `benchmark_soa_column_writes.py` | Direct column writes vs row writeback; full row replacement without gathering with `--include-scatter` |
| `benchmark_soa_append.py` | Ordinary column construction and row growth vs previous compiler, numeric and managed rows with unique/shared buffers |
| `benchmark_soa_kernels.py` | Isolated scalar/auto-vectorized C kernels over ordinary arrays and typed columns |

The optional SoA scan tests negative/positive indices and misses. A zero fallback makes its checksum twice the checked row-scan checksum. `--optional-only --reference PATH` compares compiler revisions. The guarded-managed array-cell case uses the same signed proof with managed records and checks ownership counters. Grouped optional-row checks remain enabled after their removal regressed numeric throughput.

The append runner alternates matched native executables and checks values and saved snapshots. Compare numeric and managed rows with unique storage or a retained midway snapshot. Add `--nested` for updates under two inline records. `SIRIUS_FIELD_RETAIN_REFERENCE` restores retain-based field projection for ownership comparison.

Keep strict FP settings and measure explicit FMA separately. Record the baseline ISA and optional `--native` settings. Isolated kernel runs exclude setup and allocation. Keep native correctness checks for output, traps and snapshots. [Fusion controls](../../docs/TOOLING.md#array-fusion-and-reuse)

## Range and uniqueness checks

`benchmark_array_ranges.py --cell i64` (or `f64`) builds variants from identical C: `SIRIUS_ARRAY_RANGE_CHECKED` restores cell checks, `SIRIUS_ARRAY_LOOP_UNGUARDED` keeps bounds proofs, and default also guards uniqueness. Compare unique and shared snapshots. A false i64 guard refreshes after the first actual successful write, while shared f64 retains per-write checks. No eager detach is allowed.

Use `--branched` for branch-dependent paths and a common latch, `--soa` for column paths and `--multi-column` with SoA to require two clones per shared pass. Independent i64 guards are enabled, while multi-column f64 guards did not justify promotion. `--record-path` uses an ordinary nested record. `--explicit-bound` defeats the proof deliberately for checked-only comparisons. `--reference PATH` adds a matched previous compiler. The runner checks identical checksums, preserved snapshots and matching memory/ownership counters.
