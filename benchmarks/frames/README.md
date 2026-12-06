# Native compiler frame-cost measurements

This measures frame zero initialization and return cleanup in the rewrite's
C backend, not allocation counts or record reference counts.
Records, unions and optionals are inline; cleanup recursively visits their
managed children. The benchmark itself does not change compiler or runtime policy.

From the repository root:

```sh
python tools/benchmark_rewrite_frames.py --json .build/frames-current.json
# Reuse C emitted by the current rewrite for src/main.sirius:
python tools/benchmark_rewrite_frames.py --generated /path/to/compiler.c --json .build/frames-current.json
python tests/test_rewrite_frames.py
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
  --expected selective.c --source experimental/src \
  --repeats 2 --json full.json
python tools/benchmark_rewrite_frames.py --generated selective.c \
  --source experimental/src --repeats 2 --json selective.json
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

## Experimental physical slot reuse (December 3)

Unlike selective return cleanup, the new opt-in layout pass uses actual
physical cell reuse. The unchanged ownership pipeline produces one verified
logical MIR for both policies. The new pass combines backward block liveness
with forward may-ownership at block boundaries, then takes conservative
interval envelopes of those facts and every operand, definition, consume and
conditional clear. Compatible nonoverlapping intervals share a C cell.
Borrowed cells remain separate; the full logical cleanup list maps to each
physical owning cell exactly once. No reference-count or CoW operations are
removed by this layout pass.

Same-source comparison: Linux x86-64, Clang 17 `-O0`, 8 MiB stack limit,
197 generated functions. The dense and reused native compilers both translated
the final graph in reuse mode, and all plain and profiled outputs matched the
reuse fixed point. Both layout modes independently reproduced their own C.

| Metric | Dense layout | Reused layout |
| --- | ---: | ---: |
| Non-borrowed static cells (sum) | 40,119 | 15,681 |
| Owning static cells (sum) | 16,320 | 8,512 |
| Largest owning frame (cells) | 2,367 | 1,134 |
| Borrowed static cells (sum) | 6,197 | 6,197 |
| Calls / returns | 43,719,011 | 43,719,011 |
| Entry cell visits | 209,456,799 | 157,786,621 |
| Return cell visits | 209,456,799 | 157,786,621 |
| Maximum single generated function stack frame (Clang `-fstack-usage`, bytes) | 294,296 | 241,368 |
| Generated C (bytes) | 4,247,549 | 4,165,534 |
| Plain run 1 | 8.065 s | 7.800 s |
| Plain run 2 | 8.119 s | 8.525 s |
| Plain median | 8.092 s | 8.163 s |
| Profiled run | 9.743 s | 7.757 s |

Raw reports: [dense](reuse-dense-linux-clang17.json) and
[reused](reuse-reused-linux-clang17.json). Visits drop 24.7%; static
non-borrowed cells drop 60.9%. Cell counts are not byte counts. The maximum
individual C frame is a compiler static estimate, not the total recursive
stack watermark. The two-run timing sample does not establish a speedup;
other regression runs were active during these final measurements. In a
separate interleaved three-run trial of the provisional implementation (before
the final default-policy and mapping-check changes), the dense-layout compiler
needed medians of 6.82 s to emit dense C and 8.44 s to emit reused C; the
reused-layout compiler needed 6.43 s and 7.91 s respectively. This identifies
additional analysis cost rather than an ARC regression. An additional two-run
interleaved sample on the final binaries (with regression jobs also active)
confirmed the analysis cost: 6.962/8.277 s (dense-layout compiler emitting
dense/reused C) and 6.768/8.154 s (reused-layout compiler emitting dense/reused
C). Sampling Linux `/proc/<pid>/status` every 20 ms observed stack mapping
sizes of 3,436–3,440 KiB for the dense-layout binary and 2,836–2,840 KiB for
the reused-layout binary, independent of output mode. This is a sampled Linux
virtual stack mapping watermark, not an exact measurement of stack pointer
usage. Sampled RSS was variable (30,668–35,600 KiB across all eight runs);
no reliable RSS reduction is established. The raw sample is
[here](reuse-memory-linux-clang17.json). Both final binaries segfault at a
1 MiB Linux stack limit; Windows remains untested. Keep the
reuse policy opt-in rather than trading compiler time for frame-size gains
by default. A future step should share decoded final-verifier flow facts,
reduce analysis costs, and consider reusing non-owning cells.

Reproduce the matched comparison with a compiler built from the current
rewrite and the existing frame tool:

```sh
rewrite --compile-modules src main dense.c
rewrite --compile-modules-reuse-slots src main reused.c
python tools/benchmark_rewrite_frames.py --reuse-slots --generated dense.c \
  --expected reused.c --repeats 2 --json dense.json
python tools/benchmark_rewrite_frames.py --reuse-slots --generated reused.c \
  --repeats 2 --json reused.json
