# Inline trivial-cell append

The compiler uses checked C11 inline append for independent trivial cells when
an owned buffer is unique and has spare capacity. The original runtime handles
shared buffers, growth, managed elements and historical automatic SoA scatter.
No MIR change or new language primitive is required. Memory and array-site
profiling deliberately use the accounting-aware original path; ownership-only
profiling may use the fast path (no ownership event occurs on a unique append).
The emitter and runtime must be built with matching instrumentation flags.

## Matched comparison

Build the preceding `with_capacity` compiler and the current compiler with
`tools/build_compiler.py`. Then run:

```sh
python tools/benchmark_array_capacity.py --baseline-compiler /path/to/preceding/compiler \
  --compiler /path/to/current/compiler --repeats 11 \
  --json benchmarks/numerics/array-append-clang17-native.json
```

Both emitters use the same current runtime. The slow variant uses the current
emitter's identical generated C with `SIRIUS_ARRAY_APPEND_SLOW`. Clang 17
`-O2 -march=native -ffp-contract=off`, 262,147 input integers, 32 mixed-type
map invocations, 11 alternating runs. All output and input cells are checked;
times include construction, checks, startup and teardown.

| Workload | Previous ms | Inline ms | Slow reference ms | Growth calls | Peak requested bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary append | 214.212 | 150.433 | 219.860 | 576 | 8,388,688 |
| Reserved append | 216.171 | 145.988 | 215.002 | 0 | 6,291,560 |
| Existing intrinsic | — | 151.388 | — | 0 | 6,291,560 |

Both ordinary paths have identical ownership counters, peak live-buffer counts,
and memory ledgers across the baseline, inline, and forced-slow variants (the
profiled executable takes the original append path). No CoW clones occur and
all variants allocate 32 generic result arrays. Reserving capacity remains
useful for memory, independently of inline append. In this workload the
reserved ordinary library loop now approaches the intrinsic's throughput; the
small timing advantage over the intrinsic is not a general performance claim.
The benchmark does not establish fusion or N-ary broadcasting parity.

## Compiler-source compilation check

Five measured alternating runs after warmup, with the preceding compiler's
source graph as identical input and the standard `build_compiler.py` (`-O0`)
compiler executables. Each emitter's generated C is stable across its runs;
the old and new emitter outputs differ as expected. Median time was 3.269 s
before and 3.315 s after (+1.4%); median peak RSS was 36,840 and 36,908 KiB
respectively. This small sample does not establish a compiler speedup.
Reproduce with the existing graph benchmark (the tiny integer case is only a
control, not a throughput measurement):

```sh
python tools/benchmark_array_cells.py --baseline-compiler /path/to/preceding/compiler \
  --compiler /path/to/current/compiler --cases i64-loop --size 17 --passes 1 \
  --repeats 1 --compiler-graph /path/to/preceding/src --compiler-repeats 5 \
  --json benchmarks/numerics/array-append-compiler.json
```
