# Benchmarks

Run from the root and save local reports in `.build/`. Match the source graph, runtime, native flags, toolchain and machine. Check output and generated C where appropriate. Report sample spread and regressions. Keep instrumented counters, requested heap, process RSS and stack measures distinct. Historical reports are in Git (for example `3171a706dea1a082ca6ce1d9094fca95588e2890`).

| Measure | Protocol |
| --- | --- |
| CoW and ownership | [Ownership](ownership/README.md) |
| Physical slots and stack | [Frames](frames/README.md) |
| Requested heap and compiler lifetimes | [Memory](memory/README.md) |
| Arithmetic, callbacks and SoA | [Numerics](numerics/README.md) |
| Allocation exposure | [Escape](escape/README.md) |
| String construction | [Static literals](static_literals/README.md), [computed strings](computed_strings/README.md) |

## Repository placement

| Content | Home |
| --- | --- |
| Reusable benchmark and profiling runners | `benchmarks/benchmark_<topic>.py` and `benchmarks/profile_<topic>.py` |
| Measurement protocols, source workloads and native probes | Topic directories under `benchmarks/` |
| Build, bootstrap, test orchestration, correctness audits and shared infrastructure | `tools/` |
| Correctness regressions and their fixtures | `tests/` |
| Measurement reports, generated benchmark C/binaries, instrumented copies and one-off experiments | Ignored `.build/<topic>/`, or an automatically cleaned temporary directory |

Use descriptive lowercase names with underscores. Omit historical compiler-generation
prefixes such as `rewrite` from new measurement runners. Keep runnable Python entry
points directly in `benchmarks/`; reusable measurement-only helpers use
`support_<topic>.py` there. General build/audit helpers belong in `tools/`.
Resolve repository inputs relative to the script, and import shared build helpers
from `tools/` as the existing runners do. No installed package or `PYTHONPATH` is
required. All runners must provide `--help` without building a compiler, even when
the actual measurement requires another platform.

Extend an existing runner when it can answer the same measurement question. Before
retaining a new runner, give it a reproducible purpose, add it to the inventory below
and document its inputs, comparison, validation, flags and platform constraints in
a linked protocol. Keep output checks and separate instrumented diagnostics from
ordinary timings. Add focused regression coverage for reusable measurement logic.

Start exploratory scripts in `.build/<topic>/`, including Python probes. Do not
add Python scripts to the repository root, leave scratch scripts in `tools/`, keep forwarding wrappers
at old runner paths, or commit result dumps, backup sources or failed experiment
copies. Use Git history for old measurements and pre-removal source. Retain
correctness contracts and reasons for rejected approaches in the canonical docs.

When moving or renaming a runner, update imports, subprocess calls, documentation
and this inventory together. `python tests/test_rewrite_layout.py` checks runner
placement, naming, inventory, documented paths and every runner's `--help` from an
unrelated working directory. It also runs in `python tools/test_all.py`.

## Runner inventory

Each listed runner supports `--help` for options. The inventory includes
diagnostic profilers as well as timing benchmarks; each row links its protocol.