clang -std=c11 -O0 -fstack-usage -I runtime -c dense.c -o dense.o
clang -std=c11 -O0 -fstack-usage -I runtime -c reused.c -o reused.o
```

The `--reuse-slots` benchmark flag controls the translation workload, not the
input binary's physical layout. Compare identical output policy on both input
binaries to isolate layout changes. To measure layout-analysis cost, run the
same binary with `--compile-modules` and `--compile-modules-reuse-slots`.

## Shared final verification and cheaper interval allocation (December 3)

Final verification now computes interval envelopes from the same decoded MIR
that it checks for initialized values, empty destinations and stable loans.
Only the envelopes are retained across functions. Two boundary sweeps mask
already-seen bits, visiting each slot at most twice instead of at every live
boundary. First-fit searches use insertion-ordered per-storage-group lists.
The original interval bounds and first-fit decisions are preserved.

Matched translation of the preceding revision's source graph, using two
Clang 17 `-O0` dense-layout compiler binaries on Linux x86-64, interleaved in
old/new/new/old order. Both compilers produce byte-identical C for each output
mode (SHA-256 recorded in the raw report).

| Output layout | Previous compiler median | Updated compiler median |
| --- | ---: | ---: |
| Dense | 6.631 s | 6.308 s |
| Reused | 8.029 s | 7.336 s |
| Additional reuse cost | 1.398 s | 1.028 s |

The observed reused-emission elapsed time is about 8.6% lower; the incremental
reuse cost drops about 26.5%. The sample is small and the compiler binaries
also differ in their own generated code. It does not isolate the cost of each
individual optimization. The shared-decoding-only trial is included for
comparison. Reuse still adds about 16% to translation time; keep it opt-in.

[Raw timing and output-hash report](reuse-analysis-linux-clang17.json).
To reproduce, build the previous and current rewrite compilers with dense
emission, then use each to translate the same previous source graph with both
`--compile-modules` and `--compile-modules-reuse-slots`. Compare generated
files within each mode, not between modes. The previous graph is the revision
before this change (`sirius-slot-reuse.zip`).

Both updated native fixed points pass. The slot tests cover conditional clears,
may-owned joins, backedges, nested loans, slots 63/64 at a bitset word boundary,
invalid modules with no partial layout result, and unchanged ARC/CoW counters.
Full compiler ARC/physical-root auditing and platform stack validation remain
open.

## Non-owning physical cell reuse (December 3)

The existing verified interval envelopes include all transitive borrow-owner
reads, as well as definitions and prologue parameter stores. Color borrowed
slots in disjoint storage groups with the same C-type compatibility rules as
owning slots. Keep non-owning declarations uninitialized and exclude their
groups from return cleanup. The replay check now covers both classes. No
ownership analysis or runtime policy changes.

Matched translation of the preceding revision (`sirius-reuse-analysis.zip`)
with dense-layout compiler binaries on Linux x86-64, Clang 17 `-O0`. Static
counts are from the frame instrumenter; maximum C frame sizes are from
`clang -fstack-usage` on the two reused outputs.

| Metric | Previous reuse | Borrowed-cell reuse |
| --- | ---: | ---: |
| Borrowed cells | 6,206 | 1,413 |
| Non-borrowed cells | 15,704 | 15,704 |
| Owning cells (subset of non-borrowed) | 8,529 | 8,529 |
| Generated C bytes | 4,174,390 | 3,986,434 |
| Largest individual C frame (bytes) | 241,368 | 209,128 |

The owning/scalar groups and cleanup visit counts match for all 198 functions.
Dense output is byte-identical across versions. Two runs per binary/mode give
median dense emission of 6.253 and 6.400 s and reused emission of 7.351 and
7.468 s (previous and updated respectively). The reused output is smaller but
there is no established elapsed-time improvement; reuse remains opt-in. The
first benchmark batch was interrupted after its first comparison; the second
comparison was run separately in reverse order. Raw times, hashes and frame
sizes are in [borrow-reuse-linux-clang17.json](borrow-reuse-linux-clang17.json).

Both native fixed points pass. Four source workloads compare exact ARC/CoW
counters, peak buffers and output under audit/profile builds. The dedicated
borrowed-slot workload checks sequential, overlapping and mixed-type loans
and parameter prologue interference. Full compiler ARC auditing, dynamic
stack high-water and Windows validation remain open.


## Identity-loan propagation (December 3)

Canonicalize verified `BorrowCopy` chains before last-use analysis, keeping
field projections, owned snapshots, parameters and lexical/CFG coordinates.
The decoder records the explicit operand prefix; canonicalization rebuilds
only affected flow facts and the implicit owner suffix. This avoids counting
an eliminated alias twice at a call. Final MIR is independently verified.

Matched translation of the preceding 199-function compiler source graph
(uploaded revision `f9c3feed1fd1e3c3b42f850c20282e3e61ed1f7d`) with native
compiler binaries, dense layout, Linux x86-64, Clang 17 `-O0`:

| Metric | Before | After |
| --- | ---: | ---: |
| Borrowed C cells | 6,218 | 1,543 |
| Owning cleanup cells | 16,368 | 16,368 |
| Generated C bytes | 4,262,398 | 3,936,947 |
| Largest single C frame (`-fstack-usage`, bytes) | 294,296 | 261,912 |
| Matched translation median (3 runs) | 6.546 s | 6.256 s |

Raw elapsed times (seconds): before 6.415, 6.617, 6.546; after 6.256,
6.327, 5.973. Alternate old/new and new/old on the exact same preceding
source graph, using `--compile-modules <source-root> main <output.c>`.
All outputs match within their respective versions. Borrowed-cell and cleanup
counts come from `tools/benchmark_rewrite_frames.py`'s `instrument` function;
compile each emitted file with `clang -std=c11 -O0 -fstack-usage -I
runtime -c <output.c>` for the static frame estimate. Before and after
C SHA-256: `370cf34445a6b38ea6c3d35c27feab5b05937a09e9f817b27a9e8173f2e953e0`
and `d31c70815985ad2092a26f478162ff1e203673ccd28e4360dc0af0c45785fb92`.

The first implementation redundantly decoded and verified the intermediate
body (8.23 s in one matched run); flow reuse and local instruction-array
updates remove that overhead. The final modest elapsed-time improvement is
not an isolated pass cost or an optimized native runtime benchmark. The
static frame result is not dynamic stack high-water usage.

The borrows, call-take, slots, early-drops, lexical, frames and ownership-IR
suites pass, including repeated/single-occurrence call transfer checks,
non-topological definitions, snapshots and ARC-audited fixtures. R3/R4 emit
byte-identical 4,181,586-byte C under strict Clang C11. The updated rewrite
was built through the preceding native compiler, not directly from the legacy
seed; the complete direct seed build and full compiler ARC audit remain open.
Physical removal of `NO_TYPE` logical IDs is deferred. See the next section
for canonical field paths.

## Canonical field loan paths

After identity propagation, flatten nested `BorrowField` and `BorrowPath`
loans to the first owned slot or borrowed parameter. Projection-only
intermediates become `NO_TYPE`/`Nop`; independently read values remain
materialized. Verify paths against the canonical record descriptors and
rebuild the affected direct/implicit inputs before last-use analysis.
Root mutations still invalidate loans conservatively. No runtime changes.

Matched translation of the preceding 202-function compiler graph (the
identity-propagation revision), native Clang 17 `-O0`, Linux x86-64, dense
storage, three alternating runs:

| Metric | Identity only | Canonical paths |
| --- | ---: | ---: |
| Borrowed C cells | 1,565 | 1,484 |
| Owning cleanup cells | 16,858 | 16,858 |
| Materialized field-loan assignments | 1,291 | 1,210 |
| Multi-field path assignments | 0 | 144 |
| Generated C bytes | 4,181,586 | 4,176,647 |
| Largest single C frame (`-fstack-usage`, bytes) | 261,912 | 261,768 |
| Sum of static C function frames (bytes) | 1,727,800 | 1,721,640 |
| Matched translation median (3 runs) | 6.580 s | 6.441 s |

Raw times (seconds): before 6.580, 6.674, 6.444; after 6.441, 6.312,
6.539. These timings precede the explicit typed-binding seed compatibility
fix; the final compiler emits byte-identical matched C. Counts from the frame
instrumenter and emitted field-assignment patterns; static frame sizes from
Clang `-O0 -fstack-usage`. Before and after C SHA-256:
`8c8f5c79bab95afb7866cb86d9f50dc91f97dc90ea4524777d2a848549b95b2f` and
`d7cf58e75fc3d6dd5d2bd1cc84f312d68be0fb62965a6d37ab08929a3c6c942e`.
The improvement in matched C size is only 0.12%; the added compiler code
increases its own fixed-point C size to 4,242,209 bytes. Keep the pass for
canonical root dependencies and removal of inline-record temporaries, not
on the basis of an established timing win.

The `borrow_paths_ir` fixture checks a reordered three-field chain with an
identity loan, malformed field paths and owner maps, independent uses and
root mutation rejection. Native borrowed-slot tests preserve all measured
ARC/CoW counters between dense and reused layouts; the three reader functions
of `borrowed_slots` use 4/4/3 dense and 3/4/3 reused borrowed cells (previously
6/6/4 and 4/6/4). Logical slot holes remain; array and dictionary element loans
and path-sensitive mutation analysis are not added by this change.

The eight focused suites (borrows, slots, call-take, early-drops, lexical,
frames, ownership-IR and ownership-profile) pass on the final compiler.
The initial seed build exposed an inherited indexed union assignment
incompatibility; explicitly typed `Instruction` bindings fix it without
changing the legacy compiler. The seed-built R1 and its native R2 emit
byte-identical 4,242,209-byte C, also matching the native fixed point.
The full compiler shadow-root audit, complete regression suite and Windows
validation remain open.

## Logical MIR compaction

Matched translation of the preceding 206-function selective-loan-facts
compiler graph, Linux x86-64, Clang 17 `-O0`, three alternating runs per
experiment. Retained: compact typed nodes and conversions during lowering,
combining arena-slot and parser-target remapping in the existing instruction
rewrite. Lexical ranges remain source-relative; sparse explicit MIR and loan
holes after canonicalization are unchanged.

| Stage | Slots before | Slots after | Holes before | Holes after |
| --- | ---: | ---: | ---: | ---: |
| Raw | 55,502 | 49,045 | 6,457 | 0 |
| Inferred | 55,528 | 49,071 | 6,457 | 0 |
| Final | 55,528 | 49,071 | 11,377 | 4,920 |

Final packed state width summed across functions (64 slots per word):
982 -> 878 words; maximum logical function: 6,499 -> 5,725 slots.
Final instructions and Nops remain 71,658 and 23,991. Matched C size:
4,251,300 -> 4,251,052 bytes. The native fixed point is 4,270,239 bytes.

| Experiment | Baseline median | Candidate median | Decision |
| --- | ---: | ---: | --- |
| Separate late slot rewrite | 6.514 s | 6.807 s | Discard (+4.5%) |
| Lowering-time slot mapping | 6.254 s | 6.315 s | Retain (smaller metadata; +1.0%, no proven speedup) |
| Lowering + lexical-safe Nop coalescing | 6.372 s | 6.570 s | Discard (+3.1%) |
| Same with Nop decoder/drop fast paths | 6.247 s | 6.506 s | Discard (+4.1%) |

The discarded Nop variant preserves Nops at lexical boundaries and the
terminal fallthrough sentinel, remaps jump targets and omits only Nops with
no edge cleanup. It reduced final instructions to 65,807, Nops to 18,140
and matched C to 4,140,407 bytes. Its extra analysis overhead outweighed
these gains in the measured workload. Do not retain it as a default pass.

Raw timings (seconds, in paired run order; before/after):
late 6.054/6.681, 6.514/7.188, 6.616/6.807;
lowering 6.348/6.615, 6.233/6.286, 6.254/6.315;
Nop 6.309/6.317, 6.372/6.602, 6.553/6.570;
fast Nop 6.247/6.804, 6.087/6.506, 6.396/6.416.
These are small timing samples, not isolated pass costs or memory measurements.
Matched C SHA-256 before/retained:
`6cf71ef54820e281c1d9a48ffe729d96d0c1f5254ee10fdf4e1d10e23063a7ee` /
`2f3d77c6da343ded19cfc41b8fb50ddc244c6cec8f89d2606e7acea66d8c40a5`.

Reproduce the MIR counts using `slot_compaction_stats.sirius`: copy the
revision's `src/*.sirius` to a scratch module root, copy the driver
there as `Stats.sirius`, compile with `--compile-modules <root> Stats stats.c`,
link with the rewrite runtime using the normal strict C11 flags, and run
`stats <matched-source-root>`. The driver verifies each of the raw, inferred
and final modules before counting slots and instructions. Use the same
selective-loan-facts source root for both revisions.


## Sparse cleanup emission

Matched translation of the preceding 206-function logical-compaction graph,
Linux x86-64, Clang 17 `-O0`, three alternating runs. The final verifier
collects definitely-empty clears and potentially occupied return roots from
its existing may-initialization fixed point. Full logical cleanup lists
remain mandatory; default last-use emission uses the sparse proof in both
physical layouts. Conservative and lexical scope-drop modes retain full
cleanup. Frame layout and entry zero-initialization are unchanged.

| Metric | Baseline | Sparse |
| --- | ---: | ---: |
| Dense translation median | 6.695 s | 4.978 s |
| Reused translation median | 7.502 s | 5.839 s |
| Dense emitted bytes | 4,270,239 | 3,557,505 |
| Reused emitted bytes | 4,145,180 | 3,435,487 |
| Dense physical return cleanup visits (static) | 341,281 | 0 |
| Reused physical return cleanup visits (static) | 202,070 | 0 |
| Zero-store statements (either layout) | 11,177 | 9,060 |

All 959 return sites have empty residual ownership after transferring the
result. These static counts do not measure executed cleanup operations.
Raw paired timings (seconds): dense 7.074/5.128, 6.695/4.978,
6.585/4.974; reused 7.501/5.697, 7.548/5.839, 7.502/5.903.

The discarded first implementation replayed block may-ownership facts in
reused-slot emission; its translation median increased from 7.453 to
7.719 s. For an isolated generated-code comparison, compile the matched
reused C outputs of the preceding graph with identical Clang/runtime flags,
then run both compilers on that same graph in default dense mode. Both
produce identical 4,270,239-byte C. Full/sparse cleanup timings were
5.903/4.852, 6.299/4.850, 6.294/4.950 s (medians 6.294/4.852 s).
The retained verifier implementation produces the same reused C as this
experiment, without an extra CFG analysis. End-to-end timings include
both the analysis change and the compiled compiler's reduced cleanup.
These are small samples, not isolated final-pass costs or memory measures.

The ten focused suites (slots, frames, borrows, early-drops, lexical,
call-take, ownership-IR, ownership-profile, contextual unions and nested
updates) pass. Exact cleanup-plan fixtures cover possible vs definite
emptiness, joins, backedges, word boundaries, borrowed roots, result
transfers and error rejection. Native R3/R4 and a fresh legacy-seed-built
rewrite emit identical 3,591,806-byte C (SHA-256
`c1be2d52337c14e6336a65d02174d3872c124814a22bf4cb05eae2c925b4bd78`).
Full regression suite, Windows, whole-compiler shadow-root audit and peak
memory measurements remain untested.


## Result initialization without overwrite release

Matched translation of the preceding sparse-cleanup compiler graph, Linux
x86-64, Clang 17 `-O0`, three alternating runs. Reuse final verifier
may-initialization facts to mark whole-slot result writes that need no old
value released. This includes consuming receiver updates that reset the
result cell before storing. Retain the release helper for possibly occupied
replacements, even on a loop revisit or a partially initialized join. Field
updates, explicit drops, entry zeroing and the conservative MIR contract
are unchanged; both last-use layouts use the same emission plan.

| Metric | Baseline | Initialization |
| --- | ---: | ---: |
| Dense translation median | 5.042 s | 4.631 s |
| Reused translation median | 5.978 s | 5.432 s |
| Dense emitted bytes | 3,591,806 | 3,481,344 |
| Reused emitted bytes | 3,468,094 | 3,357,632 |
| Static replacement-helper calls (either layout) | 17,065 | 9,115 |

Static calls count `store_*(&` occurrences (not helper definitions). Removed
7,950 calls: 4,038 string, 1,887 record, 875 generic array, 517 i64 array,
362 union, 137 dictionary and 134 optional. They include no-op releases of
zero-initialized aggregates, not just null pointer releases. Raw paired times
(seconds): dense 5.042/4.631, 4.913/4.502, 5.164/4.726; reused
6.060/5.432, 5.978/5.689, 5.871/5.237. Each compiler/layout's three outputs
are byte-identical. Dense matched SHA-256 before/after:
`c1be2d52337c14e6336a65d02174d3872c124814a22bf4cb05eae2c925b4bd78` /
`db2e477ea37950a4780741aef68226459552ccb7773c8b13a158b56bd7c7920e`.
Native R3/R4 fixed point: 3,491,215 bytes (SHA-256
`082af7d66bb621adcbfaf8c1771081d0a02381aebe95b1fd24185ae6d24fa809`).

All sixteen selected regression suites pass (slots, frames, borrows,
early-drops, lexical, call-take, ownership-IR, ownership-profile, contextual
unions, nested updates, optionals, managed arrays, dictionaries, aggregate
rewrap, equality and I/O). Exact plan tests cover first writes, true
replacement, explicit drop, conditional ownership at joins, loop revisits,
consuming receiver transfers, borrowed cells and packed-state boundaries.
Native ARC-audited fixtures assert direct initialization for every owning
storage family in both layouts.

To isolate generated-code effects, compile both matched dense C outputs
with identical Clang/runtime flags, then run each on the same preceding
source graph. Both generated compilers implement the same preceding
compiler logic and emit identical 3,591,806-byte C. Three alternating
paired times (seconds): 6.063/5.035, 5.517/4.927, 5.248/4.474 (medians
5.517/4.927 s, 10.7% lower). Median maximum RSS from `/usr/bin/time -f %M`
was 35,324/35,088 KiB. Timing samples are small and only cover `-O0`.

For a separate profiled run of each matched binary, define
`SIRIUS_OWNERSHIP_PROFILE` and `SIRIUS_OWNERSHIP_PEAK`; instrument a scratch
copy of the runtime to count null arguments at entry to each of
`s_array_i64_release`, `s_string_release`, `s_array_release`, and
`s_dict_release` (before the existing null guard). Report the four counters
at normal exit, e.g. with `atexit` in `s_rewrite_init`. The shipped runtime
is unchanged. These null calls are not counted by ordinary ARC counters.

| Dynamic null-release calls | Baseline | Initialization |
| --- | ---: | ---: |
| i64 arrays | 20,329,210 | 1,598 |
| Strings | 12,372,685 | 0 |
| Generic arrays | 20,265,486 | 6,477 |
| Dictionaries | 1,214,938 | 0 |
| Total | 54,182,319 | 8,075 |

All ordinary ownership counters and peak live buffer counts (161,668)
match exactly; tracked allocations and frees balance. Both profiled runs
emit identical C. This confirms the optimization removes empty release
checks rather than changing actual credits or clone behavior on this graph.

The fresh legacy-seed-built rewrite emits exactly the native R3/R4 fixed
point. Full regression suite, Windows and whole-compiler shadow-root ARC
audit were not performed.


## Selective function-entry zero initialization

Reuse final verification's converged must/may facts. A remaining whole-slot
replacement, conditional Clear or return release can read old storage even
when the slot is not definitely initialized. Mark its logical slot and retain
entry zeroing for the entire compatible owning storage group. Definitely
initialized operands, direct initialization, omitted empty clears and explicit
consumes need no initial zero representation; the consumes reset their cells.
Reused cells are protected by the existing possible-ownership intervals.
No change to the MIR contract, physical frame layout, runtime, or full-zero
conservative and lexical scope-drop modes. The frame profiler counts only
explicitly initialized groups, rather than assuming all owning cells are zeroed.

Matched preceding overwrite-elision source graph, Linux/Clang 17 `-O0`,
three alternating runs for each layout:

| Metric | Baseline | Selective entry zeroing |
| --- | ---: | ---: |
| Dense translation median | 4.869 s | 4.560 s |
| Reused translation median | 5.563 s | 5.607 s |
| Dense emitted bytes | 3,491,215 | 3,485,305 |
| Reused emitted bytes | 3,367,167 | 3,361,257 |
| Dense static zeroed cells | 17,543 | 0 |
| Reused static zeroed cells | 9,436 | 0 |
| Static zeroed groups (either layout) | 985 | 0 |
| Static replacement-helper calls (either layout) | 9,106 | 9,106 |

Raw paired times (seconds): dense 4.986/4.556, 4.869/4.560,
4.723/4.820; reused 5.563/5.607, 5.421/5.869, 5.566/5.411.
Each compiler/layout's three outputs are identical. Dense matched SHA-256
before/after:
`082af7d66bb621adcbfaf8c1771081d0a02381aebe95b1fd24185ae6d24fa809` /
`862912d93e474b163f6122fd6f86a6ecd45032940426e7981483d874dba3aaf1`.
The 5,910-byte reduction is exactly the removal of 985 ` = {0}` suffixes.

For an isolated generated-code comparison, compile each matched C output
with identical flags and runtime, then run each on the preceding source
graph. All four generated compilers implement the same preceding compiler
logic and produce identical 3,491,215-byte dense output.

| Metric | Full entry zeroing | Selective entry zeroing |
| --- | ---: | ---: |
| Dense isolated median | 4.587 s | 4.567 s |
| Reused isolated median | 4.363 s | 4.280 s |
| Dense median peak RSS (KiB) | 35,384 | 35,404 |
| Reused median peak RSS (KiB) | 34,792 | 34,756 |
| Dense dynamic function calls | 38,949,195 | 38,949,195 |
| Dense dynamic entry cell visits | 206,803,022 | 0 |
| Dense peak tracked live buffers | 162,391 | 162,391 |

Raw isolated paired times: dense 4.553/4.488, 4.587/4.721,
4.604/4.567; reused 4.417/4.320, 4.282/4.196, 4.363/4.280.
Frame visits were measured in separately instrumented dense runs (sample
interval 256). All ordinary ARC, allocation and CoW counters match exactly
in separate dense profile runs; tracked allocations and frees balance.
These are logical source-level cell visits, not hardware writes or bytes.
The isolated speed differences are small; there is no established large
runtime speedup or peak-memory reduction. Retain the simple group-level
proof rather than adding a finer physical dataflow pass.

All sixteen selected regression suites pass (slots, frames, borrows,
early-drops, lexical, call-take, ownership-IR, ownership-profile, contextual
unions, nested updates, optionals, managed arrays, dictionaries, aggregate
rewrap, equality and I/O). Exact plan tests cover possible-only ownership
at Clear, overwrite and return, loop backedges, borrowed roots, and bits
63/64. Native layout tests check the removal of entry initialization and
conservative full-zero mode. A scratch diagnostic emitter with the last-use
pass disabled also retained the string group's zero initializer while
leaving an independent array group uninitialized, for a raw MIR function
with conditional overwrite, Clear and return ownership. Both branch paths
printed the expected results under the native ARC audit, in both layouts.
This scratch emitter is not shipped. The two matched selective generated
compilers also completed the full graph translation under Clang
MemorySanitizer (`-O0 -g -fsanitize=memory -fPIE -pie`) without reported
uninitialized reads and emitted exactly the expected preceding C.

Native R3/R4 and a fresh legacy-seed-built rewrite emit identical
3,492,154-byte C (SHA-256
`1c404644eba7c1f0429b5b4c2689c4627793c18c0765d5737d71a213e2e1e471`).
Full regression suite, Windows, optimized C builds and the whole-compiler
shadow-root ARC audit remain untested.


## Physical native stack measurements (December 5)

[O0 report](stack-linux-clang17-O0.json) and
[O2 report](stack-linux-clang17-O2.json). Linux x86-64, Clang 17, strict C11.
This separate benchmark compiles the matched complete compiler graph under
four policies, then runs the ordinary generated bodies (no ARC or logical
frame instrumentation) on a 16 MiB private pthread stack. The stack is painted
with a deterministic byte pattern before thread creation and protected by a
lower guard page. After join, the lowest changed byte gives the extent of
observed stack writes from the top. This includes the wrapper, pthread and
runtime/library activity; it is a lower bound on touched extent (writes may
match the paint), not the maximum stack-pointer excursion, committed pages,
RSS or a theoretical bound. Clang's `-fstack-usage` additionally reports static
individual native frames. All successful translations reproduce the expected
mode-specific C byte for byte.

| Policy | -O0 touched bytes | -O2 touched bytes | Largest -O0 static frame | Largest -O2 static frame |
| --- | ---: | ---: | ---: | ---: |
| Default | 2,754,584 | 1,297,544 | 223,816 | 113,288 |
| Slot reuse | 1,341,480 | 37,864 | 109,928 | 6,520 |
| Combined drops | 2,754,584 | 1,297,544 | 223,816 | 113,288 |
| Combined reuse | 1,341,480 | 37,864 | 109,928 | 6,520 |

Three identical repetitions per policy/optimization. Slot reuse reduces the
observed extent by 51.3% at -O0 and 97.1% at -O2. The largest frame in both
dense modes and in reused -O0 is f159; reused -O2 peaks at f252. The frame
IDs are tied to the recorded emitted C. Combined scope/last-use cleanup alone
has no effect on the observed peak. These results establish a benefit for
physical reuse separately from any combined cleanup policy; the optimizing C
backend can also exploit the much smaller physical arrays. They do not measure
translation speed or establish that a given other platform has the same stack
behavior.

The same binaries additionally run directly on the process's main thread with
`RLIMIT_STACK` set to 512, 2048 and 4096 KiB (core dumps disabled). At -O0 both
dense modes receive SIGSEGV at 512/2048 KiB and reproduce the fixed point at
4096; reused modes receive SIGSEGV at 512 and reproduce it at 2048/4096. At
-O2 both dense modes receive SIGSEGV at 512 and succeed at 2048/4096; reused
modes reproduce the fixed point at all three limits. SIGSEGV at a small limit
is consistent with stack exhaustion, not a standalone proof of its cause.

Reproduce from the root (Linux x86-64/aarch64; Clang tested):

```sh
python tools/build_compiler.py --output .build/stack-compiler
python tools/benchmark_rewrite_stack.py --compiler .build/stack-compiler --optimization 0 --json .build/stack-O0.json
python tools/benchmark_rewrite_stack.py --compiler .build/stack-compiler --optimization 2 --json .build/stack-O2.json
```

Keep the default unchanged until native loan provenance and ordinary sparse
initialization are better covered, and validate Windows and another native
backend before broad promotion. No compiler-source or seed changes are needed
for this measurement.


## Slot reuse promotion assessment

[Raw cross-toolchain report](slot-promotion-linux-clang17-gcc14.json),
December 6, 2026. Linux x86-64, Clang 17 and GCC 14.2, strict C11, ordinary
(non-ARC-instrumented) current 279-function compiler graph. The reference
compiler emitted dense and reused C independently; the dense C matches the
committed bootstrap byte for byte. No source or runtime changes.

The runner builds both layouts at `-O0` and `-O2`, then times serial
translations with **both** output policies on each executable. This separates
host layout from the cost of requesting reused output. Two measured runs per
combination (32 translations total), reversing build/output order on the
second round. Every run reproduced the corresponding reference C. Build time
is excluded; the Linux wrapper uses direct main-thread execution for timed
runs. Timings are descriptive, not confidence intervals.

| C toolchain | Optimization | Dense host → dense C | Reused host → dense C | Dense host → reused C | Reused host → reused C |
| --- | --- | ---: | ---: | ---: | ---: |
| Clang 17 | -O0 | 2.574 s | 2.600 s | 3.314 s | 3.286 s |
| Clang 17 | -O2 | 0.484 s | 0.477 s | 0.631 s | 0.636 s |
| GCC 14 | -O0 | 1.928 s | 1.887 s | 2.514 s | 2.592 s |
| GCC 14 | -O2 | 0.546 s | 0.528 s | 0.683 s | 0.673 s |

Same requested output: host-layout timing differences are at most 3.3%,
with no established speedup. Same-policy fixed points are 23–34% slower
with reuse. This is a compilation-cost tradeoff, not a runtime slowdown of
programs in general. Requesting reuse adds layout analysis as well as changing
the emitted body; profile the incremental final liveness, may-ownership,
interval and coloring phases before selecting an optimization.

For each of the eight builds, a separate same-policy fixed point runs on the
painted 16 MiB stack from the earlier measurement. This is one watermark
sample per build, not a repeated estimate or a formal maximum. The reference
output is verified for each probe. GCC frame reports include dynamic,bounded
frames; do not describe them all as static.

| Toolchain | Optimization | Dense touched bytes | Reused touched bytes | Reduction | Largest reported dense / reused frame (bytes) |
| --- | --- | ---: | ---: | ---: | ---: |
| Clang 17 | -O0 | 2,751,656 | 1,340,104 | 51.3% | 223,816 / 109,928 |
| Clang 17 | -O2 | 1,299,016 | 38,456 | 97.0% | 113,288 / 7,048 |
| GCC 14 | -O0 | 1,687,832 | 276,312 | 83.6% | 135,008 / 31,072 |
| GCC 14 | -O2 | 1,421,440 | 48,992 | 96.6% | 115,136 / 13,040 |

The same binaries were retained for the separate main-thread stack-limit
phase (512, 1024, 4096 KiB). All eight reproduce their fixed points at 4096.
At both smaller limits, all dense builds and Clang -O0 reuse receive SIGSEGV;
Clang -O2 reuse and both GCC reuse builds reproduce the fixed point. This
corroborates the watermark without claiming that every SIGSEGV is independently
diagnosed stack exhaustion. Linux is not evidence of Windows stack behavior.

The targeted GCC regression run used the same -O0 reused host with direct
execution and passed all 19 selected scripts (ARC, borrow provenance and
operand faults, independent occupancy, slot layout, collection and field
transfers, repeated operands and CoW). The complete suite was not rerun.

Reproduce from the root (the initial measured run used two repeats; stack
limits were checked afterwards on the identical binaries):

```sh
python tools/build_compiler.py --output .build/promotion-compiler
python tools/benchmark_rewrite_slot_promotion.py --compiler .build/promotion-compiler --cc clang --cc gcc --repeats 2 --jobs 4 --stack-limit-kib 512 --stack-limit-kib 1024 --stack-limit-kib 4096 --json .build/promotion.json
```

The runner also accepts one toolchain, one optimization level, and native
Windows execution without Linux stack measurements. Windows has not been
run; the linker stack reservation follows the existing build tooling. No
promotion in this patch: the memory advantage is substantial across the two
Linux toolchains, but there is still a measurable emission-cost penalty and
no native Windows evidence. Combined cleanup remains independent.

## Slot analysis cost

December 6, 2026. Matched translations of the preceding 279-function source
graph (`fb87fa7`) by old and new **dense** native compilers. A temporary
Clang `-O2` C profile times entry-to-return CPU time (`clock()`) for selected
functions (inclusive; not a sampling profile). Final interval construction
adds about 116 ms, including 58 ms in backward liveness (difference of total
liveness times), 22 ms in the separate forward may-ownership solver and 28 ms
in boundary extension; additional slot-layout work is about 8 ms. The two
profiled translations use the same binary; the phase times are approximate
and include instrumentation. See the raw function-ID mapping and timing rows.

The final verifier already computes the required may-initialization fixed
point. Reuse now consumes the owning subset of its packed states and captures
exit rows during the required validation replay. No separate forward solver
or module-wide flow cache is retained. The backward solver shares immutable
single-successor rows and avoids unchanged unions/transfers; its initial IN
rows are GEN (the first transfer from bottom). The boundary sweep visits rows
rather than repeatedly extracting the same arrays per word. The first-fit
coloring, verifier and interval semantics are unchanged. Existing facts are
recomputed after compaction, not reused across altered instruction positions.

The [matched runner](../../tools/benchmark_rewrite_slot_analysis.py) accepts
old/new native compilers and a common source root. It runs serial translations,
reverses host and policy order every round, hashes every emitted C file and
optionally records per-process peak RSS via GNU time. For example, with
separately built matching `-O2` dense hosts:

```sh
python tools/benchmark_rewrite_slot_analysis.py --baseline old-compiler \
  --candidate new-compiler --source old-src --repeats 5 \
  --gnu-time /usr/bin/time --label 'Clang 17 -O2' --json result.json
```

[Raw phase, intermediate experiments and matched timing/RSS report](slot-analysis-linux-clang17-gcc14.json).
The intermediate trials are descriptive (not directly comparable across runs).
The final comparison measures ordinary C with no audit or stack-probe
instrumentation. All output hashes agree for each policy, and a separate
comparison covers all six policies byte for byte.

| Native toolchain | Dense before / after | Reused before / after | Combined drops before / after | Combined reuse before / after |
| --- | ---: | ---: | ---: | ---: |
| Clang 17 -O2 (5) | 0.522 / 0.447 s | 0.633 / 0.516 s | 0.667 / 0.628 s | 0.785 / 0.636 s |
| Clang 17 -O0 (3) | 2.546 / 2.439 s | 3.194 / 2.690 s | — | — |
| GCC 14.2 -O2 (5) | 0.545 / 0.521 s | 0.656 / 0.569 s | 0.745 / 0.708 s | 0.895 / 0.747 s |

Reused emission improves 13–18%, with a smaller and variable improvement in
dense emission (the backward solver is shared). Subtracting dense medians
from reused medians gives 111 to 70 ms at Clang -O2, 648 to 251 ms at Clang
-O0, and 111 to 48 ms at GCC -O2. These differences are descriptive, not
isolated phase timings or confidence intervals. The combined-reuse premium
also falls; the Clang -O2 8 ms residual is too small to treat as a precise
estimate. Process peak RSS medians remain within 1.2% of baseline. Packed
rows retained for reuse also include must bits; they are function-local,
not an assertion that the analysis itself uses less memory. No change to
runtime semantics or default policy. New-graph native stack measurements and
Windows validation remain outstanding.

## Final slot reuse promotion assessment (optimized analysis)

December 6, 2026, current compiler graph at `be98ae1`. The same promotion
runner was repeated after the slot-analysis optimization, with three serial
rounds, alternating order, across Clang 17/GCC 14.2 at -O0/-O2. Both reference
outputs were generated by the current reused host; the dense reference hash
matches the committed bootstrap. All eight strict C11 builds, all 48 timed
translations and all eight stack-watermark translations reproduce the matching
reference C byte for byte. [Raw measurements](slot-promotion-final-linux-clang17-gcc14.json)
include source hashes, toolchain flags and individual samples.

| Toolchain | Dense host → dense | Dense host → reuse | Reused host → dense | Reused host → reuse |
| --- | ---: | ---: | ---: | ---: |
| Clang -O0 | 2.536 s | 2.823 s | 2.406 s | 2.742 s |
| Clang -O2 | 0.530 s | 0.511 s | 0.483 s | 0.522 s |
| GCC -O0 | 1.815 s | 2.035 s | 1.801 s | 2.054 s |
| GCC -O2 | 0.512 s | 0.571 s | 0.552 s | 0.544 s |

Unoptimized output-policy premiums are 11–14%; optimized runs are noisy
(the individual samples include apparent reversals). Do not infer a reuse
speedup from those reversals. These medians are descriptive, not confidence
intervals. The former 23–34% same-policy penalty is no longer observed.

| Toolchain | Dense touched bytes | Reused touched bytes | Reduction |
| --- | ---: | ---: | ---: |
| Clang -O0 | 2,751,656 | 1,340,103 | 51.3% |
| Clang -O2 | 1,299,016 | 38,456 | 97.0% |
| GCC -O0 | 1,687,832 | 276,312 | 83.6% |
| GCC -O2 | 1,421,440 | 48,992 | 96.6% |

One painted-stack sample per build; stack-write extent is not a formal stack
bound. All eight builds reproduce their fixed points at 4096 KiB; optimized
reused Clang and both reused GCC builds also pass at 512 and 1024 KiB. The
other five builds get SIGSEGV at both smaller limits. The largest reported
frames remain the same size as in the previous promotion run. All four focused
Clang scripts (loan audit, occupancy, slots and tooling) pass with the current
reused host. Previous full-suite and MSan results apply to the unchanged compiler
and runtime source graph. The Linux performance/correctness evidence supports
promotion, but it does not satisfy the existing native Windows gate.

### Native Windows gate

The promotion runner now supports `--stack-limit-kib` on Windows. The ordinary
compiler and runtime are compiled once per host configuration and relinked with
explicit PE stack reserves (multiples of 64 KiB). The actual reservation in each
PE32/PE32+ image is checked, and each successful translation must reproduce its
reference bytes. Only `STATUS_STACK_OVERFLOW` (0xc00000fd) is accepted as a stack
failure; other exits or timeouts fail the run. The report distinguishes PE
reservations from Linux stack limits and watermarks. The normal 16 MiB linker
reservation remains unchanged. This tooling does not measure Windows stack writes
or committed stack pages.

Run from the root on native Windows with a supported C11 GCC (MinGW) or Clang
(GNU or MSVC target) and its linker installed, using one or both available
`--cc` values. For example, with MinGW GCC in PowerShell:

```powershell
python tools/build_compiler.py --cc gcc --output .build/sirius.exe
python tools/benchmark_rewrite_slot_promotion.py --compiler .build/sirius.exe --cc gcc --repeats 3 --stack-limit-kib 512 --stack-limit-kib 1024 --stack-limit-kib 4096 --json .build/promotion-windows.json
& .build/sirius.exe --compile-modules-reuse-slots src main .build/reused.c
gcc -std=c11 -O2 -I runtime .build/reused.c runtime/sirius_rewrite_runtime.c '-Wl,--stack,16777216' -lm -o .build/reused.exe
python tools/test_all.py --cc gcc --compiler .build/reused.exe
```

The Python PE parser, linker flag selection, signed/unsigned overflow statuses,
wrong reserve and mismatched output rejection have host-independent regression
coverage. The parser additionally read real 32- and 64-bit PE images cross-linked
by Clang/LLD with a 512 KiB reserve on Linux. No native Windows run was performed;
that remains necessary. Do not equate cross-linking a minimal PE executable with
compiling or executing Sirius on Windows.

Once the native gate passes, promotion should retain an explicit dense layout
option for both single-file and module compilation. Currently `--slot-audit`
requires dense early-drop emission; its reference CLI and the differential tests
and benchmarks rely on the current default. Separate explicit dense/reused policy
selection from the new ordinary default, update driver/override recognition,
regenerate the committed bootstrap, and rerun fixed points, audits and the suite.
Do not implicitly promote combined cleanup. No policy change in this assessment.
