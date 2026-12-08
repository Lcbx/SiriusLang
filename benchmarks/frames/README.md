# Native compiler frames

This measures frame zero initialization and return cleanup in the compiler's
C backend, not allocation counts or record reference counts.
Records, unions and optionals are inline; cleanup recursively visits their
managed children. The benchmark itself does not change compiler or runtime policy.

From the repository root:

```sh
python tools/benchmark_rewrite_frames.py --json .build/frames-current.json
# Reuse C emitted by the current compiler for src/main.sirius:
python tools/benchmark_rewrite_frames.py --generated /path/to/compiler.c --json .build/frames-current.json
python tests/test_rewrite_frames.py
```

The runner builds the compiler with the committed seed if necessary, emits the full
compiler graph, then builds two native compilers with strict Clang/GCC C11
flags (default `-O0`). It runs three uninstrumented full-graph translations
and one instrumented translation, requiring byte-identical output to the
input compiler C in all runs. Build time is excluded. Use `--repeats`,
`--sample-every`, `--optimization` and `--timeout` to adjust the workload.
The schema-2 report contains emitted-C, expected-output and runtime hashes,
toolchain, per-function storage groups, static cell counts for each return
site, call counts, dynamic cleanup visits and raw timing totals.

The profiler instruments a temporary C copy, checking the dense slot declarations,
result transfers/resets and cleanup block at each return. It accepts both complete
and selective cleanup ranges, including nonzero starts and single-cell releases;
it rejects out-of-range or overlapping ranges, mismatched helpers and unknown
return formats. This is a layout check, not an ownership proof. Each function
entry and return is counted exactly, and each executed return adds its own
static cleanup-cell count. Entry visits remain `calls × zero_cells`. Scalar
slots are excluded; a large inline aggregate counts as one cell, not one byte
or one reference credit. These are source-level visits, not hardware store or
release counts. The report now counts explicit non-owning `borrowed_cells`
separately. They are defined by the verified MIR before use, not zeroed or
released, and are excluded from entry/return visits. Experimental physical
slot reuse preserves this distinction. Only owning groups with an explicit
entry initializer contribute zeroing visits; uninitialized owning groups
remain included in physical layout counts and return-cleanup bounds.

The separate profile samples the first invocation and every 256th thereafter
per function (configurable). C11 `timespec_get` measures entry declarations,
return cleanup blocks and a nearby empty clock interval. Entry parameter
retains and result transfer are excluded. Raw samples include measurement
overhead, compiler scheduling and recursive managed-child releases; an
empty interval is only a clock-floor reference. Reversed clock samples are
counted and discarded. Sampling can be biased by recurring control paths;
rare functions have few samples. Do not equate weighted estimates with a
measured speedup or subtract them from whole-process time as guaranteed
savings. The uninstrumented translation timings are the comparison baseline.


## Slot reuse promotion assessment

```sh
python tools/build_compiler.py --output .build/promotion-compiler
python tools/benchmark_rewrite_slot_promotion.py --compiler .build/promotion-compiler --cc clang --cc gcc --repeats 3 --json .build/promotion.json
```

Linux stack-write measurements support reuse, but dense remains default pending native Windows validation with verified PE stack reservations. Stack-write extent is not frame size or process RSS. Keep combined lexical cleanup separate. See [tooling](../../docs/TOOLING.md#benchmarks) for constrained-stack and platform details.

## Slot analysis cost

Compare matched hosts with `benchmark_rewrite_slot_analysis.py` on the same source graph; require equal generated output for each policy. Full logical compaction is not a default optimization.
