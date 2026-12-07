# Noncapturing function values and ordinary generic map

The scalar `Fn` implementation uses structural signature IDs and bounded
callback identity specialization, preserving runtime-selected callbacks.
`Std.FunctionalCore` is deliberately a small ordinary generic reference,
not a replacement for the named broadcasting intrinsic.

Reproduce: `python tools/benchmark_function_values.py --json benchmarks/numerics/function-values.json`.

Clang 17, `-O2 -march=native -ffp-contract=off`, 262147 f64 cells,
32 applications of `x + 2.0`, one retained initial snapshot, nine alternating
runs (whole executable including input construction). Both variants verify
first and last output cells and the saved last cell. The benchmark uses
ordinary module compilation in both cases. See [raw data](function-values.json).

| Metric | Named intrinsic | Ordinary specialized library loop |
| --- | ---: | ---: |
| Median | 29.53 ms | 141.09 ms |
| Generic arrays allocated | 33 | 2 |
| CoW clones | 0 | 1 |
| Elements copied by CoW | 0 | 262147 |
| Peak requested heap | 8388824 B | 6291592 B |

The ordinary loop retains the input snapshot correctly, detaches once and
then modifies the unique buffer. It is nevertheless 4.78 times slower in
this workload. Per-cell runtime array operations remain in the emitted loop;
callback specialization is not sufficient to make it equivalent to the
intrinsic's typed traversal. The benchmark does not isolate the cost of each
remaining operation. Keep the intrinsic while investigating reusable bounds,
uniqueness, and typed construction mechanisms. No fusion or SIMD claim is
made for the ordinary loop.
