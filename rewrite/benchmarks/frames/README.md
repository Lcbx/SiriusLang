# Native compiler frame-cost measurements

This measures frame zero initialization and return cleanup in the rewrite's
C backend, not allocation counts or record reference counts.
Records, unions and optionals are inline; cleanup recursively visits their
managed children. The benchmark itself does not change compiler or runtime policy.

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
The schema-2 report contains emitted-C, expected-output and runtime hashes,
toolchain, per-function storage groups, static cell counts for each return
site, call counts, dynamic cleanup visits and raw timing totals. The original
baseline below remains a schema-1 report.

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
released, and are excluded from entry/return visits. Physical slot reuse is
not implemented.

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

## Selective return cleanup experiment (December 3)

Four implementations were tried and reverted. All kept zero initialization and
zero-safe conditional release; no runtime record reference counts or flags were
introduced. The existing typed verifier supplied write/consume and successor
information, and the emitter rechecked the elaborated MIR before generation.

| Experiment | Observation (strict C11, Clang 17 `-O0`) |
| --- | --- |
| Widen instruction-level may-state matrix to cover all owned slots | Fixed point; 34.604 s then 32.904 s for two native translations |
| Compute may-state unions at basic-block boundaries | Fixed point; 13.982 s then 13.083 s |
| Conservative backward-edge interval bounds, terminal-block kills, sparse ranges | Fixed point after handling immediately consumed elaboration temporaries; 10.496 s then 9.074 s |
| Conservative logical-slot prefixes, grouped cleanup loops | Fixed point; 8.927 s then 8.440 s before controlled comparison |

These single-generation timings were diagnostic, on different experimental
compiler source graphs; they are not a controlled comparison of the variants.
The first interval-bound implementation failed verification of valid elaborated
MIR (`lexer.tokenize: invalid return cleanup slots`); the conservative proof
needed to exclude the inserted receiver temporary when its only definition is
immediately consumed. It was corrected before the reported fixed point.

For the prefix variant, a same-source comparison was made. The pre-experiment
compiler emitted full-frame C for the experimental compiler source graph. The
resulting native compiler emitted selective C for the *same* graph. Both native
binaries were then run on that graph, using the same toolchain/runtime/flags;
all outputs, including both instrumented runs, matched the selective fixed point.
This isolates generated cleanup differences from changes to the compiler's own
source algorithm. It does not isolate a particular runtime cost (e.g. code layout).

| Metric | Full-frame generated C | Selective-prefix C |
| --- | ---: | ---: |
| Calls / returns | 15,325,001 | 15,325,001 |
| Entry cell visits | 183,647,282 | 183,647,282 |
| Return cell visits | 183,647,282 | 126,000,660 |
| f34 return cell visits | 86,054,238 | 35,061,042 |
| Plain run 1 | 8.539 s | 8.501 s |
| Plain run 2 | 8.383 s | 9.053 s |
| Plain median | 8.461 s | 8.777 s |
| Profiled run | 8.666 s | 8.621 s |

Raw reports: [full](selective-prefix-full-linux-clang17.json) and
[selective](selective-prefix-selective-linux-clang17.json). Visits decreased
31.4% (57,646,622), including a 59.3% decrease in f34. No elapsed-time
improvement was established: the two-run median is 3.7% higher, with only two
samples per policy and sequential rather than randomized trials. The original
compiler's historical median was 7.940 s on its smaller source graph, so it is
not a same-source control. No speedup is inferred from sampled block timings.

To compare two generated compilers on the same source graph (the `--expected`
option allows the full-frame C to emit different but byte-identical expected
selective C, and `--source` selects the exact experimental graph):

```sh
python tools/benchmark_rewrite_frames.py --generated full.c \
  --expected selective.c --source experimental/rewrite/src \
  --repeats 2 --json full.json
python tools/benchmark_rewrite_frames.py --generated selective.c \
  --source experimental/rewrite/src --repeats 2 --json selective.json
```

The experimental source changes were reverted rather than committed. The
retained benchmark and focused ARC regression measure per-return costs, but no
production ownership behavior has changed. After reverting, the schema-2
profiler reproduced the original 14,107,081 calls and 175,353,141 visits per
phase, with byte-identical compiler output. The retained ownership IR and
ownership-profile regression suites passed (ARC, exact CoW/snapshot counts). The experimental compilers were
checked for the native fixed point, not through the complete ARC/CoW or Windows
suite. Revisit selective cleanup with lower-cost shared dataflow/earlier scope
drops; do not adopt it based on logical visit counts alone. Entry zero
elimination, block-scope lifetimes and storage reuse remain separate tasks.
