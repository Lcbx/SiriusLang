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

## Compiler loan-region scaling

```sh
python tools/benchmark_rewrite_compiler.py --loan-regions 160 --reference old-compiler --compiler new-compiler
```

This stresses compiler work for field loans that span long branches. Compare generated C and measure an unchanged self-compilation graph separately. Time serial runs with other tests idle.
