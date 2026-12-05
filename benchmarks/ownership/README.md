# Native ownership accumulation baseline

This measures the **rewrite-emitted native program**, not the original compiler,
R1 compilation time, or self-compilation. The fixtures are Sirius functions;
the runner appends a `main` that supplies the requested size and prints the
checksum. No MIR ownership policy or runtime layout is changed by profiling.

From the repository root:

```sh
python tools/benchmark_rewrite_ownership.py --json .build/ownership-current.json
# Historical conservative-pass check (expected to fail after direct transfers):
python tools/benchmark_rewrite_ownership.py --ownership conservative --expect-counters benchmarks/ownership/baseline-linux-clang17.json
# Linux, with separate whole-process peak RSS measurements:
python tools/benchmark_rewrite_ownership.py --rss --json .build/ownership-current.json
# A faster correctness/instrumentation check (also in the rewrite test suite):
python tests/test_rewrite_ownership_profile.py
# Larger scalar arrays, where native runtime dominates startup more clearly:
python tools/benchmark_rewrite_ownership.py --cases array_i64 array_shared --sizes 8192 16384 32768
```

Ownership modes: default (last-use drops and call transfers), `--ownership
conservative` (verified elaboration only), and `--ownership scope-drops`
(experimental lexical cleanup). Reports record the selected policy. Older
measurements below use "normal" for the then-default conservative mode.

Defaults: sizes 512, 1024, 2048; C11 `-O2` with strict warnings; one untimed
warmup and five timed native processes per case/size; two separate profiled
runs; one separate ARC-audited run per case at size 16. Use `--sizes`, `--cases`,
`--repeats`, `--optimization`, `--cc` and `--audit-size` to control these.
`--compiler path/to/rewrite` uses an existing rewrite compiler; otherwise the
runner builds/caches R1 with the checked-in original C seed. Use the same
C toolchain, optimization level, sizes, fixtures and machine when comparing
changes. Compilation is outside the timing; each sample includes process
startup, accumulation, content validation, output and final cleanup. Avoid
running other CPU-intensive tasks during timing. `--rss` requires GNU time on
Linux; its separate run records maximum process RSS in KiB, not heap-only
memory or total allocated bytes. Small-program times and RSS are noisy.

## Workloads

| Case | Accumulation | Sharing |
| --- | --- | --- |
| `array_i64` | Specialized scalar array append | No source-level snapshot |
| `array_record` | Generic array append of inline `(i64, string)` records | No snapshot |
| `dict_i64` | Distinct integer key/value inserts | No snapshot |
| `dict_record` | Distinct integer keys, inline managed record values | No snapshot |
| `array_shared` | Scalar array append | Old array used after every update |
| `dict_shared` | Distinct integer key/value inserts | Old dictionary used after every update |
| `aggregate` | Append inline managed records to an array field of a record | No snapshot |

Every fixture checks the final length and every ID/value; record cases also
check the string field. Shared cases check the old length and previous last
value after each append/insert. All print `n*(n-1)/2`, with negative checksums
on failure. A common string is intentionally reused in managed-record cases so
string retain/release costs are not obscured by per-item string construction.
The runtime control test additionally checks shared indexed replacement, unique
append/insert, unique dictionary overwrite and counter agreement with the
existing `S_DICT_PROFILE` instrumentation.

## Counter definitions

`SIRIUS_OWNERSHIP_PROFILE` emits one `S_OWNERSHIP_PROFILE` line at normal native
process exit. Compile the rewrite runtime with this macro; the runner uses a
separate instrumented executable. The regular timed build has no counters or
profile report. The optional profile counts operations on the active runtime
representations only (`i64`: specialized arrays; `array`: generic arrays;
`dict`: generic dictionaries; `string`: strings).

- `*_new`, `*_free`: managed allocation creations and final destruction,
  including CoW clones; resizing an existing object is not a new object.
- `*_retain`, `*_release`: actual non-null reference-credit changes (including
  those caused by copying/dropping fields of inline records).
- `*_clone`: shared-buffer CoW clones; `*_copied`: existing elements/entries
  copied by those clones, not the newly appended item, growth, ordinary reads,
  or recursive bytes of referenced buffers. A clone of an empty buffer counts.
- `*_grow`: array capacity-increasing reallocations or dictionary rehashes
  after initial allocation. Cloning a buffer itself is not growth.
- `alloc_calls`: malloc/calloc requests in the active array/string paths and
  shared `s_alloc` helper (including generic buffers, dictionary tables and
  entries, and any heap-backed temporary). `realloc_calls`: array growth
  realloc requests, whether or not the allocation moves. These are counts,
  not allocated bytes; exclude libc, audit bookkeeping, OS filesystem helpers
  and the unused legacy `S_Dict_i64_i64` API.

The runner rejects missing or duplicate fields, nonzero exits, incorrect
checksums, unexpected stderr, nondeterministic profile counts and aggregate
credit/lifetime imbalances (`new + retain = release`, `new = free`). This is
not a substitute for ARC shadow-credit checks or physical-root/edge auditing.
Counters do not track record/union wrapper ownership; records are inline and
only their managed fields contribute to these measurements.

## Recorded pre-MIR baseline

Raw samples, all counters, toolchain/host details, and SHA-256 identities of
runtime, compiler executable, fixture and emitted C are in
[`baseline-linux-clang17.json`](baseline-linux-clang17.json). Produced with
`--sizes 512 1024 2048 --repeats 5 --rss`, using seed-built R1 and Clang 17
on Linux x86-64 (Intel Xeon Platinum 8573C). These are observations, not timing thresholds.

All seven cases produce exactly `n` clones and `n*(n-1)/2` existing element or
entry copies. In particular:

| Size | Clones | Existing copies | `dict_i64` alloc calls |
| ---: | ---: | ---: | ---: |
| 512 | 512 | 130,816 | 132,361 |
| 1,024 | 1,024 | 523,776 | 526,858 |
| 2,048 | 2,048 | 2,096,128 | 2,102,283 |

At n=2,048, `array_i64` makes 2,049 allocation calls and zero growth reallocs;
`array_record` and `aggregate` make 4,099 allocation calls and 2,048 reallocs.
`array_record`, `dict_record` and `aggregate` each cause 2,112,513 string
retains, despite constructing just one string. The common quadratic copying
is the primary performance issue. The dictionary representation additionally
allocates per entry, magnifying the effect of cloning.

## Evaluation criteria for the next ownership work

1. Conservative explicit MIR elaboration should preserve checksums, ARC
   correctness and (absent intentional changes to lifetime policy) baseline
   counters. It is not expected to improve timings by itself.
2. Last-use moves/consuming operands and earlier drops should eliminate
   loop-induced CoW clones for the five unshared cases with the current
   representation, reducing copied-element/entry counts from quadratic to
   zero in those loops. Managed child retains/releases and allocation calls
   should become linear or better. Capacity growth should be amortized.
3. The shared cases must still preserve snapshots. With the current runtime,
   nonempty shared buffers require CoW copies; an improved representation may
   reduce physical copies but must not change observable behavior.
4. Compare actual median times and raw sample spreads under equal conditions;
   avoid claiming improvements from fewer allocation calls alone. Compare RSS
   separately, and run representative compiler workloads before extrapolating
   these microbenchmarks to self-compilation.

The first conservative MIR receiver elaboration (`Dup`, `ArrayAppendTake`,
`DictInsertTake`) was measured with the same compiler flags and fixtures at the
three baseline sizes. All 27 counters across all 21 configurations match exactly;
all seven separate ARC-audited runs pass. Generalizing `Dup` to typed copies
and adding strict `Move`/`Drop` also preserves all 567 counters. Conservative
`ReturnTake` elaboration with explicit frame cleanup preserves the same
counters and passes the seven separate ARC runs. No timing improvement is
claimed.
`--expect-counters` checks the runtime/header and fixture hashes and exact
counters for every measured row, rejecting missing or changed baselines. Omit
it when measuring intentional ownership/runtime changes.

## Direct accumulation transfers (December 3)

The raw and elaborated MIR dumps of the scalar-array fixture show the original
copy/temporary/update/copy chain reduced to a same-slot take. The binding
is slot 2 in both versions. Selected elaborated instructions:

```text
before:                    after:
dup 2 <- 1                 move 2 <- 1
dup 9 <- 2
dup 52 <- 9
append_take 11 <- 52       append_take 2 <- 2
dup 2 <- 11
dup 15 <- 2
length 16 <- 15            length 16 <- 2
```

The same shape holds for both dictionary fixtures and the record array. In
shared fixtures the snapshot copies remain, and the nested aggregate dump is
unchanged. To reproduce a focused raw/elaborated dump, copy `src/*.sirius` and
`tests/drivers/accumulation_ir.sirius` (as `dump.sirius`) into a temporary module
root, compile `dump` with `--compile-modules`, link the emitted C with the rewrite
runtime, and run it with the path to a fixture.

At n=2,048 (same runtime/header hashes and fixtures, with LF-normalized fixture
identities matching the historical baseline):

| Workload | Clones before → after | Copied before → after | Alloc calls before → after |
| --- | ---: | ---: | ---: |
| `array_i64` | 2,048 → 0 | 2,096,128 → 0 | 2,049 → 1 |
| `array_record` | 2,048 → 0 | 2,096,128 → 0 | 4,099 → 3 |
| `dict_i64` | 2,048 → 0 | 2,096,128 → 0 | 2,102,283 → 2,059 |
| `dict_record` | 2,048 → 0 | 2,096,128 → 0 | 2,102,284 → 2,060 |
| `array_shared` | 2,048 → 2,048 | 2,096,128 → 2,096,128 | 2,049 → 2,049 |
| `dict_shared` | 2,048 → 2,048 | 2,096,128 → 2,096,128 | 2,102,283 → 2,102,283 |
| `aggregate` | 2,048 → 2,048 | 2,096,128 → 2,096,128 | 4,099 → 4,099 |

All four unshared cases have zero receiver-buffer retains at all three sizes;
managed record workloads reduce string retains from 2,112,513 to 16,385 at
n=2,048. Shared receiver retains fall from 18,433 to 4,096 without changing
clone counts. All 27 nested aggregate counters match the baseline exactly.
Separate ARC runs and deterministic counter/checksum checks passed for all
seven workloads. The profile regression test now enforces these clone/copy
criteria at two small sizes. Buffer growth is not counted as CoW copying.
These are operation-count results, not a controlled native timing comparison.

## Fused record field transfers (December 3)

The next increment recognizes identical inline record paths and uses a fused
`FieldUpdateTake`, without retaining the parent or receiver. Fresh record
construction also releases dead child constructor credits and moves the
result into its binding. The aggregate workload now meets the zero-copy
criterion; the previous table records the preceding increment for comparison.

| Aggregate, n=2,048 | Before | After |
| --- | ---: | ---: |
| Array clones | 2,048 | 0 |
| Copied existing elements | 2,096,128 | 0 |
| Allocation calls | 4,099 | 3 |
| Reallocation calls | 2,048 | 10 |
| Array retains | 20,484 | 12,291 |
| String retains | 2,112,513 | 16,385 |

All three sizes have zero aggregate clones/copies; all 27 counters are
unchanged for the other 18 configurations. All seven audited small runs
pass. The regression test also exercises nested inline record paths with
scalar arrays, generic arrays and managed-key dictionaries; one real snapshot
forces exactly one clone of each buffer after 32 unique updates. Other field
reads still retain owned temporary values. This is operation-count evidence,
not a controlled timing comparison. Indexed aggregate transfers, broader
last-use drops, overwrite-heavy dictionary workloads and full compiler-process
performance remain separate extensions.

## Experimental backward liveness and early drops (December 3)

The opt-in pass runs after ownership elaboration, using the verifier's checked
instruction read/definition/consumption/edge descriptions. It computes
basic-block liveness to a least fixed point and scans each block backwards.
Only definitely available managed/aggregate values read or defined on an
ordinary fallthrough are eligible for early `Drop`, and only when not live
on a successor path. Explicit consuming instructions and explicit drops are
respected; duplicate operands are deduplicated. The transformed IR is checked
again. The default emitter retains full-frame exit cleanup in both modes;
there are no runtime flags or per-record reference counts. Lexical scope
tracking, edge splitting, persistent borrows and last-use moves are not part
of this experiment.

### Focused native results

Run `python tests/test_rewrite_early_drops.py` (optionally with
`SIRIUS_REWRITE_COMPILER` pointing to an existing rewrite compiler). The test
compiles both modes, executes with ARC audit and separately profiles them with
`SIRIUS_OWNERSHIP_PROFILE` and `SIRIUS_OWNERSHIP_PEAK`.

| Metric | Normal | Early drops |
| --- | ---: | ---: |
| Dead-alias loop + snapshot, i64 array clones | 129 | 1 |
| Dictionary clones | 130 | 1 |
| Existing array elements copied | 8,129 | 1 |
| Existing dictionary entries copied | 8,129 | 1 |
| Allocation requests | 8,674 | 160 |
| Peak logical buffers | 10 | 6 |
| Independent arrays, allocation count | 64 | 64 |
| Independent arrays, peak logical buffers | 64 | 1 |

The fixture combines 128 loop iterations and a separate real snapshot of each
container. The dictionary baseline also clones once during snapshot setup.
The retained one-entry clones preserve the live snapshots. Array and dictionary
retain counts are unchanged (289 and 260); releases fall with allocations.
The independent-array test has identical values and all 27 counters in both
modes, including zero clones, so its peak-count reduction is lifetime-only.
Peak buffers are the high-water mark of tracked `new - free` counts, not
physical memory bytes. Separate direct-IR coverage checks bit 63 across a loop
backedge, repeated operand deduplication, explicit consumption and jump target
remapping. Source cases cover branch-local/loop-local aggregates, early return,
`break`/`continue`, optional default and short-circuit paths, and invalid input.

### Same-source full-graph compiler comparison

Using Linux x86-64, Clang 17 strict C11, `-O0`, default 8 MiB stack, generate
both modes from the same updated compiler source graph. The tested normal
compiler was a native rewrite generation, not the old seed-built executable.

```sh
# R is a native rewrite compiler supporting the two modes.
"$R" --compile-modules src main normal.c
"$R" --compile-modules-early-drops src main early.c
for mode in normal early; do
  clang -std=c11 -O0 -Wall -Wextra -Werror -pedantic -Wno-unused-function \
    -I runtime "$mode.c" runtime/sirius_rewrite_runtime.c -lm -o "$mode"
done
# Interleave order to reduce drift; both executables emit normal C.
for modes in 'normal early' 'early normal' 'normal early'; do
  for mode in $modes; do
    /usr/bin/time -f "$mode %e %M" "./$mode" --compile-modules src main out.c
    cmp normal.c out.c || exit 1
  done
done
# Also check the experimental fixed point.
./early --compile-modules-early-drops src main next.c
cmp early.c next.c
```

| Run | Normal seconds | Early-drop seconds | Normal peak RSS (KiB) | Early-drop peak RSS (KiB) |
| --- | ---: | ---: | ---: | ---: |
| 1 | 8.69 | 9.55 | 44,532 | 25,288 |
| 2 | 8.72 | 9.44 | 44,856 | 25,276 |
| 3 | 9.16 | 9.86 | 44,876 | 25,388 |
| Median | 8.72 | 9.55 | 44,856 | 25,288 |

These runs overlapped some regression testing, so timings are indicative, not
isolated CPU measurements. Both generated executables reproduced identical
normal C. Normal C is 3,272,954 bytes; early-drop C is 3,993,100 bytes (+22%).
The normal executable also emitted the experimental graph in 10.87 s versus
8.85 s for normal emission (single runs, including extra analysis and verifier).
The early executable reproduced experimental C in 12.12 s. Both modes meet
native fixed-point checks; full compiler ARC audit and Windows/GCC comparisons
are still outstanding. RSS reduction is about 44%; median time increases about
10%. These are different metrics; fewer clones or shorter lifetimes do not
establish a throughput improvement. Keep this pass opt-in while reducing
analysis/emission costs and adding lexical/edge-specific scope handling.

## Experimental last-use transfers (December 3)

