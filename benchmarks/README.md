# Benchmarks

This directory contains workload sources and reproduction instructions, not a database of historical results. Measurements are specific to a compiler revision, runtime, toolchain, machine and workload. Generate fresh reports under `.build/` (ignored by Git). Historical reports and experimental patches are available in the repository revision before this cleanup (`3171a706dea1a082ca6ce1d9094fca95588e2890`) or the corresponding project archive.

| Area | Protocol |
| --- | --- |
| Ownership and CoW | [ownership](ownership/README.md) |
| Physical frames, slot reuse and stack | [frames](frames/README.md) |
| Backing memory and semantic/MIR lifetimes | [memory](memory/README.md) |
| Arithmetic, fusion, callbacks and SoA | [numerics](numerics/README.md) |
| Allocation exposure | [escape](escape/README.md) |
| Static strings | [static literals](static_literals/README.md) |
| Computed strings and formatting | [computed strings](computed_strings/README.md) |

See [tooling](../docs/TOOLING.md#benchmarks) for common commands. Match compiler flags, runtime, input and host; validate results and generated C where appropriate. Separate instrumented counts from native timings, peak requested heap from RSS, and stack writes from frame sizes. Report sample spread and regressions, not only favorable medians. Preserve raw reports with the specific experiment when needed; do not treat them as current defaults or portable performance guarantees.

## Compiler loan-region scaling

`tools/benchmark_rewrite_compiler.py --loan-regions 160` generates a function
whose field loans remain live across long branch bodies. This measures
compiler execution, not execution of emitted C. To compare two already built
compilers with the same runtime and native optimization flags:

```sh
python tools/benchmark_rewrite_compiler.py --loan-regions 160 \
    --reference /path/to/old-compiler --compiler /path/to/new-compiler
```

Compare generated C as well as timings; the stress fixture is not a general
application speed estimate. Also compare fixed-input self-compilation using
an unchanged source graph, and avoid concurrent test runs during timing.
