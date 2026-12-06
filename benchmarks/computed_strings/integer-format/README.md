# Direct decimal integer formatting

The preceding [control-flow fragment experiment](../label-assembly/README.md)
found 206,946 integer-format site executions on its dense compiler workload.
`s_string_from_i64` used libc `snprintf` before copying the result into a
managed string. The candidate writes decimal digits backwards in a 20-byte
stack buffer, takes the magnitude using unsigned subtraction (including
`INT64_MIN`), and calls the same `s_string_from_bytes` constructor. No change
to the ABI, heap allocation size, string semantics or ARC contract is needed.

## Reproduction

Use the runtime from the preceding source archive (label assembly, `bc4b8d3`)
with the **current** compiler graph and runtime headers. For example:

```sh
mkdir -p .build
git show bc4b8d3:runtime/sirius_rewrite_runtime.c > .build/baseline-runtime.c
python tools/benchmark_rewrite_integer_format.py --baseline-runtime .build/baseline-runtime.c --cc clang --repeats 7 --json .build/formatter-compiler.json
python tools/benchmark_rewrite_integer_format.py --baseline-runtime .build/baseline-runtime.c --cc clang --repeats 7 --micro-only --json .build/formatter-micro.json
python tests/test_rewrite_integer_format.py
```

Run the timing commands separately, without competing builds or regression
tests. Repeat with `--cc gcc`. The full-compiler runner compiles the ordinary
bootstrap and separately emitted pooled compiler with strict C11 and `-O2`.
Within each ABI both runtimes link the exact same compiler object, without LTO.
Both request identical ordinary dense and reused output. Every output digest
must match its reference; the dense reference must match the committed C.
Separate profiled runs compare all ownership counters and peak live buffer
counts exactly. Timing binaries omit profiling and ARC instrumentation; output
verification is outside the timed interval. The microbenchmark times two million
real string constructions and releases per invocation, checking the result
checksum each time. It covers small nonnegative integers (cycling through
0–65,535) and deterministic wide signed values. These are synthetic inputs,
not a measured distribution of compiler formatting operands.

The native regression compares 120,185 values with libc `snprintf`, including
signed extrema, all decimal width boundaries, small integers and 100,000
pseudorandom values. It checks the byte length, NUL terminator, exact contents,
initial credit, and one allocation/free per conversion, with both ABIs and
with/without exact ARC reconciliation. The reference does not use the new
formatter or the compiler's constant folding.

## Results

Linux x86-64, Clang 17 and GCC 14.2, `-O2`, seven serial repetitions per
configuration, alternating order. Raw compiler reports:
[Clang](linux-clang17-O2.json), [GCC](linux-gcc14-O2.json).

| Compiler host / output | Clang before (ms) | Clang after (ms) | GCC before (ms) | GCC after (ms) |
| --- | ---: | ---: | ---: | ---: |
| Heap / dense | 449.8 | 440.1 | 521.9 | 510.9 |
| Heap / reuse | 498.6 | 499.7 | 556.1 | 570.9 |
| Pooled / dense | 417.4 | 419.8 | 470.0 | 471.1 |
| Pooled / reuse | 477.7 | 463.2 | 529.0 | 513.7 |

All 112 timed translations match their references. The profiled translations
also match, and all runtime ownership counters and peak live buffer counts
are identical across variants and toolchains:

| Compiler host / output | Allocator calls | Peak live buffers |
| --- | ---: | ---: |
| Heap / dense | 4,597,400 | 38,552 |
| Heap / reuse | 4,518,264 | 38,843 |
| Pooled / dense | 2,047,920 | 36,917 |
| Pooled / reuse | 2,044,766 | 37,732 |

The full-compiler timings are mixed (2.1–2.2% improvement in heap/dense,
2.9–3.0% in pooled/reuse, up to 2.7% regression in other cases). Small
differences are not statistically established. The optimized compiler binary
shrinks by 40–48 bytes; heap byte high water and RSS were not measured.

Direct microbenchmark reports: [Clang](micro-clang-O2.json),
[GCC](micro-gcc-O2.json). Two million conversions per invocation:

| ABI / input | Clang before (ms) | Clang after (ms) | GCC before (ms) | GCC after (ms) |
| --- | ---: | ---: | ---: | ---: |
| Heap / small | 80.6 | 32.9 | 80.3 | 35.8 |
| Heap / wide | 128.9 | 78.8 | 136.0 | 79.5 |
| Pooled / small | 83.0 | 31.6 | 85.0 | 36.0 |
| Pooled / wide | 133.5 | 80.7 | 136.6 | 79.5 |

All 112 timed microbenchmark invocations match the reference checksum for
their workload. The direct operation is 55.5–61.9% cheaper for small integers
and 38.9–41.8% cheaper for wide integers, including allocation and release.
Retain the focused implementation on this evidence, without claiming a
universal compiler speedup. It avoids libc formatting overhead without
adding a table, cache or change to allocation/ownership semantics.

## Validation

The new native regression passes in both ABIs, ordinary and exact ARC, under
Clang and GCC (eight configurations, 961,480 comparisons total). Separate
Clang AddressSanitizer/UndefinedBehaviorSanitizer probes pass for both ABIs.
The ordinary compiler reaches generation 2 and matches the unchanged
committed bootstrap. No compiler source changed; regeneration is unnecessary.
Native Windows execution and the optional MemorySanitizer suite remain untested.
Five focused Clang regression scripts passed (`compiler_audit`, `integer_format`,
`static_literals`, `string_concat_fusion`, `string_emission`), including full
compiler-process ARC reconciliation at sampled checkpoints. The complete
regression suite was not rerun.