| Runner | Measure and protocol |
| --- | --- |
| [benchmark_array_arithmetic.py](benchmark_array_arithmetic.py) | [Array arithmetic versus ordinary loops and scalar C](numerics/README.md) |
| [benchmark_array_capacity.py](benchmark_array_capacity.py) | [Reserved and unreserved map results](numerics/README.md) |
| [benchmark_array_cells.py](benchmark_array_cells.py) | [Checked cell access and guarded managed reads](numerics/README.md) |
| [benchmark_array_fusion.py](benchmark_array_fusion.py) | [Fusion, vectorization and guarded reuse](numerics/README.md) |
| [benchmark_array_ranges.py](benchmark_array_ranges.py) | [Bounds proofs and guarded uniqueness](numerics/README.md) |
| [benchmark_array_sites.py](benchmark_array_sites.py) | [Payload growth attributed to allocation lineages](memory/README.md) |
| [benchmark_compiler.py](benchmark_compiler.py) | [Compilation scaling and long-lived field loans](#compiler-loan-region-scaling) |
| [benchmark_computed_strings.py](benchmark_computed_strings.py) | [String construction across matched compiler sources](computed_strings/README.md) |
| [benchmark_dynamic_fold.py](benchmark_dynamic_fold.py) | [Dynamic callback ownership and fold accumulation](ownership/README.md) |
| [benchmark_empty_arrays.py](benchmark_empty_arrays.py) | [Lazy generic payload and i64 sentinel allocation](memory/README.md) |
| [benchmark_escape.py](benchmark_escape.py) | [Explicit allocation-site executions](escape/README.md) |
| [benchmark_explicit_soa.py](benchmark_explicit_soa.py) | [Array and SoA row/column operations](numerics/README.md) |
| [benchmark_flow_capacity.py](benchmark_flow_capacity.py) | [Historical Flow construction; explicit function/slot coordinates required](memory/README.md) |
| [benchmark_frames.py](benchmark_frames.py) | [Frame initialization and return cleanup](frames/README.md) |
| [benchmark_function_values.py](benchmark_function_values.py) | [Intrinsic and generic library callbacks](numerics/README.md) |
| [benchmark_indexed_field_updates.py](benchmark_indexed_field_updates.py) | [Indexed field updates and retained snapshots](ownership/README.md) |
| [benchmark_integer_format.py](benchmark_integer_format.py) | [Integer formatting against a matched runtime](computed_strings/README.md) |
| [benchmark_lexer.py](benchmark_lexer.py) | [Native lexer throughput](#lexer-throughput) |
| [benchmark_memory.py](benchmark_memory.py) | [Requested backing bytes and compiler lifetimes](memory/README.md) |
| [benchmark_mir_lifetimes.py](benchmark_mir_lifetimes.py) | [Matched host lifetime policies](memory/README.md) |
| [benchmark_ownership.py](benchmark_ownership.py) | [CoW accumulation, timings and ownership counters](ownership/README.md) |
| [benchmark_prepared_declarations.py](benchmark_prepared_declarations.py) | [Specialization and result-inference scaling](memory/README.md) |
| [benchmark_scalar_map.py](benchmark_scalar_map.py) | [Named scalar intrinsic maps](numerics/README.md) |
| [benchmark_slot_analysis.py](benchmark_slot_analysis.py) | [Slot analysis over one unchanged source graph](frames/README.md) |
| [benchmark_slot_promotion.py](benchmark_slot_promotion.py) | [Dense/reused host performance and constrained stacks](frames/README.md) |
| [benchmark_soa_append.py](benchmark_soa_append.py) | [Column construction and row growth](numerics/README.md) |
| [benchmark_soa_column_writes.py](benchmark_soa_column_writes.py) | [Direct columns and row writeback](numerics/README.md) |
| [benchmark_soa_kernels.py](benchmark_soa_kernels.py) | [Isolated scalar and vectorized native kernels](numerics/README.md) |
| [benchmark_stack.py](benchmark_stack.py) | [Native stack writes; Linux x86-64/aarch64 only](frames/README.md) |
| [benchmark_static_literals.py](benchmark_static_literals.py) | [Ordinary and pooled string ABIs](static_literals/README.md) |
| [profile_clone_sites.py](profile_clone_sites.py) | [Clone traffic by generated C site](memory/README.md) |
| [profile_emission.py](profile_emission.py) | [Emitter lifetime and allocation attribution](memory/README.md) |
| [profile_heap_peak.py](profile_heap_peak.py) | [Requested heap peak attribution](memory/README.md) |
| [profile_result_retries.py](profile_result_retries.py) | [Result-inference prefix replay and prepasses](memory/README.md) |

## Compiler loan-region scaling

```sh
python benchmarks/benchmark_compiler.py --loan-regions 160 --reference old-compiler --compiler new-compiler
```

This stresses compiler work for field loans that span long branches. Compare generated C and measure an unchanged self-compilation graph separately. Time serial runs with other tests idle.

## Lexer throughput

```sh
python benchmarks/benchmark_lexer.py --cc gcc
```

This compiles `lexer_bench.sirius`, checks repeatable output and reports the median
of five measured runs after one warm-up, separately for compiler source and a
generated numeric fixture. Match source and toolchain revisions. This isolates
lexing and does not establish an end-to-end compiler speedup.