The opt-in pass now replaces `DupInit(dst, src)` followed by its planned
last-use `Drop(src)` with `MoveInit(dst, src)`, when `dst != src`. The
verified empty destination and dead source make this a direct transfer of the
same credit (or inline aggregate children). The drop of a dead destination,
when needed, remains. An explicit `Drop` in the input MIR is a read for
liveness and is not folded by this rule. Copies whose source is live on any
successor (including a loop backedge) are unchanged; so are full-frame entry
zeroing and exit cleanup. No change to source semantics, ownership
conventions, runtime representation or the default emitter policy.

The elaborated module is verified function by function, reusing each decoded
flow for backward liveness rather than decoding the module again. Raw and
transformed MIR still undergo independent verification. `drop_dead_values`
now rejects invalid input itself (including malformed signatures and occupied
initialization destinations).

### Focused retain/release measurements

`tests/drivers/last_use_transfers_ir.sirius`, exercised by
`tests/test_rewrite_early_drops.py`, checks six static `MoveInit` and five
remaining `DupInit` instructions. It includes a dead borrowed receiver and a
live snapshot for each container, a string copy live on one branch, a
loop-carried source, explicit `Drop`, dead source and destination, and a
last-use chain of inline record, nonzero union alternative and optional.
The normal and updated experimental variants pass native ARC audit, and their
stdout is identical. The previous early-drop version was measured with the
same raw typed fixture, building its driver against the previous `ir.sirius`
and `emit_c.sirius` with the new structural assertions removed; normal C was
byte-identical to current normal C.

| Metric | Normal | Previous early drops | Early drops + transfers |
| --- | ---: | ---: | ---: |
| i64 array retains | 2 | 2 | 1 |
| i64 array releases | 6 | 5 | 4 |
| i64 array clones | 2 | 1 | 1 |
| i64 array copied elements | 2 | 1 | 1 |
| Dictionary retains | 2 | 2 | 1 |
| Dictionary releases | 6 | 5 | 4 |
| Dictionary clones | 2 | 1 | 1 |
| Dictionary copied entries | 1 | 1 | 1 |
| String retains | 13 | 13 | 9 |
| String releases | 18 | 18 | 14 |
| Allocation requests | 21 | 18 | 18 |
| Reallocation requests | 0 | 1 | 1 |

Early drops already release the dead receiver before the consuming update;
the transfer saves the extra retain/release pair rather than eliminating an
additional clone. Snapshot values (array lengths and dictionary entry values)
are preserved. The independent 64-array workload still has identical ARC
counts and peak buffer count 64 -> 1; the 128-iteration dead-alias workload
still has one real snapshot clone per container.

### Same-source full-graph compiler comparison

Linux x86-64, Clang 17 strict C11 at `-O0`, default 8 MiB stack. Generate
`normal.c` and `old-early.c` for the *updated* compiler source graph with
`PREVIOUS` (the native compiler from the preceding early-drop revision),
then build normal C and use it to generate `new-early.c` from the same graph.
This distinguishes the execution effect of the generated transfer code from
changes to the compiler source graph itself.

```sh
"$PREVIOUS" --compile-modules src main normal.c
"$PREVIOUS" --compile-modules-early-drops src main old-early.c
clang -std=c11 -O0 -Wall -Wextra -Werror -pedantic -Wno-unused-function \
  -I runtime normal.c runtime/sirius_rewrite_runtime.c -lm -o normal
./normal --compile-modules-early-drops src main new-early.c
for mode in old-early new-early; do
  clang -std=c11 -O0 -Wall -Wextra -Werror -pedantic -Wno-unused-function \
    -I runtime "$mode.c" runtime/sirius_rewrite_runtime.c -lm -o "$mode"
done
for modes in 'normal old-early new-early' 'new-early old-early normal' 'normal old-early new-early'; do
  for mode in $modes; do
    /usr/bin/time -f "$mode %e %M" "./$mode" --compile-modules src main out.c
    cmp normal.c out.c || exit 1
  done
done
for mode in normal old-early new-early; do
  /usr/bin/time -f "$mode early-emission %e %M" "./$mode" --compile-modules-early-drops src main next.c
  cmp new-early.c next.c || exit 1
done
```

All timed runs reproduced the expected C; no regression tests were run
concurrently with these runs. Each executable contains the updated compiler
logic, so all three emit the new C when early emission is requested.

| Run | Normal s | Previous early s | New early s | Normal RSS KiB | Previous early RSS KiB | New early RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 9.16 | 9.24 | 8.93 | 46,284 | 25,348 | 24,752 |
| 2 | 9.31 | 9.43 | 9.19 | 46,332 | 25,244 | 24,756 |
| 3 | 9.03 | 9.40 | 8.81 | 46,412 | 25,356 | 24,756 |
| Median | 9.16 | 9.40 | 8.93 | 46,332 | 25,348 | 24,756 |

Normal C: 3,285,878 bytes; previous early C: 4,008,948 bytes; new early C:
3,877,293 bytes. Last-use transfers reduce generated C size by 3.3% relative
to previous early drops, and median normal-emission time by 5.0%. The new
mode is also about 2.5% faster than normal in this small sample, with about
47% lower RSS, but generates 18% more C. A single experimental-output run
using each executable took 11.13, 11.54 and 10.82 s respectively. The old
revision's native normal compiler emitted the updated graph with its old
early policy in 11.28 s; the updated native normal compiler's first new
experimental emission took 10.44 s. Those two single measurements involve
different compiler source graphs and do not isolate the cost of the shared
flow refactor. Keep experimental mode opt-in pending broader evidence.

### Full compiler ownership counters

Link the same `old-early.c` and `new-early.c` separately with
`-DSIRIUS_OWNERSHIP_PROFILE -DSIRIUS_OWNERSHIP_PEAK` and run the same normal
emission command. Both emit byte-identical normal C. Raw timing samples,
C hashes, all 27 counters and peak counts are in
[last-use-linux-clang17.json](last-use-linux-clang17.json).

| Retains by buffer kind | Previous early drops | New early drops | Reduction |
| --- | ---: | ---: | ---: |
| i64 arrays | 8,434,694 | 6,647,306 | 1,787,388 |
| Generic arrays | 102,180,072 | 79,782,093 | 22,397,979 |
| Dictionaries | 94,318,942 | 69,746,351 | 24,572,591 |
| Strings | 22,581,835 | 16,005,976 | 6,575,859 |
| Total | 227,515,543 | 172,181,726 | 55,333,817 |

Releases fall by exactly the same per-kind counts; all other profile counters
are unchanged, including 10,119,580 allocation requests and peak logical
live buffers (37,211). This isolates a reduction of 24.3% in retain traffic
with the same number of clones and copied elements/entries. The full compiler
profile is balanced at normal exit, but does not replace compiler-wide ARC
root/edge auditing. Both normal and early-drop fixed points and the focused
native/ARC, accumulation and nested-field tests passed; the new regression
also passes using the original seed-built rewrite compiler. The complete
rewrite suite, optimized C and cross-platform runs remain outstanding.

## Experimental edge drops (December 3)

The preceding pass only dropped values after a just-read or just-defined
ordinary fallthrough. The new pass uses successor-specific live-in sets at
branching terminals. The union of successor live-in sets (live-out), plus
terminal operands and results, identifies values which might otherwise be
retained across the branch. Intersect with owned slots, exclude consumed
inputs and subtract the actual successor's live-in. For a live-out slot, a
path to a verified read without an intervening definition/consume proves
availability at the branch; the transformed verifier still independently
checks each new `Drop`. Optional defaults define their destination on both
edges (zero value on absence), so both edges can use the same flow rule.
Fallthrough cleanup is inline; a taken edge with cleanup targets a private
appended `Drop`/`Jump` block. Other predecessors still target the remapped
original successor. Unused owned parameters are dropped once in an entry
prologue that backedges to original instruction zero skip.

This is not lexical scope tracking; values without a proven last read,
definition or branch death still use conservative overwrite/exit cleanup.
No runtime changes or reference-counted aggregate wrappers are needed.

### Focused comparison

Use `tests/drivers/edge_drops.sirius`, emitting normal C, the previous
revision's `--early-drops` C and the current `--early-drops` C. Compile each
with the same runtime and `-DSIRIUS_OWNERSHIP_PROFILE -DSIRIUS_OWNERSHIP_PEAK`.
The normal and new variants also pass native ARC auditing in
`python tests/test_rewrite_early_drops.py`.

| Counter | Normal | Previous early drops | New early drops |
| --- | ---: | ---: | ---: |
| Allocation requests | 26 | 22 | 15 |
| Reallocation requests | 0 | 0 | 3 |
| i64 array retains | 24 | 13 | 13 |
| i64 array clones | 4 | 4 | 1 |
| i64 copied elements | 4 | 4 | 1 |
| Dictionary retains | 8 | 2 | 2 |
| Dictionary clones | 3 | 1 | 0 |
| Dictionary copied entries | 1 | 1 | 0 |
| Peak live buffers | 3 | 3 | 2 |

Both branch directions and optional default paths are exercised. The final
array clone preserves the real snapshot on the absent-optional path. The
three additional reallocations are array capacity growth after avoiding
clones; the reduction in allocation requests must not be interpreted alone.
The existing 128-iteration fixture still has exactly one clone of each
container (live snapshots); peak buffers fall from six to four relative to
the preceding early-drop experiment. The separate 64-array fixture still
has 64 -> 1 peak buffers with unchanged allocation and ARC counters. The
typed MIR regression asserts exact entry, loop-exit and backedge targets,
including a backedge to original instruction zero. A separate boolean
short-circuit fixture removes two of two array clones while preserving
both lazy-evaluation paths; peak live buffers fall from two to one.

### Same-source full-graph comparison

Linux x86-64, Clang 17 strict C11 at `-O0`, default 8 MiB stack. Generate
all three C files for the updated source graph. The native normal compiler
of the preceding last-use-transfer revision is `PREVIOUS`:

```sh
"$PREVIOUS" --compile-modules src main normal.c
"$PREVIOUS" --compile-modules-early-drops src main previous.c
clang -std=c11 -O0 -Wall -Wextra -Werror -pedantic -Wno-unused-function \
  -I runtime normal.c runtime/sirius_rewrite_runtime.c -lm -o normal
./normal --compile-modules-early-drops src main early.c
for mode in previous early; do
  clang -std=c11 -O0 -Wall -Wextra -Werror -pedantic -Wno-unused-function \
    -I runtime "$mode.c" runtime/sirius_rewrite_runtime.c -lm -o "$mode"
done
for modes in 'normal previous early' 'early previous normal' 'previous normal early'; do
  for mode in $modes; do
    /usr/bin/time -f "$mode %e %M" "./$mode" --compile-modules src main out.c
    cmp normal.c out.c || exit 1
  done
done
/usr/bin/time -f 'experimental-emission %e %M' ./normal \
  --compile-modules-early-drops src main next.c
cmp early.c next.c
```

All binaries contain the updated compiler logic. The timed normal-emission
workload distinguishes the execution effect of generated edge drops from
changes to that source graph; it does not isolate the cost of the new pass.
| Run | Normal s | Previous early s | New early s | Normal RSS KiB | Previous early RSS KiB | New early RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8.93 | 8.96 | 9.12 | 46,456 | 24,828 | 24,588 |
| 2 | 8.87 | 8.74 | 8.98 | 46,780 | 24,652 | 24,588 |
| 3 | 9.10 | 8.78 | 9.11 | 46,680 | 24,780 | 24,660 |
| Median | 8.93 | 8.78 | 9.11 | 46,680 | 24,780 | 24,588 |

Normal C: 3,304,369 bytes; previous early C: 3,898,697 bytes; new early
C: 4,082,881 bytes (+4.7% relative to previous early). Median elapsed time
increases 3.8% relative to previous early, and median RSS falls 0.8%. No
other tests or profiles ran concurrently with the timing samples. A single
new experimental-emission run on the normal binary takes 11.20 s; this
is not an isolated measurement of the incremental analysis cost. No
compiler throughput improvement is demonstrated. Retain the opt-in pass
for its focused CoW benefit and edge-drop infrastructure; do not activate
it by default. Investigate cheaper analysis/emission before changing that
policy.

### Full compiler ownership counters

The previous and new early C binaries were also linked with
`-DSIRIUS_OWNERSHIP_PROFILE -DSIRIUS_OWNERSHIP_PEAK` and executed on the
same normal-emission workload. Both reproduced the normal C byte for byte.

| Counter | Previous early drops | New early drops |
| --- | ---: | ---: |
| Allocation requests | 10,228,617 | 10,228,355 |
| Reallocation requests | 189,841 | 189,731 |
| Generic array clones | 51,908 | 51,777 |
| Generic array copied elements | 228,362,035 | 228,358,363 |
| String retains | 16,120,823 | 16,117,134 |
| Peak live buffers | 37,255 | 37,253 |

All i64-array and dictionary counters are identical. String releases fall
by the same 3,689 as string retains. Array retains are unchanged; fewer
clones reduce array allocation and release counts. All buffer kinds balance
at normal exit. See [raw data](edge-drops-linux-clang17.json) for all 27
counters, individual timings and C hashes. These relatively small full-graph
improvements do not offset the measured time and code-size costs. Normal
and early fixed points pass, along with focused native/ARC ownership,
accumulation and optional regressions. Compiler-wide ARC root/edge auditing,
optimized builds, the complete rewrite suite and other platforms remain
outstanding.


## Experimental lexical scope drops (December 3)

Reproduce focused tests from the project root with
`python tests/test_rewrite_lexical.py`. This compares normal,
scope-drop and last-use native emission with ARC audit and ownership profiles.
The scope-drop pass is independent of last-use analysis; it clears managed
logical slots on edges crossing their lexical lifetime boundary.

| Focused measurement | Normal | Scope drops |
| --- | ---: | ---: |
| Array clones (branch/loop/match/return fixture) | 4 | 1 |
| Dictionary clones (same fixture) | 3 | 0 |
| Peak live buffers (same fixture) | 13 | 10 |
| Peak live buffers (64 independent blocks) | 64 | 1 |

The remaining array clone protects a live snapshot. All ownership counters
are unchanged in the independent-block test; the peak change reflects
shorter lifetimes, not fewer allocations. Native results and ARC balance
match in all three modes. Exact edge plans, metadata validation and invalid
escaped bindings are tested independently.

Three interleaved Linux/Clang 17 runs of normal emission of the same updated
rewrite source graph, using native compilers built from the original upload,
the metadata implementation, and the metadata implementation with scope-drop
emission for the compiler itself (all produce identical normal C):

| Run | Baseline s | Metadata s | Scope-built s | Baseline RSS KiB | Metadata RSS KiB | Scope-built RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 10.17 | 12.34 | 13.34 | 48,456 | 59,628 | 34,624 |
| 2 | 10.26 | 12.46 | 13.79 | 48,444 | 59,060 | 34,560 |
| 3 | 11.73 | 12.72 | 14.32 | 48,032 | 59,616 | 34,616 |
| Median | 10.26 | 12.46 | 13.79 | 48,444 | 59,616 | 34,616 |

Other regression tests ran concurrently, so timing estimates are indicative,
not isolated benchmarks. Metadata increases normal-emission time and RSS;
using scope drops in the compiler reduces RSS but increases time further.
Hoisting metadata field reads did not show a measurable timing benefit in a
single comparison and was reverted. Keep cleanup opt-in and prioritize
cheaper metadata and eliminating redundant conditional clears before slot
reuse. Normal, early-drop and scope-drop C each reached a byte-identical
native fixed point at the default Linux 8 MiB stack limit. This does not
establish portability or complete compiler-wide ownership coverage.

The broader rewrite group was stopped after twelve suites passed and the
frontend suite failed on a stale numeric type-ID assertion (expected 6,
actual 7). The original uploaded compiler reproduces that mismatch. The
full suite was not completed; the unrelated assertion is left unchanged.


## Trivial generic array elements (December 3)

The emitter now omits copy/drop callbacks for recursively reference-free
array elements (including nested records, optionals, enums and unions).
The runtime copies these buffers with one `memcpy`; managed elements retain
per-element callbacks. MIR ownership classification remains unchanged.

Two Clang `-O0` builds of the same updated compiler source, linked against
the same updated runtime, compiled that source graph into identical C.
The first build was emitted by the preceding compiler (old callbacks), the
second by the updated compiler (trivial-element specialization). Interleaved
order: control, specialized, specialized, control.

