# Rejected physical slot name caches

Baseline and workload: `4081c7f` (packed byte escapes). All variants retain
exact logical-to-physical allocation and C spelling. This is a rejected
experiment, not a change to the active compiler or bootstrap.

- `prefix-only.diff`: one module-local array of storage group prefixes,
  shared by layout, declarations, exit cleanup and audit frame emission.
- `full.diff`: also reuse the formatted cell name from its first logical
  occupant. Store that occupant in an extra scalar field of `SlotColor`.
- `name-index.diff`: same name sharing, but store first occupants in a separate
  integer array, leaving the hot coloring record unchanged.

The diffs are independent alternatives against the same baseline. They are
preserved here solely to reproduce the measurements, not to apply together.
The shared prefix array eagerly formats every type-table group's spelling,
including unused groups. It adds a fixed module-local setup cost.

## Matched allocations and initial timing

[Raw profile and five-run timings](matched-clang17-O2.json). Both baseline
and full-candidate hosts were built as dense compilers, in both heap and
static-literal ABIs, and translated the unchanged baseline graph into dense
or reused ordinary C. Clang 17 `-O2`, Linux x86-64. The heap-site profile and
pooled runtime counters cross-check literal-site executions. Validation
finished during the transition to the first timing phase; use the isolated
second timing matrix below for the retention decision.

| Metric | Dense baseline | Dense full | Reuse baseline | Reuse full |
| --- | ---: | ---: | ---: | ---: |
| Allocator calls, heap | 4,753,182 | 4,677,305 | 4,674,081 | 4,520,756 |
| Allocator calls, pooled | 2,125,877 | 2,105,891 | 2,122,734 | 2,057,446 |
| String retains, heap | 1,029,513 | 1,085,690 | 1,029,514 | 1,063,025 |
| String retains, pooled | 895,383 | 905,658 | 895,384 | 924,546 |
| Peak live buffers, heap | 46,960 | 47,247 | 47,251 | 44,778 |
| Peak live buffers, pooled | 45,327 | 45,609 | 43,579 | 41,101 |
| Explicit computed string sites executed | 724,268 | 704,280 | 665,113 | 599,823 |
| Explicit literal sites executed | 2,627,305 | 2,571,414 | 2,551,347 | 2,463,310 |

Heap string creations fall by 75,879 and 153,327 respectively, but one
additional generic array accounts for two allocation calls, and its growth
adds eight reallocations. Array retains decrease by 11,340 and 5,444
respectively. No new CoW clones were observed. Peak live buffer counts are
not peak allocated heap bytes. The allocation changes do not demonstrate an
elapsed-time improvement.

The initial five-run median times in ms (heap dense, heap reuse, pooled
 dense, pooled reuse) are 468.1, 504.4, 429.1, 462.7 for baseline and
465.4, 533.5, 437.8, 495.2 for full. Reused output becomes slower despite the
largest allocation savings.

## Isolated timing comparison

[Raw seven-run timing matrix](isolated-timing-clang17-O2.json). All eight
host binaries were built before timing. Each repetition executes the 16
host/ABI/output cases serially, alternating and rotating order. All 112
outputs matched the baseline reference for their requested layout. Times
include native process startup and C emission, not C compilation; output
comparison is outside the timed interval. No concurrent builds or tests
ran during this matrix.

| Implementation | Heap dense ms | Heap reuse ms | Pooled dense ms | Pooled reuse ms |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 456.2 | 506.4 | 424.8 | 491.3 |
| Prefix only | 478.3 | 514.4 | 439.0 | 494.3 |
| Separate index | 478.2 | 529.2 | 436.0 | 474.7 |
| Wider record (full) | 471.5 | 519.1 | 430.0 | 481.4 |

No variant consistently improves both ABIs and output policies. All have
higher heap-host medians, including the default dense output. Some pooled
reuse medians improve, but the result is mixed and only one toolchain was
measured. The second matrix does not isolate a single causal cost (record
width, added ownership traffic and other bookkeeping all differ). No
variant is retained in active source. Small inputs and peak RSS/heap bytes
were not separately benchmarked.

## Reproduction

The existing matched benchmark accepts the additional `--also-reuse-output`
option, so each host binary can emit both layouts and be profiled/timed
against independent references. Old default invocations retain the dense
report structure. For example, from a checkout containing this report:

```sh
mkdir -p .build/slot-name-repro/base .build/slot-name-repro/full
git archive 4081c7f src | tar -x -C .build/slot-name-repro/base
git archive 4081c7f src | tar -x -C .build/slot-name-repro/full
patch -d .build/slot-name-repro/full -p1 < benchmarks/computed_strings/slot-name-experiments/full.diff
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/slot-name-repro/base/src --candidate-source .build/slot-name-repro/full/src --also-reuse-output --cc clang --repeats 7 --json .build/slot-name-repro/full.json
```

Substitute either other diff on a clean baseline source directory for pairwise
reproduction of those variants. For the isolated four-way comparison build
each source graph with both ordinary and `--static-literals` emission,
compile with Clang `-O2` (define `SIRIUS_STATIC_STRINGS` for both C translation
units in the pooled builds), then translate the baseline graph with
`--compile-modules` and `--compile-modules-reuse-slots` in alternating order.

## Correctness and next steps

The full candidate passed all 12 preceding-graph ordinary/pooled policy
comparisons, nine focused ARC/loan/slot/escape/static-literal regression
scripts, a generation-2 bootstrap, and independent full-compiler occupancy
and native fixed points in both reuse modes (292 functions, 33,420 mapped
slots, 57,197 logical reads per layout). The two isolation variants were
validated by the matched output comparisons only. No full regression,
GCC, MSan or Windows run was performed for these rejected changes.

The unchanged dense baseline still has 724,268 computed-string site
executions on this graph. `emit_function` accounts for 335,274:
219,565 variadic concats, 108,859 integer formats, 3,482 binary concats,
3,163 joins and 205 slices. Fallthrough label formatting is already shared.
Attribute further optimization to specific executed sites rather than
adding another speculative managed-string cache. Retain the original
emitter, runtime ABI and default ownership policy.
