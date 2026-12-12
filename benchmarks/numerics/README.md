# Numerical benchmarks

See the [implemented subset](../../docs/LANGUAGE_SUBSET.md) for numerical semantics and [runtime](../../runtime/README.md) for storage contracts. Explicit `SoA[T]` uses ordinary array columns; `Array[T]` retains row storage.

Run from the root (all runners support `--help`):

```sh
python tools/benchmark_array_arithmetic.py --cc clang --json .build/arithmetic.json
python tools/benchmark_array_fusion.py --cc clang --compare-reuse --json .build/fusion.json
python tools/benchmark_array_fusion.py --cc clang --region record --compare-reuse --json .build/record-fusion.json
python tools/benchmark_array_fusion.py --cc clang --cell f64 --fma --native --compare-reuse --json .build/fma.json
python tools/benchmark_explicit_soa.py --cc clang --include-optional --json .build/explicit-soa.json
python tools/benchmark_explicit_soa.py --cc clang --optional-only --reference /path/to/previous/compiler --json .build/optional-gather.json
python tools/benchmark_array_cells.py --cc clang --baseline-compiler /path/to/previous/compiler --cases guarded-managed --json .build/guarded-managed.json
python tools/benchmark_soa_kernels.py --cc clang --native --json .build/soa-kernels.json
python tools/benchmark_soa_column_writes.py --cc clang --include-scatter --json .build/soa-writes.json
python tools/benchmark_soa_append.py --cc clang --reference /path/to/previous/compiler --json .build/soa-append.json
python tools/benchmark_function_values.py --cc clang --json .build/function-values.json
python tools/benchmark_array_ranges.py --cc clang --json .build/array-ranges.json
```

| Runner (in `tools/`) | Comparison |
| --- | --- |
| `benchmark_array_arithmetic.py` | Rank-one arithmetic vs ordinary loop and scalar C |
| `benchmark_array_fusion.py` | Fused/unfused, scalar/vectorized, guarded reuse, array, record-field or SoA regions |
| `benchmark_array_cells.py` | Checked cell access against a prior compiler; guarded managed-record reads with `--cases guarded-managed` |
| `benchmark_array_ranges.py` | Checked, proven bounds and guarded uniqueness, identical generated C |
| `benchmark_array_capacity.py` | Reserved/unreserved ordinary map result |
| `benchmark_scalar_map.py` | Named scalar intrinsic map |
| `benchmark_function_values.py` | Intrinsic vs ordinary generic library loop |
| `benchmark_explicit_soa.py` | Explicit SoA row and column operations vs Array; optional mixed-index row scan with `--include-optional` |
| `benchmark_soa_column_writes.py` | Direct column writes vs row writeback; full row replacement without gathering with `--include-scatter` |
| `benchmark_soa_append.py` | Ordinary column construction and row growth vs previous compiler, numeric and managed rows with unique/shared buffers |
| `benchmark_soa_kernels.py` | Isolated scalar/auto-vectorized C kernels over ordinary arrays and typed columns |

The optional explicit-SoA scan visits all rows twice (negative and nonnegative indices), then an equally long missing-index interval; the fallback row is zero and the checksum is twice the checked row-scan checksum. Use `--optional-only --reference PATH` for an interleaved previous/current comparison, or omit `--reference` for the checked fallback. The mixed-index `guarded-managed` cell case exercises the same signed proof on ordinary arrays of managed records and checks ownership/memory counters. The grouped optional-row check remains enabled because removing it regressed measured numeric throughput.

The append benchmark alternates two native executables per workload built using identical source, runtime and C flags. It checks row counts, values and snapshot independence, records timing samples and separately profiles ownership and memory. Compare unique growth with a retained midway snapshot, for both numeric and managed rows. Add `--nested` to append through two inline enclosing records with managed and scalar siblings, retaining a whole-record snapshot in the shared variant. In particular, distinguish payload clones/copies from transient column retain/release pairs. For differential correctness and exact ownership counters on identical generated C, `SIRIUS_FIELD_RETAIN_REFERENCE` restores the retain-based multi-field projection path. Compare the optimized compiler with both the retain-based lowering and the earlier specialized append implementation.

Keep numerical checksums, shape/trap behavior, snapshot and ARC checks. For floating point use strict FP settings and compare explicit FMA separately; never enable fast-math to obtain a speedup. Isolated kernel timings exclude setup and are not whole-program timings. Compare scalar and auto-vectorized paths on the same inputs, including tails and odd lengths; a vectorized loop is not necessarily faster. Record baseline ISA versus `--native` separately. Prefer portable C11 first, evaluating SIMDe only where evidence justifies it.

For fusion, reuse and audit commands see [tooling](../../docs/TOOLING.md#array-fusion-and-reuse). For ordinary mapping, retain the intrinsic reference until general array/loop optimizations are competitive.

The range benchmark (`benchmark_array_ranges.py --cell i64` or `--cell f64`) alternates warm native executables built from one emitted C file: `SIRIUS_ARRAY_RANGE_CHECKED` restores original cell checks, `SIRIUS_ARRAY_LOOP_UNGUARDED` keeps only range proofs, and the default also enables proven loop-wide uniqueness. It checks the checksum, preserved shared snapshots and exact equality of memory/ownership counters across all variants. The uniquely owned case isolates reduced cell-check overhead; the deliberately shared case measures the same traversal under repeated CoW. A false i64 guard refreshes only after the first actual successful write through the ordinary CoW path; a fixed f64 guard retains per-write checks on the shared path. Neither eagerly detaches. Compare both cases; an improvement on unique storage need not improve shared-buffer execution. The floating fixture uses exactly representable integer-valued binary64 data and rejects dimensions whose checksum exceeds the exact integer range. The shared MIR proof reduces checked-cell overhead for both layouts; uniqueness guard benefits can be smaller when the receiver is shared. Add `--branched` to benchmark parity-dependent reads and indexed updates in forward-branch bodies with a common latch. Both branches use different arithmetic, and the runner checks the corresponding weighted checksum and shared snapshots. A conservative proof forgets temporary index aliases at block boundaries; it does not claim general cross-block range propagation. Add `--soa` for two independently owned columns: one is updated and the other provides the increment. Both proven and unproven explicit column operations use ordinary array cell helpers. Add `--multi-column` together with `--soa` to update both columns, check their current/saved values and require two clones per shared pass. Independent integer guards and post-write refresh are enabled; multi-column floating writes remain bounds-only because the guard experiment did not establish a net benefit. Add `--record-path` for an ordinary nested record containing a numeric array, using its own field length and explicit RHS field read. This exercises the same range and guard proof without any SoA invariant. Add `--explicit-bound` to replace the captured length with a separate function parameter: this deliberately prevents range and uniqueness proofs, measuring the checked access paths directly against a reference compiler. Use `--reference PATH` for a matched previous-compiler baseline on the same source, runtime and native build flags. All compared variants must preserve checksums, snapshots and ownership/memory counters.