| Run | Control s | Specialized s | Control RSS KiB | Specialized RSS KiB |
| --- | ---: | ---: | ---: | ---: |
| 1 | 13.25 | 7.82 | 58,200 | 58,260 |
| 2 | 12.66 | 7.56 | 58,188 | 58,136 |
| Median | 12.955 | 7.69 | 58,194 | 58,198 |

Elapsed time fell by 40.6% (1.68x speedup); peak RSS was essentially unchanged.
This changes the cost of copying, not clone counts. Consuming parameter
conventions are still needed to address quadratic AST accumulation.
Reproduce focused correctness checks with
`python tests/test_rewrite_trivial_arrays.py`; the six fixtures cover
all three ownership modes under native ARC auditing. The normal compiler
also reaches a byte-identical C fixed point.


## Single last-use direct-call transfer (December 3)

The internal C ABI now supplies owned parameters, retaining ordinary call
arguments at the caller. The experimental early-drop pass can transfer one
managed argument that is dead after the call, occurs exactly once, and is
distinct from the result slot. No record wrapper or runtime ownership flag
is introduced.

Matched Clang `-O0` compiler builds from the same updated Sirius sources,
using the same `SIRIUS_OWNERSHIP_PROFILE` runtime. The control was emitted
by the previous compiler with `--compile-modules-early-drops`; the new
compiler uses the same mode with `CallTake` enabled. Both compile the same
source graph in normal mode and produce byte-identical C.

| Metric | Control | CallTake |
| --- | ---: | ---: |
| Generic array clones | 60,937 | 21,416 |
| Generic array elements copied | 251,865,808 | 74,661,845 |
| Generic array retains | 94,776,717 | 69,750,313 |
| Dictionary retains | 76,580,550 | 45,354,716 |
| String retains | 17,837,818 | 14,480,431 |
| Median elapsed (two interleaved runs) | 7.63 s | 6.45 s |
| Median peak RSS | 27,306 KiB | 25,758 KiB |

Individual times (control, new, new, control): 7.67, 6.51, 6.39, 7.59 s.
These are instrumented whole-compiler timings; the internal C ABI and
associated emitter changes are also part of the comparison. The remaining
generic-array clones have not been attributed to individual types in this
run.

`tests/test_rewrite_call_take.py` exercises record-state accumulation,
recursive calls, repeated arguments, snapshot preservation and invalid MIR.
The fixture clones 133 times (8,911 copied elements) with the previous
early-drop compiler, and once (129 copied elements) after the change. The
remaining clone preserves the explicit live snapshot. Normal and early-drop
self-compilation reached separate byte-identical C fixed points.


## Multiple last-use direct-call transfers (December 3)

`CallTake` now lists every distinct transferred slot. Decoded flows likewise
track all consumed slots, including conditional initialization joins; empty
consumption lists are shared within the function rather than allocated per
instruction. No calling-convention or runtime ABI change is required.

The `multi_take.sirius` fixture passes two growing arrays through a direct
call 128 times, then intentionally preserves a snapshot of the second array.
Normal, single-transfer early-drop, and multi-transfer early-drop builds
produce identical output. Native ARC auditing covers normal and multi-transfer
modes; `test_rewrite_call_take.py` asserts exact counters for both.

| Metric | Normal | Single transfer | Multiple transfers |
| --- | ---: | ---: | ---: |
| i64 array clones | 258 | 129 | 1 |
| Existing i64 elements copied | 16,770 | 8,385 | 129 |
| i64 array retains | 2,838 | 904 | 775 |
| Allocation calls | 260 | 131 | 3 |

The remaining clone is needed by the intentionally live snapshot.

For self-compilation, build the previous compiler and updated compiler, and
use each to emit early-drop C for the **same updated rewrite source graph**.
Build both generated C files with Clang `-O0` and the same rewrite runtime
(`-DSIRIUS_OWNERSHIP_PROFILE`). Run each executable with `--compile-modules
src main output.c` (normal emission). Output C matches byte-for-byte.

| Metric | Single transfer | Multiple transfers |
| --- | ---: | ---: |
| Allocation calls | 10,969,263 | 4,784,175 |
| Dictionary clones | 10,283 | 2,318 |
| Dictionary entries copied | 6,331,427 | 162,275 |
| Generic array clones | 21,512 | 21,509 |
| Generic array elements copied | 75,569,650 | 75,569,263 |
| Median elapsed (two interleaved runs) | 6.44 s | 6.09 s |
| Median peak RSS | 25,202 KiB | 25,088 KiB |

Individual times (single, multiple, multiple, single): 6.46, 6.03, 6.15,
6.42 s. Other correctness tests were running concurrently, so timing is
indicative; deterministic ownership counters are stronger evidence. The
major benefit is removing dictionary clones, not the remaining AST copying.
These measurements describe the transitional dictionary implementation.
The shared empty consumption list avoids per-instruction empty-array
allocations, but extra ownership metadata still exists; this matched test
isolates the effect of multi-argument transfer, not metadata overhead relative
to the previous compiler source. Normal and early-drop compilers reach
separate byte-identical fixed points.


## Inferred borrows (December 3)

The default pipeline now infers managed direct-call parameter conventions and
stable loans before last-use drops/transfers (initially basic-block-local). A borrow's
immediate owner is recorded in typed MIR, and its transitive owner chain is
live at every use. The conservative and scope-drop modes remain unborrowed.

`tests/drivers/borrows.sirius` exercises recursive readers, nested record
projections, consuming forwarding, owned field returns and live snapshots.
`tests/test_rewrite_borrows.py` compares native output and ARC-audited runs in
default and conservative modes, then checks explicit MIR and malformed loans.
Native counters compare the previous default compiler (built from the original
source graph) with the updated default on that same fixture:

| Metric | Previous default | Inferred borrows |
| --- | ---: | ---: |
| i64 array retains | 339 | 5 |
| i64 array releases | 343 | 9 |
| String retains | 333 | 4 |
| String releases | 334 | 5 |
| i64 array clones | 3 | 3 |
| Existing i64 elements copied | 7 | 7 |
| Allocation calls | 5 | 5 |
| Peak live buffers | 3 | 3 |

Conservative mode performs 1,009 array retains and 1,000 string retains.
Run `python tests/test_rewrite_borrows.py` to reproduce the differential
checks, or set `SIRIUS_REWRITE_COMPILER` to an already built rewrite compiler.
For the previous-default comparison, build the preceding compiler revision and
emit the identical fixture using its default CLI; build generated C with the
same rewrite runtime and `SIRIUS_OWNERSHIP_PROFILE`, `SIRIUS_OWNERSHIP_PEAK`.
The counters measure ARC traffic, not a whole-compiler elapsed-time gain.

The updated emitter reaches byte-identical native self-compilation C
(4,167,511 bytes; SHA-256
`120e37c0fd610c537d0d026a865b67374363eb4e0b7eec689c66d8e7b62a5ef1`).
The final source was rebuilt via the previous rewrite executable; the
legacy bootstrap C remains unchanged. Full seed-to-final, whole-compiler ARC
and Windows validation are not established by this measurement.

### Cross-block loans

`tests/drivers/borrows_cfg.sirius` exercises nested aliases used inside loops,
mutations confined to a sibling path, mutations reaching a join, refreshed
loop-local projections and snapshots that survive mutations on a backedge.
`tests/drivers/borrows_cfg_ir.sirius` additionally checks non-topological
instruction order, transitive dependencies, and a lexical exit/reentry path.
The preceding block-local compiler and the new cross-block compiler emitted
this identical source; both outputs passed the native ARC audit.

| Metric | Conservative | Block-local default | Cross-block default |
| --- | ---: | ---: | ---: |
| i64 array retains | 638 | 87 | 17 |
| String retains | 1640 | 78 | 17 |
| i64 array releases | — | 96 | 26 |
| String releases | — | 85 | 24 |
| i64 array clones | — | 2 | 2 |
| Existing i64 elements copied | — | 4 | 4 |
| Allocation calls | — | 16 | 16 |
| Peak live buffers | — | 3 | 3 |

A dash denotes a counter not recorded in this comparison. The same test
command checks outputs, audited execution and the improved retain counts.
Cross-block inference reaches a byte-identical native fixed point (4,167,801
bytes; SHA-256
`2b912fe9d6ac6ba5596fede797fd5ae6373a0a1d88af2062d98b78549e4cb516`).
The proof is conservative for nested loans: removing a failed candidate
can make another candidate safe, but the pass does not retry rejected loans.

### Selective loan stability facts

After identity and field-path canonicalization, final loans have direct owner
edges. Rather than caching these roots again, collect read and definition
histories only for local loan candidates and change histories only for their
immediate owners. During inference, expand descendant reads through proposed
local loans, but not into owned roots or caller-owned parameters. Parameter-only
borrow maps skip local stability analysis; the decoder still validates all
borrowed parameter uses. The same CFG and lexical stability checks apply.

Matched native Clang 17 `-O0` compiler translations of the preceding
field-path compiler source graph (three alternating runs, seconds):

| Run | Before | Selective facts |
| --- | ---: | ---: |
| 1 | 7.419 | 6.596 |
| 2 | 6.631 | 6.352 |
| 3 | 6.990 | 6.539 |
| Median | 6.990 | 6.539 |

All six outputs were identical (4,242,209 bytes, SHA-256
`be057f90fb1b15ec4cd8ffb0039ee944afb793fdeb1d9a1b5a914b8da08b9667`).
The median elapsed time decreased by 6.5%; the sample is small.

To reproduce, build the preceding revision and this revision as native rewrite
compilers with the same C compiler and flags; run each with
`--compile-modules <preceding-rewrite-src> main <output.c>` on the same
unchanged source graph. Alternate the execution order. To measure compiler-side
allocation and ARC counters rather than generated-program counters, link each
compiler's generated C against the same rewrite runtime with
`SIRIUS_OWNERSHIP_PROFILE` and `SIRIUS_OWNERSHIP_PEAK` defined.

| Compiler runtime counter | Before | Selective facts |
| --- | ---: | ---: |
| Allocation calls | 8,186,919 | 7,854,164 |
| i64 array retains | 51,075,179 | 17,065,557 |
| i64 array clones | 839,615 | 570,573 |
| Existing i64 elements copied | 23,087,995 | 14,249,621 |
| Generic array clones | 39,471 | 25,967 |
| Existing generic array elements copied | 148,609,726 | 115,076,094 |
| Peak live buffers | 161,042 | 160,924 |

These are whole-compiler counters for a separate profiled translation of the
same graph, not direct measurements of the isolated pass. All tracked buffers
were freed in both runs. The profiled translations also emitted identical C.
The updated native compiler reaches a 4,251,300-byte fixed point (SHA-256
`6cf71ef54820e281c1d9a48ffe729d96d0c1f5254ee10fdf4e1d10e23063a7ee`).


## Inline aggregate transfers (December 4)

`test_rewrite_aggregate_take.py` checks all seven consuming aggregate MIR
instructions, mixed/repeated operands, invalid ownership credits, grouped
union extraction, and explicit fresh-constructor drops (including a negative
case with another predecessor). Both ordinary and reuse C layouts pass ARC
auditing. In the typed MIR workload, conservative versus last-use emission
reduces string retains from 29 to 4 and releases from 40 to 15, with 11
allocations and frees in each mode. A source workload constructing a nested
record from fresh scalar/generic arrays and a dictionary reduces each of
those three buffer retain counts from 9 (conservative), or 2 (previous default),
to 0 (new default); one allocation/free each and zero clones in all cases.
The earlier last-use regression's string retain count falls from 7 to 2
(previous default versus new default).

Matched compiler workload: the previous and new default compilers emit the
**same updated compiler source graph**. Compile the two emitted C files with
Clang C11 `-O0` and `SIRIUS_OWNERSHIP_PROFILE`, then use each resulting
executable to compile that same graph. Their output is byte-identical.

| Metric | Previous emission | Aggregate transfers |
|---|---:|---:|
| i64 retains | 17,837,423 | 16,929,871 |
| Generic array retains | 17,773,811 | 17,126,904 |
| Dictionary retains | 1,036,910 | 742,460 |
| String retains | 8,378,036 | 8,199,301 |
| Allocation calls | 8,146,779 | 8,146,779 |
| i64 clones | 601,552 | 601,552 |
| Generic array clones | 27,480 | 27,480 |
| Dictionary clones | 2,608 | 2,608 |
| C bytes | 3,609,827 | 3,587,010 |

All copied-element, allocation and free counters match, and each reduction in
retains is matched by a reduction in releases. This measures emitted-code
ownership traffic, not the translation cost of adding the pass to the old
compiler sources. No timing improvement is claimed. Native self-compilation
reaches a byte-identical fixed point (3,587,010 bytes; SHA-256
`ee4ab21af4f6e57d690587ef8003aa539f3b44d924071c9227c3755e925d54dc`).
Accumulation tests preserve zero clones for unshared buffers and exact
clone/copied counts for intentional snapshots.


## Collection element transfers (December 4)

`test_rewrite_collection_take.py` verifies `ArrayAppendItemTake` and
`DictInsertEntriesTake`, independent and repeated operands, use-after-consume,
loans, unique and shared overwrites, snapshots, growth and nested managed
children. The source fixture passes native ARC checks in conservative,
default and physical-reuse modes. On the same fixture the previous default
and the new default produce the following counters (the conservative mode is
also tested, but includes unrelated ownership optimizations).

| Counter | Previous default | Collection transfers |
|---|---:|---:|
| String retains | 69 | 38 |
| String releases | 118 | 87 |
| i64 retains | 53 | 32 |
| i64 releases | 76 | 55 |
| Allocations | 108 | 108 |
| Array / i64 / dictionary clones | 1 each | 1 each |
| Copied elements/entries (array / i64 / dictionary) | 8 / 1 / 8 | 8 / 1 / 8 |

All new/free counters balance. The native compiler workload uses the same
updated source graph, emitted by the previous and current default compiler,
then builds both outputs using strict Clang C11 `-O0` and
`SIRIUS_OWNERSHIP_PROFILE` with the same runtime. Both profiled compiler
executables generate identical output C for that graph.

| Counter | Previous emission | Collection transfers |
|---|---:|---:|
| i64 retains | 17,098,852 | 15,626,865 |
| Generic array retains | 17,522,874 | 17,516,382 |
| Dictionary retains | 749,685 | 749,629 |
| String retains | 8,442,598 | 8,099,650 |
| Allocation calls | 8,212,621 | 8,212,613 |
| i64 clones | 606,233 | 606,233 |
| Generic array clones | 27,754 | 27,754 |
| Dictionary clones | 2,631 | 2,631 |
| C bytes | 3,628,238 | 3,631,535 |

All tracked new/free and clone/copied-element counts are identical. The eight
fewer allocation calls are temporary-storage requests, not a change in tracked
buffer creation. A single profiled translation per variant measured 5.14 s
and 4.73 s respectively; this is not a repeated timing benchmark. Native R3
and R4 emit a byte-identical fixed point (3,631,535 bytes, SHA-256
`eb6246273b83cd0dbaae98525ee052fdd902d2d1a69403790f63d3d51fffd222`).


## Collection construction and update transfers (December 4)

`test_rewrite_collection_update_take.py` exercises `MakeArrayTake`,
`ArraySetItemTake` and `FieldUpdateEntriesTake` in MIR and source. Mixed literals
preserve repeated/live/borrowed operands. Unique and shared replacement,
negative indices, independently owned elements extracted from the receiver,
nested field append/insert, and equal-key overwrites preserve snapshots and
balance credits. Conservative, default and physical-reuse native modes pass
ARC checks. Default and reuse have identical counters.

Matched source fixture, previous default versus new default (strict Clang C11
`-O0`, same runtime and ownership counters):

| Counter | Previous | Updated |
|---|---:|---:|
| String retains | 48 | 33 |
| String releases | 80 | 65 |
| i64 retains | 43 | 31 |
| i64 releases | 55 | 43 |
| Allocation calls | 63 | 63 |
| Generic array / i64 / dictionary clones | 2 / 0 / 1 | 2 / 0 / 1 |
| Copied elements/entries (array / i64 / dictionary) | 5 / 0 / 1 | 5 / 0 / 1 |

All new/free counts match. The existing append/insert regression also drops
from 32 to 30 i64 retains (38 string retains unchanged) due to literal and
replacement transfers.

Matched compiler self-compilation uses the updated source graph emitted by
the preceding and updated compilers, compiled with strict Clang C11 `-O0`
and `SIRIUS_OWNERSHIP_PROFILE`, linking the same updated runtime. Both profiled
executables generate identical output C.

