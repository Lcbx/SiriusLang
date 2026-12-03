# Native compiler frame-cost baseline

This measures the full-frame zero initialization and return cleanup policy
in the rewrite's C backend, not allocation counts or record reference counts.
Records, unions and optionals are inline; cleanup recursively visits their
managed children. No compiler or runtime policy is changed by this benchmark.

From the repository root:

```sh
python tools/benchmark_rewrite_frames.py --json .build/frames-current.json
# Reuse C emitted by the current rewrite for rewrite/src/main.sirius:
python tools/benchmark_rewrite_frames.py --generated /path/to/compiler.c --json .build/frames-current.json
python rewrite/tests/test_rewrite_frames.py
```

The runner builds R1 with the existing seed if necessary, emits the full
compiler graph, then builds two native compilers with strict Clang/GCC C11
flags (default `-O0`). It runs three uninstrumented full-graph translations
and one instrumented translation, requiring byte-identical output to the
input compiler C in all runs. Build time is excluded. Use `--repeats`,
`--sample-every`, `--optimization` and `--timeout` to adjust the workload.
The report contains emitted-C and runtime hashes, toolchain, per-function
storage groups, return-site counts, call counts and raw timing totals.

The profiler instruments a temporary C copy, checking the dense slot and
complete return-cleanup patterns before inserting counters. It fails on a
mismatch; adapt it explicitly when selective cleanup or a new emitter layout
is implemented. For each function, entries and normal returns are counted
exactly. Multiplying these counts by the statically verified ownership cell
count gives the logical number of cells zero-initialized and visited by
cleanup (including cells already empty). Scalar slots are excluded; a large
inline aggregate counts as one cell, not one byte or one reference credit.
These are source-level visits, not hardware store or release counts.

The separate profile samples the first invocation and every 256th thereafter
per function (configurable). C11 `timespec_get` measures entry declarations,
return cleanup loops and a nearby empty clock interval. Entry parameter
retains and result transfer are excluded. Raw samples include measurement
overhead, compiler scheduling and recursive managed-child releases; an
empty interval is only a clock-floor reference. Reversed clock samples are
counted and discarded. Sampling can be biased by recurring control paths;
rare functions have few samples. Do not equate weighted estimates with a
measured speedup or subtract them from whole-process time as guaranteed
savings. The uninstrumented translation timings are the comparison baseline.

## December 3, 2026 baseline

[Raw report](baseline-linux-clang17.json): Linux x86-64, AMD EPYC 9V74,
Clang 17 `-O0`, default 8 MiB stack limit. C SHA-256
`83dfe04afb53d1ebf91b08f3bb2afe3e2d108866dafaa4f7b279f63c0139b73e`
(the fused field-transfer fixed point). Two independent profiler runs agreed
on all per-function call/return counts and static layouts.

- 149 generated functions; 121 called; 19,024 static ownership cells summed
  across functions; largest single frame: 2,978 ownership cells.
- 14,107,081 calls and returns, 175,353,141 logical entry cell visits and
  175,353,141 logical exit cell visits.
- Plain translation: 8.156, 7.898, 7.940 seconds (median 7.940 s).
  Profiled translation: 8.331 s. All four outputs equal the input C.

The largest contributors by cell visits (generated C function IDs are tied
to the recorded C hash):

| Function | Calls | Cells per frame | Visits per phase | Sample mean entry / cleanup / clock (ns) |
| --- | ---: | ---: | ---: | ---: |
| f34 | 2,485,313 | 34 | 84,500,642 | 32 / 247 / 26 |
| f71 | 17,151 | 1,098 | 18,831,798 | 1,667 / 35,195 / 24 |
| f51 | 43,998 | 311 | 13,683,378 | 192 / 1,091 / 25 |
| f1 | 4,268,275 | 3 | 12,804,825 | 29 / 48 / 24 |
| f2 | 1,703,384 | 6 | 10,220,304 | 29 / 69 / 24 |

Across all functions there were 55,179 samples per phase and no clock
reversals. Weighting each function's sampled mean by its total call count
yields approximately 0.49 s gross entry time, 2.36 s gross cleanup time and
0.34 s clock floor. These estimates are diagnostic, not exclusive CPU
profiles or evidence that all cleanup is unnecessary. The earlier replicate
gave 0.51, 2.32 and 0.36 s respectively.

## Consequence for the ownership plan

Full-frame cleanup merits a targeted experiment before region allocation.
In particular, f34 contributes 48.2% of visits; its multiple early returns
walk the complete frame even if only a subset was initialized. Derive
per-return possibly-owned sets in MIR, preserve definite availability and
zero-safe cleanup at joins, then emit only the verified necessary cells.
Measure actual empty visits separately if needed, and compare the same
workload's timing, ARC, CoW and fixed point before claiming an improvement.
Entry zero elimination needs its own proof (including implicit overwrite
stores and loop revisits) and should not be coupled to that first change.
No conclusions about Windows or optimized C timings follow from this run.