| Counter | Previous emission | Updated emission |
|---|---:|---:|
| i64 retains | 15,922,379 | 15,480,170 |
| Generic array retains | 18,263,730 | 18,262,765 |
| Dictionary retains | 762,618 | 762,586 |
| String retains | 8,460,155 | 8,411,466 |
| Total retains | 43,408,882 | 42,916,987 |
| Allocation calls | 8,354,899 | 8,354,891 |
| i64 clones | 616,318 | 616,318 |
| Generic array clones | 28,242 | 28,242 |
| Dictionary clones | 2,676 | 2,676 |
| C bytes | 3,701,668 | 3,700,748 |

491,895 retain/release pairs are eliminated (1.13%). All tracked buffer
creation/destruction and clone/copied-element counts are identical. A single
profiled run under concurrent test load measured 6.69 s / 6.90 s and RSS
38,964 / 39,020 KiB; these are not controlled timing or memory benchmarks.
No wall-clock or peak-memory improvement is claimed. Native R3/R4 reach
byte-identical C (3,700,748 bytes, SHA-256
`ef072212d38c30d73645edfa9596c2e5881d61a5c632e17aa1c508dce7456890`).


## Consuming indexed extraction (December 4)

`test_rewrite_collection_extract_take.py` checks consuming array/dictionary
reads and gets in MIR and source. These were originally separate `*Take`
opcodes; the current MIR uses a boolean `take_input` on the same instruction
as the ordinary read/get. It covers checked reads,
optional hits/misses, negative indices, live and borrowed receivers, loan
lifetimes, managed keys, shared snapshots, nested optionals and slot reuse.
Direct runtime tests assert callback counts when several elements (or a key
and value) share a child pointer. Unique destruction skips only the selected
value; shared lookup copies it before releasing the receiver credit.

Matched source fixture, preceding default vs updated default, with the same
updated runtime, strict Clang C11 `-O0` and ownership counters:

| Counter | Previous | Updated |
|---|---:|---:|
| String retains | 12 | 8 |
| String releases | 56 | 52 |
| i64 retains | 12 | 8 |
| i64 releases | 29 | 25 |
| Allocation requests | 90 | 90 |
| Clone / copied-element counts (all containers) | 0 / 0 | 0 / 0 |

All buffer new/free counts match (44 strings, 17 i64 arrays, 6 generic
arrays, 5 dictionaries). Default and reuse have identical counters. Earlier
collection insertion and update fixtures now require 25/33 and 28/30 i64/string
retains respectively, down from 30/38 and 31/33.

Matched compiler self-compilation on the updated graph, same final runtime:

| Counter | Previous emission | Updated emission |
|---|---:|---:|
| i64 retains | 15,653,690 | 15,653,690 |
| Generic array retains | 18,824,139 | 18,824,139 |
| Dictionary retains | 770,001 | 770,001 |
| String retains | 8,801,555 | 8,801,555 |
| Total retains | 44,049,385 | 44,049,385 |
| Allocation requests | 8,440,080 | 8,440,080 |
| C bytes | 3,741,771 | 3,741,956 |

All 27 ownership counters and the generated output C agree across both
profiled executables. The three static taking array reads in the compiler
produce no saved retains on this workload. The ordinary non-final buffer
release path remains unchanged; only final destruction considers the skipped
value. Timing was not controlled (concurrent seed builds); no execution-time
improvement is claimed. Native R3/R4 emit byte-identical C (3,741,956 bytes,
SHA-256 `b8d04c5b305eb9cd11a7e29a82933b5089e54a9d11afb53d8b196756c1575cc9`).

## Consuming record-field replacement (December 4)

`test_rewrite_field_take.py` checks `SetFieldTake` legality in typed MIR and
native execution in conservative, default and slot-reuse modes. The receiver
remains owned; the replacement's existing credit moves into the field. The
ordinary typed store helpers release the overwritten field before assignment;
the emitter clears the source. No runtime change is needed. Tests cover live
and borrowed RHS values, receiver and RHS loans, self-assignment, nested record
and indexed updates, optionals, unions, dictionaries, and loop-carried records.

Matched source fixture, preceding default vs updated default, with the same
runtime and strict Clang C11 `-O0` ownership profiling:

| Counter | Previous | Updated |
|---|---:|---:|
| String retains / releases | 43 / 80 | 31 / 68 |
| i64 retains / releases | 22 / 33 | 14 / 25 |
| Dictionary retains / releases | 8 / 10 | 7 / 9 |
| Generic array retains / releases | 1 / 3 | 1 / 3 |
| Total retains | 74 | 53 |
| Allocation requests | 58 | 58 |
| Generic array clone / copied elements | 1 / 2 | 1 / 2 |

All buffer new/free counts match (37 strings, 11 i64 arrays, 2 generic
arrays, 2 dictionaries). Default and slot reuse have identical counters.

Matched self-compilation on the updated source graph:

| Counter | Previous emission | Updated emission |
|---|---:|---:|
| i64 retains | 15,692,237 | 15,692,237 |
| Generic array retains | 18,964,461 | 18,954,424 |
| Dictionary retains | 771,707 | 771,707 |
| String retains | 8,900,161 | 8,900,161 |
| Total retains | 44,328,566 | 44,318,529 |
| Allocation requests | 8,458,882 | 8,458,882 |
| Generated compiler executable C bytes | 3,751,487 | 3,749,916 |

The 10,037 eliminated generic-array retain/release pairs represent 0.023%
of total retain traffic. All other ownership counters match. Both executables
emit the same final compiler C; native R3/R4 reach the byte-identical fixed
point (3,749,916 bytes, SHA-256
`9ebaa7b9bddbdd2f3c0ae037ccc479840b9eeabfd3be6671a5cd9406b66ae205`).
Single profiled translations under concurrent regression/seed builds took
7.52 s and 7.06 s; no timing improvement is claimed.

## Consuming optional defaults (December 4)

`OptionalDefaultTake` moves the payload of a dead owned optional on its present
edge and clears the optional on both edges. Fallback evaluation remains lazy.
If the absent edge still needs the source, the edge rewrite inserts
`MakeOptional(input, -1)` privately on that edge. Other predecessors jump to
the original successor rather than this restoration. Restoration is skipped
if the source has surviving loans; a borrowed source or one live on the
present edge keeps ordinary `OptionalDefault` semantics. No edge-dependent
verifier ownership state, runtime change or new allocation is required.

`test_rewrite_optional_default_take.py` checks direct MIR for both edge deaths,
restoration, an alternate predecessor bypassing restoration, live present-edge
sources, borrowed inputs, canonicalized identity loans and post-consumption
reads on either edge. The native source fixture checks lazy evaluation, managed
record payloads, nested optionals, a live snapshot and borrowed field reads.
Both dense and reused slots pass ARC auditing; source emission also passes
conservative and lexical scope-drop modes.

Matched source fixture, preceding default vs updated default, with the same
runtime and Clang C11 `-O0` ownership profiling:

| Counter | Previous | Updated |
|---|---:|---:|
| String retains / releases | 5 / 13 | 3 / 11 |
| i64 retains / releases | 3 / 6 | 2 / 5 |
| Total retains | 8 | 5 |
| Allocation requests | 11 | 11 |
| CoW clones | 0 | 0 |

All eight strings and three i64 arrays are freed. Default and slot reuse have
identical counters.

Matched self-compilation on the updated source graph:

| Counter | Previous emission | Updated emission |
|---|---:|---:|
| i64 retains | 15,890,789 | 15,889,609 |
| Generic array retains | 19,215,829 | 19,207,312 |
| Dictionary retains | 777,115 | 777,115 |
| String retains | 9,065,573 | 9,065,565 |
| Total retains | 44,949,306 | 44,939,601 |
| Allocation requests | 8,513,382 | 8,513,382 |
| Generated compiler executable C bytes | 3,776,560 | 3,774,690 |

The 9,705 eliminated retain/release pairs represent 0.022% of total retains.
All other ownership counters match. Both executables produce the same final
compiler C. Native R3/R4 reach a byte-identical fixed point (3,774,690 bytes,
SHA-256 `929b6edc2d182c825837e2ff9de4f0cfb6c39919866e3ebbce9639dd1ab932d6`).
No timing improvement is claimed.

## Consuming structural rewraps (December 4)

`RewrapValueTake` consumes a distinct last-use owned source, using the existing
verifier and borrow-aware liveness facts. Inline record injection and optional
rewrapping transfer payload ownership. For arrays and dictionaries the generated
helper builds destination storage as before; each source buffer can move its
entries only if uniquely owned. Otherwise it copies and releases only the
consumed receiver credit. Dictionary keys move with unique entries. Once every
entry has moved, the old unique storage is freed without invoking child drops.
The operation is private to the helper; no partially moved value is visible
at a MIR instruction boundary. Both consuming and non-consuming conversions
use taking append/insert for the newly owned converted elements.

`test_rewrite_rewrap_take.py` covers explicit MIR consumption, live and borrowed
operands, invalid types, missing slots, uses after consumption and live loans.
The source fixture exercises unique and shared arrays/dictionaries, repeated
nested buffers, borrowed projections, managed dictionary keys, present and absent
optionals and empty collections. Conservative, default, reused-slot and lexical
scope-drop emission pass ARC auditing.

Matched source fixture, preceding default vs updated default, with the same
runtime and Clang C11 `-O0` ownership profiling:

| Counter | Previous | Updated |
|---|---:|---:|
| String retains / releases | 40 / 76 | 21 / 57 |
| i64 retains / releases | 37 / 49 | 20 / 32 |
| Generic array retains / releases | 8 / 24 | 5 / 21 |
| Dictionary retains / releases | 1 / 8 | 1 / 8 |
| Total retains | 86 | 47 |
| Allocation requests | 93 | 93 |
| CoW clones | 0 | 0 |

All 36 strings, 12 i64 arrays, 16 generic arrays and seven dictionaries are
freed. Default and reused-slot profiles are identical. The 39 eliminated
retain/release pairs represent 45.3% of fixture retains.

The previous and updated native compilers emit identical C on the updated
compiler graph (3,788,116 bytes, with no generated structural rewrap helpers).
There is consequently no direct code-emission improvement on self-compilation;
no execution-time improvement is claimed.


## Ownership transfer consolidation (December 4)

The existing transfer optimizations now share unique-operand detection,
last-use transfer eligibility, slot-list remapping, aggregate construction
expressions and dictionary insertion emission. Fallthrough drop collection
reuses the edge-drop owned-slot mask and visits the destination separately;
it no longer appends to a shared `Flow.inputs` array. The instruction set,
transfer policy, runtime and source semantics are unchanged. The nonzero-base
remapping regression in `collection_update_take_ir.sirius` covers repeated
inputs, moved slots, field paths, type/function IDs and branch targets.

Matched compiler self-compilation on the final updated source graph with
Clang C11 `-O0` and `SIRIUS_OWNERSHIP_PROFILE`:

| Counter | Previous | Consolidated |
|---|---:|---:|
| Allocation requests | 8,417,556 | 8,384,726 |
| i64 retains | 15,605,776 | 15,719,677 |
| Generic array retains | 19,010,550 | 18,760,752 |
| Dictionary retains | 768,521 | 768,521 |
| String retains | 8,966,370 | 8,958,930 |
| Total retains | 44,351,217 | 44,207,880 |
| i64 array clones | 615,993 | 582,979 |
| i64 copied elements | 17,524,469 | 17,483,808 |
| Generic array clones | 28,212 | 28,212 |
| Generic array copied elements | 147,651,093 | 147,651,093 |
| Dictionary clones | 2,686 | 2,686 |
| Dictionary copied entries | 163,867 | 163,867 |

All tracked buffers are freed. The refactor removes 33,014 i64 array clones
and 143,337 retain/release pairs overall, despite increasing i64 retains.
Both compiler implementations emit identical C on this graph. Native
self-compilation reaches a byte-identical fixed point (3,729,734 bytes,
SHA-256 `07efb6f64deadc687e620c2f0354200d006f1a6f9271dd23e732ea7d2ad02035`).
The two compiler modules are 149 source lines shorter. No timing improvement
is claimed.


## Operand-position transfers (December 4)

`MakeRecord`, `MakeArray` and `Call` now carry `OperandOwnership`:
`NoTransfer` or `TransferPositions(nonempty positions)`. The tagged union
avoids allocating an empty metadata buffer and is compatible with the legacy
seed syntax. Three separate take opcodes are removed. A dead repeated slot
can supply one credit, with the remaining owning occurrences retained before
clearing the source. Calls exclude repeated borrowed parameters and implicit
loan dependencies. Slot-based update instructions remain conservative.

`test_rewrite_repeated_take.py` covers explicit first/last positions,
repeated owned calls, live snapshots, mixed parameter conventions and slot
reuse; the raw MIR call fixture reduces i64 retains and clones from four to
three. Source lowering may already produce distinct call temporaries.
Matched source fixture (preceding default vs updated default):

| Counter | Previous | Updated |
|---|---:|---:|
| i64 retains / releases | 11 / 20 | 9 / 18 |
| String retains / releases | 7 / 13 | 5 / 11 |
| Allocation requests | 17 | 17 |
| i64 clones | 4 | 4 |

Matched compiler self-compilation (same updated graph, Clang C11 `-O0`,
`SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,398,499 | 8,367,690 |
| Reallocation requests | 464,489 | 466,505 |
| i64 retains | 15,723,561 | 15,677,352 |
| Generic array retains | 18,821,345 | 18,572,980 |
| Dictionary retains | 766,109 | 766,109 |
| String retains | 8,863,720 | 8,864,565 |
| Total retains | 44,174,735 | 43,881,006 |
| i64 clones | 617,514 | 585,450 |
| i64 copied elements | 17,532,833 | 17,492,314 |
| Generic array clones | 28,118 | 28,118 |
| Generic array copied elements | 146,110,017 | 146,110,017 |
| Dictionary clones | 2,670 | 2,670 |
| Dictionary copied entries | 162,253 | 162,253 |

All tracked buffers are freed. Both compilers produce identical C on this
graph. Native self-compilation reaches a byte-identical fixed point of
3,714,779 bytes. One concurrent timing run per version took 9.40 seconds;
no timing improvement is claimed. Historical measurements above retain the
instruction names used at the time.


## Collection update consolidation and repeated insertion (December 4)

`ArrayAppendTake` now has a boolean element-transfer flag; `DictInsertTake`
and `FieldUpdateTake` use `OperandOwnership`. Position zero is reserved for
the receiver, positions one and two identify dictionary key and value
(position one identifies the field append item). The verifier maps positions
to distinct consumed slots; remapping leaves positions unchanged. Raw
borrowed-receiver append/insert operations remain separate until ownership
elaboration. No runtime ABI change is needed. The pass chooses the last
eligible occurrence of a repeated dead slot, which favors the dictionary
value on equal-key overwrites. Live/borrowed operands stay copies.

`test_rewrite_repeated_insert.py` covers direct and nested dictionary updates,
unique/shared new entries and overwrites, snapshots and both explicit
transfer positions. All variants pass ARC checks, and optimized dense and
reused layouts have identical counters. Eight repeated insertions (direct
MIR, conservative emission; only the selected entry transfer differs):

| Counter | No entry transfer | Transfer key | Transfer value |
|---|---:|---:|---:|
| String retains | 46 | 40 | 38 |
| String releases | 72 | 66 | 64 |
| Allocation requests | 54 | 54 | 54 |
| Dictionary clones | 4 | 4 | 4 |
| Dictionary copied entries | 8 | 8 | 8 |

The full last-use pass further reduces string retains to 31, including
unrelated transfers. On the source-level repeated insertion fixture the
preceding and updated defaults use 11 and 9 string retains, respectively,
with 26 allocation requests and one dictionary clone in each mode.

Matched compiler self-compilation (same updated source graph, Clang C11
`-O0`, `SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,336,976 | 8,337,086 |
| Reallocation requests | 465,279 | 465,340 |
| i64 array retains | 15,624,193 | 15,624,302 |
| Generic array retains | 18,400,410 | 18,400,376 |
| Dictionary retains | 763,357 | 763,357 |
| String retains | 8,721,224 | 8,721,224 |
| Total retains | 43,509,184 | 43,509,259 |
| i64 array clones | 584,192 | 584,210 |
| i64 copied elements | 17,305,940 | 17,305,940 |

All tracked buffers are freed. Generic array/dictionary clone and copied
counts are unchanged. The refactor introduces a small compiler-side overhead
(110 allocation requests and 75 retains) and is retained for simplification
and the measured repeated-insertion benefit. A single concurrent timing
sample per version (7.04 s, 7.10 s) establishes no reliable time difference.
Both compiler implementations emit identical C on this graph. Native and
legacy-seed builds reproduce a fixed point of 3,697,758 bytes (SHA-256
`35120340cc0e6c7a3889f6a9a618a0b0c6e4cd520ed6ee54d71b12b178e77b6a`).


## Indexed extraction consolidation (December 4)

`ArrayRead`, `ArrayGet`, `DictRead` and `DictGet` now use a boolean
`take_input` instead of separate consuming opcodes. Lowering always emits
false, and last-use promotion sets true only for the existing verified
transfer case. `Flow` still identifies the receiver as consumed when the
flag is true. Borrow propagation remaps only reads, not consumed slots;
physical slot relocation preserves the flag. All four taking operations
share the C emitter and the previous runtime uniqueness checks.

The extraction MIR regression checks both flag values, slot relocation,
ordinary reads followed by receiver reuse, consumption followed by invalid
reuse, and identity-loan canonicalization of receiver/key operands. Existing
native ARC, callback-count, checked-miss diagnostic, and profile assertions
are unchanged. Ten ownership source fixtures emit byte-identical C in each
of four modes (default, conservative, lexical scope drops, reused slots)
when compiled by either compiler.

Matched compiler self-compilation (same updated source graph, Clang C11
`-O0`, `SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,323,306 | 8,323,318 |
| Reallocation requests | 465,445 | 465,445 |
| i64 array retains | 15,605,385 | 15,605,385 |
| Generic array retains | 18,088,119 | 18,088,119 |
| Dictionary retains | 762,641 | 762,641 |
| String retains | 8,488,240 | 8,488,240 |
| Total retains | 42,944,385 | 42,944,385 |
| i64 array clones | 584,409 | 584,409 |
| Generic array clones | 27,858 | 27,858 |
| Dictionary clones | 2,630 | 2,630 |

Only twelve additional string allocations/releases/frees differ; all buffers
are freed, and copied-element counts are unchanged. The refactor is retained
for fewer opcodes and a single ownership flag, not for a timing improvement.
Both compiler implementations emit identical C on this graph. Native
self-compilation reaches a byte-identical fixed point of 3,689,351 bytes
(SHA-256 `d32d29b6ecc34c28f244b5cb1ecb94385f0267d39107566297767c56534ea8e3`).


## Inline aggregate extraction consolidation (December 4)

`ReadField`, `OptionalUnwrap`, `UnionField` and `UnionFields` now carry
`take_input` rather than separate copy/take opcodes. The four removed variants
reduce the instruction set from 94 to 90. The decoded flow consumes the input
only when the flag is true; borrowed field projections remain distinct.
Inferred borrowing explicitly excludes consuming reads. The ordinary and
consuming union extractors share tag checks and grouped-match dispatch, while
optional extraction preserves its presence check. No runtime change.

The aggregate MIR regression checks both flag values, slot relocation, use
after consumption, rejection of borrowed consumption, identity-loan
canonicalization and inferred borrowing. Its previous native ARC and exact
counter assertions are unchanged (29 -> 3 string retains; 40 -> 14 releases).
Ten source fixtures produce identical C in four emission modes when compiled
by either compiler.

Matched compiler self-compilation (same updated source graph, Clang C11
`-O0`, `SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,311,688 | 8,311,688 |
| Reallocation requests | 465,252 | 465,252 |
| i64 array retains | 15,598,994 | 15,599,115 |
| Generic array retains | 17,719,507 | 17,719,507 |
| Dictionary retains | 762,016 | 762,016 |
| String retains | 8,274,404 | 8,274,404 |
| Total retains | 42,354,921 | 42,355,042 |
| i64 array clones | 584,442 | 584,442 |
| Generic array clones | 27,766 | 27,766 |
| Dictionary clones | 2,612 | 2,612 |

The only counter difference is 121 additional i64 retain/release pairs.
All copied-element, allocation and deallocation counts match. The reason to
retain this refactor is the smaller MIR instruction set and common emission
paths, not execution-time performance. Both compilers emit identical C on
the matched graph. Native self-compilation reaches a byte-identical fixed
point of 3,685,158 bytes (SHA-256
`e6f7d830b4eb43fc8f484dec154e60855b1372efe6f2ef67fb3aca442456b465`).


## Fixed-arity ownership consolidation (December 4)

`MakeOptional`, `MakeUnion`, `RewrapValue`, `SetField` now carry `take_input`;
`ArraySet` carries `take_item`. Five copy/take pairs are merged, reducing the
instruction set from 90 to 85. The decoder, last-use promotion, borrow-read
canonicalization, slot remapping and C emitter share the same operation.
A consuming replacement preserves its mutation receiver. An absent optional
uses the non-consuming form, including optional-default edge restoration.
`OptionalDefaultTake` remains distinct; no runtime changes.

The collection update MIR driver checks relocation of all five flag-bearing
instructions in both modes, including the absent optional sentinel. Ten
source fixtures produce byte-identical C in four emission modes. The aggregate
construction, rewrap, field replacement and collection update tests preserve
previous ARC and CoW counter assertions.

Matched compiler self-compilation (same updated source graph, Clang C11
`-O0`, `SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,286,890 | 8,286,890 |
| Reallocation requests | 464,442 | 464,442 |
| i64 array retains | 15,562,242 | 15,562,242 |
| Generic array retains | 17,389,793 | 17,389,793 |
| Dictionary retains | 760,244 | 760,244 |
| String retains | 8,041,020 | 8,041,020 |
| Total retains | 41,753,299 | 41,753,299 |
| i64 array clones | 583,611 | 583,611 |
| Generic array clones | 27,618 | 27,618 |
| Dictionary clones | 2,586 | 2,586 |

All 27 profile counters match, including copied elements and deallocation
counts. Both compilers emit identical C on the updated graph. The native
fixed point is 3,673,937 bytes (SHA-256
`abe8267cede41ad46e1eb477f00df47afb6103855988f65c08611c548e00c08a`).
This is a representation refactor, not a measured runtime speedup.

The trivial-array callback regression also recognizes `s_array_make_take`
(the preceding compiler already uses it). Both compiler versions pass the
corrected test in all three emission modes.


## Direct call argument lowering (December 4)

Bare, unconverted managed variable arguments to ordinary calls refer directly
to their binding slots in raw MIR. Expressions cannot reassign caller bindings;
computed arguments still execute in source order. Constructor lowering is
unchanged. Contextual conversions retain distinct typed slots. Ownership
inference and last-use promotion remain independent of lowering: a dead
repeated slot may transfer one occurrence, but a live slot or a slot also
passed to a borrowed parameter cannot transfer. Existing argument-expression
slot numbering is retained; unused slots no longer receive owned copies.

The `call_arguments` source fixture and its lowering-level MIR regression
check repeated calls, live and mixed owned/borrowed arguments, contextual
union conversion, nested computed calls, side-effect order, shadowing and
preserved snapshots. Default and reused-slot profiles match; conservative
and scope-drop profiles match. The previous default pipeline already recovers
all counter savings in this fixture (14 i64 retains, 12 clones in both
versions). Conservative/scope-drop emission saves 23 i64 retain/release
pairs (81 -> 58 retains), with 15 clones unchanged.

Matched compiler self-compilation (same updated source graph,
`SIRIUS_OWNERSHIP_PROFILE`; allocation/ownership counters, not timings):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,301,568 | 8,198,321 |
| Reallocation requests | 464,984 | 453,746 |
| i64 array retains | 15,601,788 | 15,242,474 |
| Generic array retains | 17,412,801 | 17,087,252 |
| Dictionary retains | 761,566 | 759,120 |
| String retains | 8,047,927 | 7,902,143 |
| Total retains | 41,824,082 | 40,990,989 |
| i64 array clones | 584,761 | 562,558 |
| i64 copied elements | 17,235,485 | 16,792,313 |
| Generic array clones | 27,662 | 27,600 |
| Dictionary clones | 2,592 | 2,592 |

All profile balances are correct. Generic array allocations increase
from 59,464 to 61,011, and dictionary growth increases from 981 to 1,055;
total allocation requests decrease. Generated C on the same updated graph
shrinks from 3,679,972 to 3,631,780 bytes. Native self-compilation reaches
a byte-identical fixed point of 3,631,780 bytes (SHA-256
`e460eba86ddb991133bddb90ae18ace6474650291237b1ce91aeb1b041db76f7`).
No execution-time improvement is claimed.


## Scalar MIR analysis iteration (December 4)

The default compiler emission path verifies the raw module, verifies the
ownership-elaborated body before inferred borrowing, checks the inferred-borrow
body before last-use rewriting, and verifies the transformed module before C
emission. A Clang `-O2 -g -pg` run of the preceding compiler on the updated
source graph recorded 892 calls each to `decode_body` and `verify_decoded_plan`
(223 functions, four passes); `gprof` attributed 1,476,548 calls to
`s_array_i64_make` directly to the decoder and 301,839 to the verifier.
The profile has only 62 sampled CPU ticks; these call counts identify work,
not reliable timing proportions. The remaining graph transformations and
independent verifier boundaries are unchanged.

The fixed-operand decoding loop no longer constructs `[first, second, third]`
for each operand. Definite initialization, backward liveness, may-ownership
and borrow facts no longer construct `[next, other]` successor arrays.
Scalar selection preserves operand and successor order, negative sentinel
handling and duplicate successors. No new MIR forms or runtime APIs are needed.

Matched compiler self-compilation (same updated source graph and runtime,
Clang `-O2 -DSIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 8,201,606 | 6,888,274 |
| Reallocation requests | 454,002 | 454,002 |
| i64 array allocations / frees | 3,317,922 | 2,004,590 |
| i64 array retains | 15,253,047 | 15,253,047 |
| i64 array releases | 18,570,969 | 17,257,637 |
| i64 array clones | 563,200 | 563,200 |
| i64 copied elements | 16,837,871 | 16,837,871 |

All other counters match, and all 27 counters satisfy the ownership balance
checks. The 1,313,332 fewer allocations (16.01% of total) are paired with
exactly as many fewer releases/frees; there is no trade-off against CoW.
Both executables emit identical C on the updated graph, and the native fixed
point is 3,631,719 bytes (SHA-256
`6168477131adec4d6f811c2f269e08374fc74680fe1dbc89df7718bccd1b24b0`).

Three interleaved runs of each profiled executable gave median wall times
of 1.676 s and 1.655 s (median process CPU time 1.673 s and 1.649 s).
The ranges overlap (1.655–1.779 s before; 1.629–1.664 s after); these
small samples, with other validation activity, do not establish a robust
execution-time improvement.

To reproduce, emit the preceding compiler's own C and the updated compiler's
C into `before.c` and `after.c` respectively, then from the updated root:

```sh
for version in before after; do
  clang -O2 -DSIRIUS_OWNERSHIP_PROFILE -I runtime "$version.c" \
    runtime/sirius_rewrite_runtime.c -o "$version"
  "./$version" --compile-modules src main "$version-output.c" \
    2>"$version.profile"
done
cmp before-output.c after-output.c
```

Use `parse_profile` from `tools/benchmark_rewrite_ownership.py` to validate
counter schema and lifetime balances. The existing explicit-ownership test
now expects 15 i64, 3 generic-array, 5 dictionary and 39 string retains for
conservative source-level returns, matching both versions after direct call
argument lowering. Exact clone, allocation and ARC assertions remain intact.


## String emission and literal decoding (December 4)

The preceding compiler's instrumented call profile counted 900,475
`s_string_concat` calls, including 494,216 directly in `emit_function`
and 77,869 directly in `c_bytes`. The latter also made 73,767 calls to
`s_string_from_i64`: three integer conversions per escaped byte. Call
counts identify allocation-producing work, not reliable time proportions.

The emitter now packs the three octal digits into one decimal integer,
using a leading 1 to preserve zero padding, then slices off that digit.
It preserves the exact fixed-width octal representation, including NUL and
non-ASCII bytes. The emitter also carries the formatted sequential label
forward so that a fallthrough's target need not be formatted again at the
next instruction. Literal decoding skips its array and join when scanning
finds no escape; otherwise it resumes the existing escape decoder at the
first backslash. An experiment that placed the quotation marks inside the
escape array increased array growth by 2,486 on its matched workload and
was reverted. No new runtime or MIR operations are needed.

Matched compiler self-compilation (same updated source graph and runtime,
Clang 17 `-O2 -DSIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 6,894,897 | 6,742,773 |
| Reallocation requests | 454,479 | 452,679 |
| String allocations / frees | 4,579,646 | 4,431,122 |
| String releases | 12,488,310 | 12,339,786 |
| Generic-array allocations / frees | 61,078 | 59,278 |
| Generic-array growth | 98,794 | 96,994 |
| Total retains | 41,039,438 | 41,039,438 |
| Total CoW clones | 594,446 | 594,446 |

152,124 fewer allocations (2.21%) correspond to 148,524 fewer temporary
strings and 1,800 fewer temporary generic arrays. No retain, clone or
copied-element counters change; all ownership balances pass. Both versions
emit identical C for the updated source graph. The native fixed point is
3,634,630 bytes (SHA-256
`f994e588c3f3c2ae7c3b42f48867260ec6e21976b88a4e95781a8dde17bcd830`).

The new `test_rewrite_string_emission.py` compares emitted byte escapes
against an independent octal oracle and exercises ASCII, UTF-8, embedded
NULs, empty and ordinary literals, invalid escapes, interpolated strings,
loop backedges and non-fallthrough instructions, with ARC audit in all four
emission modes. It also passes against the preceding compiler. Reproduce
matched profiling with the commands in the preceding section. The 48
existing fixture comparisons (12 fixtures, four modes) are byte-identical.

Five interleaved runs per profiled compiler, with the selected regression
suite completed first, had median wall times of 1.709 s before and 1.760 s
after (ranges 1.669–1.914 s and 1.725–1.831 s). These overlapping ranges
establish neither a reliable speedup nor a reliable slowdown; the measured
benefit is the allocation reduction. The native generated C for the updated
compiler is 2,911 bytes larger than the preceding fixed point.


## String concatenation fusion (December 4)

Typed lowering marks nested, unconverted string addition children in the
same lexical scope and flattens each maximal tree in left-to-right order.
An explicit traversal stack avoids recursive compiler calls. Only the root
allocates the result (`StringConcatMany(dst, parts)`); absorbed children keep
NOP control-flow/source coordinates but no longer produce strings. Logical
and optional-default expressions are opaque leaves, preserving lazy branches.
The variadic MIR instruction requires at least three string slots, borrows
all input occurrences, and uses the existing liveness, verifier, borrow and
slot-remapping mechanisms. The existing binary instruction remains for two
operands. C emission uses a local compound literal of string pointers, and
the runtime checks the total length (including its header and terminator),
allocates once, and copies each operand's bytes once. Neither literal
construction nor leaf calls are reordered. Only intermediate concat allocation
and its failure timing change; this is not a cross-statement string builder.

The new source regression includes left/right-associated additions, interpolation,
repeated record fields, lazy present/absent fallbacks, loop-carried assignments,
embedded NULs, UTF-8, ordinary binary concat and 130 operands. It checks all four
emission modes, balanced ARC, and explicit staged vs fused four-operand chains
(7 vs 5 total string allocations including the four input literals). The full
fixture has 63 vs 47 string allocations and identical retain counts in a matched
comparison with the preceding compiler. Raw MIR verifier cases cover arity,
bounds, initialization, types and repeated destination/input aliasing.

Matched compiler translation of the same updated source graph with the
preceding compiler and the new native fixed-point compiler (Clang 17 `-O2`,
`SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 6,790,711 | 6,259,330 |
| Reallocation requests | 455,832 | 443,984 |
| String allocations / frees | 4,461,758 | 3,936,512 |
| i64 array allocations / frees | 2,020,441 | 2,010,872 |
| Generic array allocations / frees | 59,721 | 60,046 |
| Dictionary allocations / frees | 4,287 | 4,737 |
| Total retains | 41,476,975 | 41,448,462 |
| i64 array CoW clones | 567,659 | 562,251 |
| i64 array copied elements | 17,102,577 | 16,863,808 |
| Generic array / dictionary clones | 27,863 / 2,610 | 27,863 / 2,610 |

Net allocation reduction: 531,381 (7.83%); all lifetime balances pass.
Generic array and dictionary growth also rise by 456 and 110 respectively.
The preceding compiler cannot emit fused concat, so its output is different.
To isolate the benefit of fusion, build the updated source once with the
preceding compiler (stage 1), then with stage 1 (stage 2). Profile stage 1
and stage 2 translating the same updated source graph. They emit identical
C. Stage 1 allocates 6,756,696 buffers including 4,433,878 strings; stage 2
allocates 6,259,330 including 3,936,512 strings. The 497,366 eliminated
string allocations and releases account for every counter difference in this
isolated comparison; all retain, clone, growth and copied-element counts
are identical.

The native fixed point is 3,591,445 bytes (SHA-256
`bc89edc3a0a89473fef48604aa50dbb946fe1117130b4fbfa0690d34ca99c78d`).
The optimization can extend the lifetime of early operands until the final
concat, and the pointer array requires local storage proportional to the
chain length. Peak bytes and effects on unusually large expressions have not
been measured. It does not fuse separate bindings or across loop iterations.

Five interleaved timing pairs of the stage 1 and stage 2 profiled compilers
had median wall times 1.808 s and 1.795 s (ranges 1.696–1.847 s and
1.693–2.077 s), with concurrent regression/seed builds. Median process CPU
times were 1.790 s and 1.794 s. The overlapping timings establish neither
a reliable speedup nor a slowdown; the allocation reduction is established.


## Typed MIR decoding and type verification (December 4)

Typed `Flow` records now carry only the inputs, destination, edges and
ownership facts used by later passes. Expected types for fixed-arity
instructions are scalars; array literals and concat chains use one element
type, and record constructors and calls consult the existing field and
parameter descriptors. The decoder compares exact slot type IDs as before.
The standalone, storage-inferred `Program` verifier has separate legacy
metadata, populated only for that path. Borrow canonicalization no longer
rebuilds unused type lists.

The typed verifier still checks that every input has a static definition,
including references in unreachable code, with a packed bitset. Definite and
possible initialization, consumed slots, lexical and borrow checks are
unchanged. Module entry points validate the complete canonical type table
before decoding. All currently supported descriptor kinds are admissible
when their earlier-ID children are valid; consequently recursive
`runtime_type` checks at signature and instruction verification are redundant.
Invalid IDs and missing result descriptors remain errors. The public
recursive predicate remains available for semantic checking of tables not
yet verified. A new unsupported type kind would require updating this
admissibility contract in `verify_types`.

An initial experiment kept per-flow type metadata and introduced an empty
record-field array per decoded instruction; profiling found 203,690 additional
allocation requests on its matched source graph. The final implementation
removes this metadata entirely from typed flows, rather than trading one
class of temporary buffers for another.

Matched compiler translation of the same updated source graph with the
preceding and new native compiler (Clang 17 `-O2`, `SIRIUS_OWNERSHIP_PROFILE`):

| Counter | Previous | Updated |
|---|---:|---:|
| Allocation requests | 6,200,330 | 5,867,483 |
| Reallocation requests | 440,673 | 321,729 |
| i64 array allocations / frees | 1,996,264 | 1,663,417 |
| i64 array retains | 15,164,691 | 11,767,616 |
| Generic array retains | 17,135,472 | 4,426,885 |
| Dictionary retains | 753,324 | 753,324 |
| String retains | 7,940,935 | 1,239,663 |
| Total retains | 40,994,422 | 18,187,488 |
| i64 array CoW clones | 569,320 | 568,955 |
| i64 array copied elements | 16,522,185 | 16,521,006 |
| Generic array / dictionary clones | 27,953 / 2,619 | 27,953 / 2,619 |

Net elimination: 332,847 allocations (5.37%), 118,944 reallocations
(26.99%) and 22,806,934 retain/release pairs (55.63%). All allocation and
ownership balances pass. Generic-array, dictionary and string allocation
counts are unchanged; so are generic-array and dictionary copied-element
counts. Both compilers emit identical C on this graph. An ablation restoring
only the seven recursive admissibility checks in module signatures and
instruction decoding, leaving the new Flow representation intact, emits
identical C and restores 18,187,320 retain/release pairs (11,446,944 generic
array and 6,740,376 string pairs), with every other counter unchanged. The
remaining 4,619,614 eliminated pairs and all allocation reductions are due
to the decoder/verification representation changes.

Reproduce the matched comparison by building the two native compilers with
Clang `-O2 -DSIRIUS_OWNERSHIP_PROFILE`, linking the same rewrite runtime,
and translating `src` entry `main` with `--compile-modules`. Compare
output C and the runtime's final profile records. The native fixed point is
3,547,184 bytes (SHA-256
`33e8c838fb3736a0aa37b2f6a217566ea23d533eed5685f1e01486dfc4ce6100`).

Five interleaved timing pairs of the profiled compilers give median wall
times 2.203 s and 2.067 s (ranges 2.082–2.430 s and 1.913–2.139 s), and
median process CPU times 1.741 s and 1.619 s. Concurrent seed builds and
regressions were running; the observed median improvement is not an isolated
speed benchmark. Peak memory has not been measured.

The typed descriptor driver adds exact-ID mismatches (including fourth call,
record, array and concat operands), three-operand mutation, type holes,
static undefined reads in unreachable code, 64-bit bitset boundaries and
malformed descriptor graphs/missing result descriptors. The added checks
pass with both compiler implementations. The existing untyped verifier
passes under native ARC auditing. All 52 emitted-C comparisons (13 source
fixtures, four modes) are byte-identical.


## Per-type ownership facts (December 4)

`TypeDescriptor.managed` caches whether a value contains a reference requiring
runtime ARC (directly for strings, arrays and dictionaries; transitively for
inline records, optionals and unions). Interning derives it from earlier
canonical descriptors. `verify_types` validates each fact after checking the
structural descriptor and its earlier references, including unused types.
The flag is not an independent part of type identity. MIR ownership tracking
still applies to trivial inline aggregates. `ownership_type` now examines
one descriptor kind instead of repeatedly testing it.

Matched previous and updated native compilers, each Clang 17 `-O2` with
`SIRIUS_OWNERSHIP_PROFILE`, translating the same updated `src` graph
via `--compile-modules src main output.c`:

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,872,253 | 5,872,253 |
| Reallocation requests | 322,767 | 322,767 |
| i64 array retains | 11,775,055 | 11,775,055 |
| Generic array retains | 4,429,644 | 3,463,466 |
| Dictionary retains | 753,813 | 754,047 |
| String retains | 1,240,515 | 1,201,302 |
| Total retains | 18,199,027 | 17,193,870 |
| i64 array / generic array / dictionary clones | 569,268 / 27,981 / 2,619 | 569,268 / 27,981 / 2,619 |

Net elimination of 1,005,157 retain/release pairs (5.52%), with unchanged
allocation, growth, clone and copied-element counts. A kind-classification-only
build has 17,288,586 total retains; this isolates 910,441 saved pairs from
classification and a further net 94,716 from descriptor caching. Restoring
recursive managed-child queries while preserving the descriptor field and
its validation gives 17,275,118 retains, confirming 81,248 pairs attributable
to the constant-time lookup in that representation. All four compilers emit
identical C on the updated graph, and all ownership counters balance.

The cached boolean increases the compiler's own descriptor C layout from
32 to 40 bytes on the measured 64-bit target; no user value or runtime ABI
layout changes. Three interleaved timing pairs (concurrent regression and
seed builds) give median wall time 1.65 -> 2.01 s, CPU time 1.64 -> 1.61 s,
and maximum process RSS 34,876 -> 34,592 KiB. Wall/CPU ranges overlap, so
no reliable timing improvement is claimed; RSS is whole-process peak, not
heap bytes. Native fixed point: 3,549,132 bytes, SHA-256
`45eb4ac81dd9f45e4e31d3e7949d055fc2f78734e466518075e64c5c11b73144`.

### Shared descriptor graph stress case

Stage `benchmarks/type_facts_diamond.sirius` as `Main.sirius` next to
the corresponding revision's `src/ir.sirius` in a temporary module
root. Compile with its rewrite compiler (`--compile-modules ROOT Main
output.c`), then build the generated C with Clang `-O2
-DSIRIUS_OWNERSHIP_PROFILE`, linking the rewrite runtime. Run without arguments.
The workload interns a scalar record and twenty records whose two fields
refer to the preceding canonical descriptor, validates the table, and queries
whether the final type is managed. It allocates descriptors, not expanded
aggregate values.

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Total retains | 8,388,979 | 603 |
| Allocation requests | 770 | 770 |
| CoW clones | 0 | 0 |

The updated managed-child classification visits the descriptor DAG in order
instead of recursively traversing repeated child references. This is a
synthetic scaling test, not a representative compiler wall-time benchmark.
The canonical-type regression also checks a 24-level graph, trivial and
managed optionals/records/unions, reference buffers, old table snapshots and
corrupted facts (including an unused type and a primitive). The native ARC
and ASan/UBSan checks pass; all 52 comparisons of emitted C across 13 source
fixtures and four ownership modes remain byte-identical.


## Shared type-table validation (December 4)

`prepare_emission` confines the validated-table lifetime to the MIR module's
ownership pipeline. The type table is unchanged by the transformations, so
validate it once (rather than four times for default and reused-slot emission,
three for lexical drops, or two for conservative emission). The private
helpers skip only table validation, retaining signature, body and borrow
checks. Standalone public verification/analysis calls still validate the table.

Matched previous and updated compilers (Clang 17 `-O2` with
`SIRIUS_OWNERSHIP_PROFILE`) compile the same updated `src` graph via
`--compile-modules src main output.c`:

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,880,510 | 5,873,269 |
| Reallocation requests | 325,081 | 325,081 |
| i64 array retains | 11,801,051 | 11,801,051 |
| Generic array retains | 3,474,731 | 3,379,241 |
| Dictionary retains | 755,284 | 755,284 |
| String retains | 1,204,667 | 1,178,408 |
| Total retains | 17,235,733 | 17,113,984 |
| i64 array / generic array / dictionary clones | 568,500 / 27,992 / 2,614 | 568,500 / 27,992 / 2,614 |

Net elimination of 121,749 retain/release pairs (0.71%) and 7,241 allocations
(7,205 strings, 12 generic arrays and 6 dictionaries). All allocated buffers
are freed; reallocation, growth, clone and copied-element counts are unchanged.
Both compilers emit identical C on the updated graph, and 52 generated-C
comparisons across 13 source fixtures and four ownership modes are identical.
Native fixed point: 3,554,247 bytes, SHA-256
`be7013ca98bb814d8b8f3c41b9e253463d76806243946a33b40b9220cb9482e1`.
The canonical-type regression checks preparation in all four modes, then
mutates a previously validated table snapshot and verifies that preparation
and the standalone public validation/analysis entry points reject it while
the original snapshot remains valid. No execution-time improvement is claimed.


## Inline decoded operands (December 4)

The private decoded `Flow` representation uses `FlowSlots` for input and
consumed lists. Pack zero to three slot IDs in one i64: three 20-bit fields
and a two-bit count at bits 60–61. The word is nonnegative. IDs beyond
1,048,575 (or negative malformed IDs) and longer lists use full-width arrays;
no new program slot limit or lossy truncation is introduced. Existing longer
instruction arrays are reused, and growing an inline list spills to an
array when necessary. The accessor is private and its callers establish
valid indices. Direct input occurrences, their order, duplicates and the
transitive owner suffix remain unchanged. Explicit union alternative
constructors in the helpers keep assignment contexts seed-compatible.
The public MIR instruction set and runtime ABI are unchanged.

Matched previous and updated compilers (Clang 17 `-O2` with
`SIRIUS_OWNERSHIP_PROFILE`) compile the same final packed-compiler source
graph via `--compile-modules src main output.c`:

| Counter | Previous | Packed |
| --- | ---: | ---: |
| Allocation requests | 5,980,621 | 5,605,095 |
| Reallocation requests | 330,833 | 233,859 |
| i64 array allocations / frees | 1,691,121 | 1,315,595 |
| i64 array retains | 12,060,263 | 4,826,429 |
| i64 array releases | 13,751,384 | 6,142,024 |
| Generic array retains | 3,451,283 | 3,451,283 |
| Dictionary retains | 773,106 | 773,106 |
| String retains | 1,199,606 | 1,199,606 |
| Total retains | 17,484,258 | 10,250,424 |
| i64 array CoW clones | 575,368 | 567,054 |
| i64 array copied elements | 17,109,093 | 17,115,352 |
| i64 array growth requests | 234,484 | 137,510 |

Net elimination of 375,526 allocation/free pairs, 96,974 reallocations and
7,233,834 retain/release pairs (41.37%). Generic-array, dictionary and string
counters are identical, and all allocated buffers are freed. The number of
copied i64 elements increases by 6,259 despite 8,314 fewer i64 clones.
Generic-array copied-element counts do not measure bytes.

### Representation experiments and timing

An earlier inline form stored the count and three full-width IDs in the
union payload. It eliminated 374,778 allocations and 7,222,960 retain/release
pairs on its own matched source graph. Packing short variadic lists in
that experiment instead of retaining their existing arrays eliminated
another 359,147 retains on the short-list graph. The wide representation
increased `Flow` from 56 to 120 bytes, with peak RSS and translation-time
regressions in the initial isolated paired timing (1.51 to 1.64 s median).
It was not retained. The final packed form has a 16-byte `FlowSlots` and a
72-byte `Flow` on the tested 64-bit target; large IDs use the existing
full-width array path.

Five interleaved runs per representation with the same final packed graph
and profiled Clang `-O2` executables, without concurrent test/seed builds:

| Median | Previous | Wide inline | Packed inline |
| --- | ---: | ---: | ---: |
| Wall time (s) | 1.62 | 1.63 | 1.59 |
| Process CPU time (s) | 1.60 | 1.62 | 1.59 |
| Peak RSS (KiB) | 35,392 | 37,108 | 33,048 |

The packed form avoids the wider record's memory regression; timing ranges
overlap, so no reliable execution-time speedup is claimed. RSS decreases
on this workload despite the larger inline `Flow` layout compared with the
original. These are compiler-internal layouts, not user-value layouts.

Both compilers emit identical C on the final graph. The regression drivers
check five consumed credits, duplicate transfers beyond inline capacity,
use after late consumption, a four-ancestor loan chain and rejection of a
transfer aliasing its last implicit owner. `flow_slots_ir.sirius` checks IDs
at and above the packed limit, including valid reads and undefined inputs
that must not alias slot zero through truncation.

Native fixed point: 3,594,206 bytes, SHA-256
`383f4d28e287fb487c08a112f68d24b14f0cc723716b31e1e58fa425ae783fee`.


## Parser state threading (December 4)

### Clone-site attribution

The existing `Flow` model already shares decoded facts between verification,
last-use analysis, loan canonicalization and final slot intervals. Profile
actual generic-array clones before redesigning it. The new development-only
`tools/profile_rewrite_clone_sites.py` wraps four generated C generic-array
mutation calls and instruments temporary runtime copies at `s_array_unique`.
It attributes clone count, logical element count, stride and copied bytes to
original generated C line numbers and reconciles totals against the existing
ownership profile. It does not change the production runtime. Site zero
indicates a runtime-internal operation. Example, with C generated by a native
compiler from the graph of interest:

```sh
python tools/profile_rewrite_clone_sites.py compiler.c -- --compile-modules src main next.c > clones.json
```

This is an allocation/copy diagnostic, not a timing configuration. The
preceding packed-flow compiler on its own graph copies 5,770,801,332 logical
bytes in 28,199 generic-array clones. By stride: 40-byte elements 5,679,454,080
bytes (predominantly parser nodes), 16-byte elements 78,416,832, 72-byte Flow
6,961,608, 56-byte instructions 5,414,584, other elements 554,228. The parser
`node` helper's append alone accounts for 3,975,639,480 bytes. These counts
measure cumulative logical bytes copied, not allocator traffic or peak RSS.

### State lifetimes

Read `Parsed.node` into an integer before extracting `Parsed.state` if only
the node ID remains needed. In particular, keep the left expression ID instead
of its entire old parser-state snapshot while parsing the right operand. The
same pattern applies to grouped matches, branch fixups, range/array loops,
interpolation and nested assignments. Loop construction threads one State
with separate IDs. Interpolation saves the source string instead of the full
initial State. Existing `ReadField` with `take_input` and last-use argument
transfers handle the ownership; no MIR or runtime changes are needed.

Matched Clang -O2 profiled native compilers, both translating the final
updated source graph (byte-identical emitted C):

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,606,156 | 5,524,471 |
| Reallocation requests | 233,596 | 219,765 |
| Generic-array clones | 28,199 | 13,814 |
| Generic-array copied elements | 147,302,236 | 50,458,984 |
| Generic-array copied bytes (separate clone-site build) | 5,771,263,276 | 1,938,994,708 |
| Dictionary clones | 2,625 | 2,107 |
| Total retains | 10,248,438 | 9,940,728 |

All allocation and ownership balances pass; i64-array and string allocation
counts are unchanged. Matched clone-site builds show `node` append clones
13,076 -> 1,102 (3,975,872,920 -> 171,245,360 logical bytes). Flow clone
bytes remain unchanged (6,959,880). The main remaining sites are node-array
updates in the parser and semantic phase. Do not equate fewer allocations
with less copying: the modest allocation reduction accompanies a much larger
copy-volume reduction.

Five interleaved runs of the matched profiled Clang -O2 builds, without
concurrent tests or seed builds, using GNU time:

| Median | Previous | Updated |
| --- | ---: | ---: |
| Wall time (s) | 1.56 | 0.67 |
| Process CPU time (s) | 1.55 | 0.66 |
| Peak RSS (KiB) | 33,276 | 33,236 |

Wall time ranges 1.50–1.65 s and 0.66–0.68 s respectively. This is a
workload-specific compiler improvement; the native runtime is unchanged.

`tests/test_rewrite_parser_state.py` parses repeated blocks with range and
array loops, guards, branch fixups, grouped matches, postfix calls, nested
updates and interpolation. At 32 repetitions, both parsers produce the same
3,666 nodes, 353 scopes and arena/scope fingerprint; generic-array clones
2,081 -> 897 and copied elements 3,099,041 -> 1,154,657. The test protects
this budget while allowing further reductions, verifies five invalid-input
diagnostics and checks all ownership balances under ARC auditing. This does
not yet remove quadratic copy scaling: remaining arena snapshots can still
force CoW copies. Selected source/ownership tests and 52 generated-C
comparisons pass. Native fixed point: 3,592,159 bytes, SHA-256
`086ad25108164f60b5d7c5973e54054132a3505756ba129e4d684b31e1dfff9a`.

### Scalar projection scheduling (December 4)

Generalize the parser's scalar-before-state pattern in MIR. After verified
borrow canonicalization, move a scalar (i64, bool or enum) `ReadField` ahead
of a previous non-borrowed managed `ReadField` from the same owned record.
The 64-instruction backward scan stops at block boundaries, jumps (including
jump-to-next), writes/consumes/mutations of the source or destination, and
reads of the old destination. The source must be lexically active at the
anchor. Rotate only the intervening fallthrough instructions, keeping their
lexical points and reusing existing decoded operands; widen only the scalar's
lifetime start if necessary. Liveness uses the same block boundaries and
chooses transfers independently, including all implicit loan dependencies.
No runtime or MIR opcode changes. The scheduler does not move managed reads,
checks, calls or projections across CFG edges, and does not infer field-wise
mutation independence. It applies only in default/early-drops/reuse modes.

`tests/test_rewrite_scalar_projection.py` checks the native fixture in four
ownership modes and verifies direct MIR motion barriers (including a live
field loan and two scalar reads with distinct original lexical starts).
Matched default pipelines on `tests/drivers/scalar_projection.sirius`:

| Counter | Previous | Scheduled |
| --- | ---: | ---: |
| i64 allocations/frees | 13 | 11 |
| i64 retains | 6 | 4 |
| i64 clones | 6 | 4 |
| i64 copied elements | 6 | 4 |
| Reallocation requests | 0 | 2 |

The unique buffers grow in place instead of cloning. Borrowed/live snapshots,
branches and a source field mutation preserve their original results.

The parser-only driver and repeated-block input from
`tests/test_rewrite_parser_state.py` also measure this optimization in
isolation. Build the driver using the parser and lexer from before the manual
state-threading change (compare the packed-flow-operands milestone against
that same source graph compiled with the scheduler). At 32 repetitions the
same 3,666 nodes, 353 scopes and arena/scope fingerprint are preserved:

| Counter | Previous | Scheduled | Manually threaded parser |
| --- | ---: | ---: | ---: |
| Generic-array clones | 2,081 | 1,921 | 897 |
| Generic-array copied elements | 3,099,041 | 2,807,105 | 1,154,657 |

The scheduling pass recovers only part of the source-level improvement;
managed-wrapper copies, cross-block lifetimes and other state aliases still
matter. On the already threaded parser the measured clone/copy budget is
unchanged.

Matched Clang -O2 profiled compilers translating the final updated compiler
source graph (the output changes because scheduling changes generated MIR):

| Counter | Previous | Scheduled |
| --- | ---: | ---: |
| Allocation requests | 5,565,925 | 5,565,597 |
| Reallocation requests | 221,467 | 221,592 |
| Total retains | 10,008,136 | 9,533,710 |
| i64 clones | 571,074 | 571,036 |
| i64 copied elements | 17,143,581 | 17,154,166 |
| Generic-array clones | 13,904 | 13,919 |
| Generic-array copied elements | 51,817,416 | 51,858,805 |

All allocations are freed. This removes 474,426 retain/release pairs while
slightly increasing reallocation and copy volume. The primary evidence for
keeping the pass is the native workload's avoided CoW and the partial recovery
of the earlier parser optimization; it is not a general proof of lower copying
cost for all programs. Both native toolchains reproduce the fixed point of
3,613,471 bytes (SHA-256
`f2b2bab225e041a3ad9359ef300c886552d91433f57959677f6691fdbd704162`).


### Parser and semantic arena fixups (December 4)

Reprofile the scalar-projection-scheduling compiler using
`tools/profile_rewrite_clone_sites.py`. On the matched updated graph, the
largest sites are indexed writes to `State.nodes` and `State.scopes` in the
parser and `resolved_parsed.nodes` during semantic checking. Existing nested
update lowering reads a retained field, updates the array and writes it back;
the old field credit alone can force a full CoW clone. Existing `FieldUpdateTake`
fusion only covers append/insert. Avoid that credit in the compiler source:

- Detach the parser node/scope array into a mutable local, temporarily replace
  the field with an empty array, patch the local and install it again. The
  existing last-use transfer pass can consume the input state. Genuine
  snapshots still clone. Empty-array creation is an explicit trade-off, not
  a new language primitive. Extract optional/guard node IDs and scope metadata
  before threading the state, rather than holding obsolete wrappers live.
- Keep the original parsed arena for semantic reads and failed checks. Maintain
  `resolved_nodes` as a local array, then install it in the success result.
  The initial required clone remains; later replacements update unique storage.
  No changes to the runtime, MIR, parse layout or semantic rules.

Matched Clang -O2 profiled compilers translating the same updated compiler
source graph (both produce byte-identical C):

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,572,355 | 5,570,883 |
| Reallocation requests | 222,434 | 216,919 |
| Total retains | 9,540,716 | 8,621,926 |
| Generic-array clones | 13,927 | 3,722 |
| Generic-array copied elements | 51,889,960 | 4,910,017 |
| Generic-array logical bytes copied | 1,994,786,350 | 193,607,206 |
| i64 clones | 571,261 | 571,261 |
| Dictionary clones | 2,116 | 2,116 |

Clone-site attribution reconciles with the aggregate ownership counters;
all allocations are freed. The remaining node-append site accounts for
175,661,400 of the 193,607,206 bytes copied. The next optimization should
inspect the callers holding live arena snapshots rather than assuming that
flow arrays are the main cost. Reproduce the attribution with
`python tools/profile_rewrite_clone_sites.py --cc clang generated.c --compile-modules src main output.c`.
Use generated C for each compiler, but the same source graph for both runs.

Five interleaved timing pairs of the matched Clang -O2 profiled executables,
without concurrent builds (GNU time):

| Median | Previous | Updated |
| --- | ---: | ---: |
| Wall time (s) | 0.70 | 0.58 |
| CPU time (s) | 0.68 | 0.58 |
| Peak RSS (KiB) | 33,480 | 33,380 |

Wall time ranges 0.64–0.73 s and 0.52–0.59 s. This is a workload-specific
improvement in compiler implementation, not a general optimization of user
programs. Native fixed point: 3,613,568 bytes, SHA-256
`3bd794f4654f9a7eb280562de382819654a78aad7017fa71de0a3deb11ef909c`.

`tests/test_rewrite_parser_state.py` preserves arena/scope fingerprints
and exact invalid-input diagnostics, and tightens the CoW budget:

| Repeated blocks | Previous clones | Updated clones | Previous copied elements | Updated copied elements |
| ---: | ---: | ---: | ---: | ---: |
| 32 | 897 | 96 | 1,154,657 | 265,488 |
| 64 | 1,793 | 192 | 4,588,737 | 1,052,192 |

The 64-block result still scales approximately quadratically in copied
nodes: remaining aliases are not eliminated by this change.
`tests/test_rewrite_semantic_arena.py` checks the original and checked arena
fingerprints, each rewritten constant and unchanged node, and the original
arena returned after a failed check. At 128 repeated constant rewrites,
generic-array clones fall from 129 to 1 and copied elements from 115,713 to
904. Both tests audit ARC balance. The one remaining semantic clone is
necessary to preserve the caller's retained parse snapshot.

### Explicit field-update kinds (December 4)

`FieldUpdate` replaces `FieldUpdateTake`; the lowering pattern is now
`FieldUpdatePattern`. `FieldUpdateKind` identifies append and insertion;
`-1` is only the unused key field for append. Existing operand-position
transfers, receiver ownership and runtime CoW contracts are unchanged.
Indexed replacement is the next P0 step, not part of this refactor.

Matched Clang -O2 profiled compilers on the same updated compiler source
graph emit identical C and all 27 ownership counters agree: 5,575,376
allocations, 216,959 reallocations, 8,628,502 retains, 3,737 generic-array
clones and 5,047,798 generic-array elements copied. All allocations balance.
64 generated-C comparisons across 16 fixtures and four ownership modes
are byte-identical. Direct MIR tests cover mismatched kinds/key operands
and remapping of both append and insertion. Native fixed point: 3,615,406
bytes, SHA-256
`def4d5bdd015ff0d290d0333f3abdd4676338eba76af2ef5d07b1b2c956fd69d`.
No execution-time improvement is claimed.

### Checked field replacement (December 4)

`FieldReplace` extends `FieldUpdateKind` with checked array replacement.
It shares the `ArraySet` C-emission helper and addresses the record field
cell directly. The root is a mutable binding and the path prefix contains
only record fields; the parser's reverse writebacks must match exactly.
Earlier reads (including checked element reads before the RHS) are preserved
if used, and unrecognized paths fall back to ordinary lowering. The index
is an i64 and remains borrowed; an owned managed replacement may transfer
at operand position two. There are no runtime or MIR opcode additions.

Matched source fixture `tests/drivers/field_replace.sirius`, Clang -O2
with ownership profiling and the default pipeline:

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 23 | 13 |
| i64 retains | 12 | 1 |
| Generic-array retains | 23 | 2 |
| String retains | 16 | 10 |
| i64 clones | 3 | 1 |
| Generic-array clones | 5 | 1 |
| i64 copied elements | 6 | 2 |
| Generic-array copied elements | 10 | 2 |

Default and reused-slot profiles agree exactly; both remaining clones
preserve the live snapshot. Conservative and scope-drop profiles agree
as well, with i64/generic clones falling from 3/5 to 2/3. Earlier reads
may still hold snapshots in these modes. All allocations balance.
`tests/test_rewrite_field_replace.py` checks the direct field C calls,
both array layouts, nested/compound updates, managed replacements,
negative indices, exact profiles, ARC and bounds/evaluation order in all
four modes. Direct MIR credit/type/remapping cases are included in
`tests/drivers/collection_update_take_ir.sirius`.

Matched compiler self-compilation on the updated source graph:

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,620,809 | 5,621,866 |
| Total retains | 8,691,103 | 8,690,840 |
| Generic-array clones | 3,764 | 3,764 |
| Generic-array copied elements | 5,196,298 | 5,196,298 |

The extra lowering analysis costs 1,057 allocations in this workload;
copy volume and reallocations are unchanged. The compiler source still
uses the manual arena workaround, so removing that is a separate measured
step. Native fixed point: 3,639,060 bytes, SHA-256
`87a1f17c6792e5ae8e3818dc5df64f404d4fac9587dd234a052d3b208fbaded3`.
No compiler execution-time improvement is claimed.

### Direct parser fixups and short source loans

With `FieldReplace`, `leave_scope`, `patch_left` and `patch_right` can update
record-field arrays directly; the parser no longer detaches these arrays into
locals and replaces the fields with empty arrays. The semantic checker's
separate resolved arena stays in place. In interpolation, a long-lived loan
of the original state's source field forced CoW on token and node appends;
reading through the current state keeps the loans local. Moving the Array/Dict
choice before annotation also removes the old expression-state alias.

Matched compiler self-compilation on the final updated source graph
(Clang -O2 with ownership profiling; both compilers emit identical C):

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,619,598 | 5,600,514 |
| Generic-array allocations | 48,622 | 39,080 |
| Generic-array retains | 2,476,245 | 2,249,110 |
| Dictionary retains | 322,651 | 225,943 |
| String retains | 989,351 | 940,997 |
| Total retains | 8,685,622 | 8,313,425 |
| Generic-array clones | 3,760 | 3,760 |
| Generic-array copied elements | 5,194,887 | 5,194,887 |

All i64, clone, copied-element, and reallocation counts agree. Every allocated
buffer is freed. The native fixed point is 3,637,712 bytes, SHA-256
`bfd5fb1cbcd69e1af3e7bf89a1445b5f091877ce8bec092bd7119f69c571c717`.

Parser-only matched comparison, same compiler and ARC/profiled runtime, using
`tests/test_rewrite_parser_state.py` inputs and `parser_state_threading.sirius`:

| Repeated blocks | Previous clones | Updated clones | Previous copied elements | Updated copied elements |
| ---: | ---: | ---: | ---: | ---: |
| 32 | 96 | 32 | 265,488 | 59,104 |
| 64 | 192 | 64 | 1,052,192 | 234,944 |
| 128 | 384 | 128 | 4,189,248 | 936,832 |
| 256 | 768 | 256 | 16,717,952 | 3,741,440 |

Removing manual detachment alone reduces allocations by 12,290 at 256 blocks
with identical copy counts. Reading through the current interpolation state
then reduces copied bytes from 668,718,080 to 149,657,600. Temporary
clone-site/caller instrumentation attributes the remaining 256 clones to
`node` appending a `Variable` (subsequent retain/release tracing identifies
the preceding qualified constructor, not the match subject, as its caller).
The 256-block final
profile has 712,097 allocation requests (previous 725,411) and 175,258
generic-array retains (previous 264,428). Fingerprints agree at every size.
The regression now checks larger fingerprints and budgets for allocations,
retains, clones and copies. Copy scaling is still quadratic.

The original legacy seed rejects even the preceding FieldReplace graph at
`ir.sirius:534` (union constructor requires annotated record fields).
The nested-update and arbitrary-nesting suites accept the existing
`SIRIUS_REWRITE_COMPILER` override to test native rewrite builds without
falling back to the legacy seed.

Five interleaved matched profiled runs, after completing the other builds:
median wall time 0.584 -> 0.567 s, CPU time 0.570 -> 0.560 s, peak RSS
36,388 -> 36,664 KiB. Wall-time ranges overlap (0.567–0.604 s versus
0.550–0.661 s), so no reliable compiler-wide speedup is established.
The nine selected native suites pass, including the extended parser budget;
strict Clang and GCC reproduce the fixed point, and the 256-block parser
fixture passes ASan/UBSan with ARC auditing. Full regression and Windows
validation remain outstanding.

### Committed qualified primary parsing

A retain/release trace found the last repeated-block clone in
`Choice.Left(Left(total))`. The old name parser retained the original state
for fallback even after recognizing an unambiguous two-part qualified call.
`named_primary` now commits such calls and threads their state through the
argument parser; ambiguous three-part paths retain the previous fallback.
Malformed committed calls report their actual syntax error instead of retrying
as an unsupported postfix method. Ordinary field paths and built-in methods
are unaffected. No changes to MIR or the runtime are needed.

Parser-only matched comparison, same compiler and ARC/profiled runtime, using
`tests/test_rewrite_parser_state.py` inputs and `parser_state_threading.sirius`:

| Blocks | Previous clones | Updated clones | Previous copied elements | Updated copied elements |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 0 | 80 | 0 |
| 32 | 32 | 0 | 59,104 | 0 |
| 64 | 64 | 0 | 234,944 | 0 |
| 128 | 128 | 0 | 936,832 | 0 |
| 256 | 256 | 0 | 3,741,440 | 0 |

All arena and scope fingerprints agree. At 256 blocks, allocation requests
fall from 712,097 to 711,329 and reallocation requests from 5,164 to 4,915;
retain counts agree. Zero CoW copies does not count allocator relocation
or establish linear scaling for every parser path. The regression now
requires zero clones/copies, checks malformed two-part calls and retains a
fingerprint for an ambiguous three-part field path.

Matched compiler self-compilation on the updated source graph (Clang -O2
with ownership profiling; both compilers produce identical generated C):

| Counter | Previous | Updated |
| --- | ---: | ---: |
| Allocation requests | 5,598,296 | 5,513,928 |
| Reallocation requests | 220,016 | 218,996 |
| Total retains | 8,297,942 | 8,293,843 |
| Generic-array retains | 2,248,448 | 2,249,177 |
| Generic-array clones | 3,767 | 2,714 |
| Generic-array copied elements | 5,190,220 | 903,922 |
| Generic-array copied bytes | 205,704,432 | 34,252,512 |
| Dictionary retains | 225,878 | 226,202 |
| Dictionary clones | 2,145 | 1,471 |
| Dictionary copied entries | 105,363 | 25,316 |

All buffers are freed; i64 array counters agree. String retains fall by
5,152, while generic-array/dictionary retains rise by 729/324. Clone-site
profiling reconciles with the aggregate counters: the node append site drops
from 1,134 clones and 186,842,160 logical copied bytes to 81 clones and
15,390,240 bytes. Remaining large sites include that append and MIR flow/
instruction updates; do not make further optimization a bootstrap prerequisite.

Five matched interleaved profiled runs after concurrent builds finished:
median wall time 0.56 -> 0.51 s, CPU time 0.56 -> 0.50 s, peak RSS
36,124 -> 36,152 KiB. Wall-time ranges overlap (0.53–0.58 s versus
0.50–0.60 s); no reliable speedup is established.

14 selected native regression suites pass, including imported unions, linked
modules, enums, unions, parser state, semantic snapshots and nested updates.
The 256-block parser passes ASan/UBSan with ARC audit. Strict Clang and GCC
reproduce a 3,632,375-byte fixed point, SHA-256
`13c6c0f3334b21d346d390d96f346486d1fc928a197dd55e921cdf54bb7a4e61`. The previously documented legacy seed rejection has
not been addressed; the full regression suite, compiler-process ARC audit and
Windows validation remain outstanding.

## Compacting redundant clears (December 5)

Matched compilation of the previous compiler's unchanged source graph, using
ARC-audited compilers and `benchmark_rewrite_frames.instrument` to count
physical storage group declarations:

| Mode / metric | Before | Final |
| --- | ---: | ---: |
| Default C bytes | 4,824,836 | 4,824,836 |
| Combined C bytes | 5,421,328 | 4,909,988 |
| Combined MIR labels | 95,052 | 78,321 |
| Combined dense cells | 49,524 | 49,524 |
| Combined-reuse C bytes | 5,295,926 | 4,746,885 |
| Combined-reuse cells | 13,997 | 4,047 |
| Combined-reuse managed cells | 5,500 | 2,034 |
| Combined-reuse maximum cells per function | 1,582 | 285 |

Default C is byte-identical. Cell counts exclude separately declared borrowed
cells and do not measure bytes or dynamic stack high-water. Removing empty
clears alone initially increased reused cells to 21,476 because unused typed
locals all acquired overlapping entry intervals. Omitting nonparameter cells
without verified physical uses fixes this regression. Parameters and sparse
cleanup storage are still materialized as required.

Three interleaved timing runs per version before the allocator correction
showed combined-mode median compilation time increasing from 13.567 to
14.323 s, and combined-reuse from 16.481 to 17.822 s. This includes the
additional verification; final allocator timings were not measured under
controlled conditions. No compilation-speed improvement is claimed.

Final validation: 78 exhaustive MIR and 42 exact frame-root fixture/mode
combinations; five selected audited regression scripts; the main native
compiler suite in both combined modes. An independently audited generation-2
bootstrap and a compiler built in combined-reuse mode reproduce default C
byte-for-byte (743 sampled exact MIR checks during the latter self-compilation).
The complete suite and GCC/Windows validation remain outstanding.


## Cleanup-specific CFG compaction (December 5)

Compared ordinary Clang `-O0` compiler executables built from the preceding
and candidate bootstraps, using the same unchanged preceding compiler source
module graph. No concurrent test runs; three alternating runs per combined
mode. The default C was byte-identical to the preceding committed bootstrap.

| Mode / metric | Before | After |
| --- | ---: | ---: |
| Default C bytes | 4,871,052 | 4,871,052 |
| Combined C bytes | 4,957,549 | 4,028,623 |
| Combined labels | 79,122 | 48,105 |
| Combined dense cells | 49,986 | 49,986 |
| Combined median seconds | 4.749 | 4.845 |
| Combined-reuse C bytes | 4,792,435 | 3,862,501 |
| Combined-reuse cells | 4,099 | 4,042 |
| Combined-reuse managed cells | 2,059 | 2,046 |
| Combined-reuse maximum cells per function | 285 | 284 |
| Combined-reuse median seconds | 6.127 | 5.583 |

Raw paired timings (before/after): combined 4.749/5.014, 4.968/4.658,
4.730/4.845; reuse 6.075/5.484, 6.313/5.615, 6.127/5.583.
Cell counts exclude separate borrowed cells and are not stack byte counts.
Retain for the opt-in combined policies: a substantial reduction in generated
C and a modest improvement in reuse translation, despite a 2% dense median
increase. No general Nop pass or additional verification pass is introduced.
The default pipeline is unchanged. Five selected audited regression scripts
passed, including 78 exhaustive MIR and 42 exact frame-root combinations.


## Fast mutation-slot query (December 5)

Profiled the preceding ordinary Clang `-O0 -pg` compiler on its complete,
unchanged source graph using gprof. The emitted symbol `f70` implements
`mutation_slot`, which classifies in-place array, record, and field updates.
In the flat profiles it had 947,357 calls / 0.15 s self time (default) and
1,340,210 calls / 0.21 s self time (combined-drops). The adjacent decoder
(`f71`) and initialization verifier (`f76`) also ranked highly. Instrumented
profile times are not ordinary execution times.

The negative group of the exhaustive instruction match is expensive for
ordinary non-mutating instructions. Guard the payload match with a tag test
for the three mutation families. Keep the exhaustive match as a check on
instruction coverage; any new mutating alternative must also update the
fast-path guard. No Flow layout, ownership policy or verifier change.

Matched C generation using ordinary Clang `-O0` compiler binaries, three
alternating runs per version, on the same preceding source graph:

| Mode | Before median (s) | After median (s) | Emitted C |
| --- | ---: | ---: | --- |
| Default | 3.352 | 3.089 | identical |
| Combined drops | 4.738 | 4.467 | identical |
| Combined reuse | 5.713 | 5.347 | identical |

Raw paired times (before/after): default 3.194/3.703, 3.352/3.089,
3.429/3.068; combined 4.738/4.573, 4.929/4.467, 4.663/4.250;
reuse 5.713/5.054, 6.408/5.347, 5.369/7.282. The final reuse sample
coincided with building the audited candidate, so the reuse timing is
particularly noisy. These small samples are indicative, not a statistical
speedup guarantee. The regenerated bootstrap grows by 1,217 bytes.

Regression coverage explicitly checks that ArraySet, SetField and FieldUpdate
reject mutation of borrowed parameters but accept the corresponding owned
receiver. More general grouped tag-test emission and reuse of decoder or
verification results merit separate experiments; no correctness checks were
removed in this change.


## Grouped tag tests (December 5)

The emitter now uses a range, guarded positive i64 mask (at most 63
positions), or bounded complement for verified grouped matches of at least
four tags. Wide sparse groups and smaller groups retain equality chains.
On the preceding unchanged source graph, only 24 generated assignment
lines change, from 41,931 to 5,408 characters excluding newlines (87.1%).

Ordinary Clang `-O0` compiler binaries, three alternating runs per version:

| Mode | Before C bytes | After C bytes | Before median (s) | After median (s) |
| --- | ---: | ---: | ---: | ---: |
| Default | 4,876,677 | 4,840,154 | 2.704 | 2.801 |
| Combined drops | 4,033,870 | 3,997,347 | 3.829 | 3.868 |
| Combined reuse | 3,867,548 | 3,831,032 | 4.430 | 4.533 |

Raw before/after pairs: default 2.704/2.804, 2.801/2.801, 2.597/2.646;
combined 3.829/3.850, 3.940/3.868, 3.753/3.899;
reuse 4.392/4.587, 4.430/4.426, 4.489/4.533. Translation does not improve.

The focused native program [grouped_tags.sirius](../grouped_tags.sirius)
executes six million matches with three member and three nonmember tags.
Compile it with each compiler, build the resulting C against the same
runtime using `clang -std=c11 -O0 -Wno-unused-function -I runtime generated.c
runtime/sirius_rewrite_runtime.c -lm -o program`, and run the binary. Both
versions print `3000000`. C size falls from 12,537 to 10,667 bytes.
Five alternating ordinary native runs (seconds): before 0.4256, 0.4219,
0.4320, 0.4408, 0.4239; after 0.3045, 0.3133, 0.2972, 0.2980, 0.3282.
Median 0.426 to 0.305 seconds (28.4% less time). Retain the emitter change
for this generated-program benefit, not a compiler throughput claim.
No optimized-C (`-O2`) performance conclusion is drawn.

A separate candidate without the mutation-slot guard produced identical C
on the unchanged graph, but its three-run medians were slower: 2.775 vs
2.650 seconds default and 4.152 vs 3.862 combined drops. Keep the guard.
The candidate without the guard was not merged. These small samples are
indicative rather than statistical performance guarantees.


## Sharing ownership analysis (December 5)

Matched full compiler translation using ordinary Clang `-O0` compiler
binaries, three alternating runs per version, on the unchanged preceding
source graph. Both candidates produce byte-identical C in every measured
mode. The two comparisons use separate baseline runs.

| Mode | Baseline (s) | Verified body cache (s) | Baseline (s) | Shared CFG partition (s) |
| --- | ---: | ---: | ---: | ---: |
| Default | 2.721 | 2.903 | 2.669 | 2.625 |
| Combined drops | 3.745 | 3.848 | 3.808 | 3.755 |
| Combined reuse | 4.482 | 4.553 | 4.673 | 4.488 |

The rejected cache retained decoded and verified flows for bodies left
unchanged by borrow inference, excluding explicit call transfers. It
regressed in all modes; no persistent proof cache is retained. The retained
refactoring computes block boundaries once for both loan verification and
last-use liveness, and once for loan verification and physical intervals.
Compaction invalidates the partition; the new body is independently decoded,
verified and repartitioned. No verification checks are removed.

Raw before/after times (seconds) for the cache: default 2.721/2.696,
2.666/2.903, 2.907/3.144; combined 3.990/3.848, 3.745/4.003,
3.670/3.829; reuse 4.482/4.584, 4.438/4.553, 4.628/4.547.
For shared partitions: default 2.667/2.625, 2.669/2.587, 2.691/2.650;
combined 3.703/3.713, 3.808/3.755, 3.810/4.077; reuse
4.559/4.666, 4.673/4.488, 4.713/4.485. These timings are indicative,
not statistical speedup guarantees. No persistent MIR metadata is added.


## Block-based initialization verification (December 5)

Matched full compiler translation using ordinary Clang `-O0` compiler
binaries (old/new generated C built against the same runtime), three
alternating runs per version, on the unchanged preceding source graph.
Each mode emits byte-identical C before and after the change.

| Mode | Baseline median (s) | Block verifier median (s) | Reduction |
| --- | ---: | ---: | ---: |
| Default | 2.919 | 2.469 | 15.4% |
| Combined drops | 4.160 | 3.656 | 12.1% |
| Combined reuse | 4.968 | 4.293 | 13.6% |

Raw before/after times (seconds): default 2.902/2.469, 2.919/2.459,
2.925/2.601; combined 4.134/3.656, 4.213/3.714, 4.160/3.603; reuse
4.968/4.390, 4.951/4.293, 4.995/4.292. These are small-sample medians.

Separate compiler-process ownership-profile runs (`-DSIRIUS_OWNERSHIP_PROFILE
-DSIRIUS_OWNERSHIP_PEAK`):

| Mode | Allocation calls before/after | i64 clones before/after | i64 elements copied before/after |
| --- | ---: | ---: | ---: |
| Default | 5,680,148 / 5,517,276 | 584,270 / 418,038 | 16,884,675 / 8,073,435 |
| Combined drops | 6,509,401 / 6,197,732 | 993,811 / 677,226 | 31,149,898 / 13,675,711 |
| Combined reuse | 6,542,419 / 6,230,750 | 1,145,941 / 829,356 | 37,219,555 / 19,745,368 |

Realloc calls rise from 224,692 to 233,878 (default), 288,593 to 302,370
(combined), and 319,312 to 333,089 (reuse). Peak live ARC buffer counts
remain 45,664, 40,781 and 40,781 respectively. These are whole compiler
process counters, not measurements of verifier-only allocations or RSS.
The retained state is one incoming row per basic block instead of one per
instruction; transfers are replayed after convergence. Straight-line
verification is unchanged. The new partition is currently computed locally;
sharing it with subsequent analyses is a separate potential optimization.


## Shared initialization partitions (December 5)

Full compiler translation on the unchanged preceding compiler source graph,
Clang `-O0`, three alternating runs per version. Both experiments produce
byte-identical C in default, combined-drops and combined-reuse modes.
Each experiment has its own matched baseline.

| Mode | Baseline (s) | Sharing alone (s) | Baseline (s) | Sharing + scratch reuse (s) |
| --- | ---: | ---: | ---: | ---: |
| Default | 2.562 | 2.583 | 2.627 | 2.557 |
| Combined drops | 3.418 | 3.513 | 3.561 | 3.582 |
| Combined reuse | 4.237 | 4.194 | 4.168 | 4.181 |

Raw before/after times (seconds) for sharing alone: default
2.580/2.600, 2.486/2.583, 2.562/2.529; combined 3.581/3.615,
3.397/3.362, 3.418/3.513; reuse 4.214/4.191, 4.278/4.194,
4.237/4.422. For sharing + scratch reuse: default 2.627/2.557,
2.723/2.557, 2.586/2.565; combined 3.561/3.582, 3.605/3.643,
3.458/3.562; reuse 4.168/4.144, 4.131/4.243, 4.325/4.181.
Timing improvements are not established across all modes.

Separate whole-process ownership profiles for the final candidate
(`-DSIRIUS_OWNERSHIP_PROFILE -DSIRIUS_OWNERSHIP_PEAK`):

| Mode | Allocation calls before/after | Reallocation calls before/after |
| --- | ---: | ---: |
| Default | 5,532,557 / 5,529,293 | 234,087 / 220,496 |
| Combined drops | 6,216,163 / 6,212,192 | 302,629 / 283,790 |
| Combined reuse | 6,249,418 / 6,244,705 | 333,350 / 312,036 |

The i64 clone and copied-element counts are identical within each mode.
Keep the combined change for the smaller scratch allocation workload and
single partition at each unchanged CFG boundary, not a general speedup claim.
Decode failures bypass partition construction; straight-line verification
without a later partition consumer also bypasses it. Compaction rebuilds the
partition. Module-wide inference still does not retain a partition cache.
