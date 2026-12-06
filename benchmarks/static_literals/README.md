# Static immutable string literals (experimental)

The preceding [escape report](../escape/README.md) found that string constants
accounted for nearly all fixed, noncyclic, caller-independent shortlisted
allocation sites. Unlike a frame region, immutable literal storage can safely
outlive a frame and can eliminate allocations even for escaping values.

This experiment adds a deterministic, deduplicated pool to native emission
(`--static-literals`), and a separate C11 descriptor ABI
(`SIRIUS_STATIC_STRINGS`). Both flags are opt-in. The normal flexible-array
string representation and all ownership-policy defaults are unchanged.
See [runtime contracts](../../runtime/README.md#experimental-static-string-abi)
and [compiler internals](../../docs/COMPILER_INTERNALS.md#static-string-literal-pool-experimental).

## Reproduction

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_static_literals.py --compiler .build/sirius --cc clang --repeats 5 --rss --json .build/static-literals-clang.json
python tools/benchmark_rewrite_static_literals.py --compiler .build/sirius --cc gcc --repeats 5 --cases compiler --rss --json .build/static-literals-gcc.json
python tests/test_rewrite_static_literals.py
```

The three matched builds are the original flexible-array heap ABI, the
experimental pointer descriptor with **all** literals still allocated on the
heap, and the same descriptor with pooled static literals. Heap strings
continue to use a single allocation; the experimental descriptor costs one
additional machine word. The heap-only descriptor control isolates the cost
of the extra pointer and sentinel checks from allocation elimination.

The runner checks ordinary heap emission against the stripped escape report,
counts actual baseline heap-site executions, and verifies that the pooled
profile eliminates exactly the executed literal allocations from `string_new`,
`string_free`, and `alloc_calls`. It requires all other non-string counters to
match (including reallocation and CoW). Static retain/release are no-op and
not counted as heap transitions. Remaining site counts are the baseline
execution counts with literal sites removed; this does not refine escape
precision or prove any region lifetime. No pool descriptors are counted as
heap objects. Peak live buffers are object counts, not bytes.

Timings use separate ordinary uninstrumented executables on a matched source
module graph, rotating run order serially. Time includes process launch and
native output writing but excludes output file verification. Each compiler
build must reproduce both the ordinary and pooled reference C byte for byte.
RSS is sampled separately with GNU time for the ordinary output request. Raw
sample distributions, binary sizes, site counts and counter totals are
included in the JSON reports; small timing differences are not statistically
established. Builds use `-O2`, default ownership policy, Linux x86-64.

## Allocation results

[Clang 17 raw report](linux-clang17-O2.json) and
[GCC 14.2 raw compiler report](linux-gcc14-O2.json).

The current compiler graph has 2,260 literal sites and 918 distinct literals
(total literal payload including terminators: 21,954 bytes). The static table
has another 918 headers (nominally 22,032 bytes at three 64-bit words per
header, excluding alignment, relocations and C toolchain merging). All 2,260
heap-constructor sites are replaced with pool addresses. This includes empty
strings and values containing NULs.

| Compiler ordinary output request | Flexible heap | Descriptor heap | Static pool |
| --- | ---: | ---: | ---: |
| Allocator calls | 5,845,972 | 5,845,972 | 2,977,219 |
| Reallocation calls | 240,073 | 240,073 | 240,073 |
| Heap strings created/freed | 4,448,234 | 4,448,234 | 1,579,481 |
| Heap string retains | 1,031,337 | 1,031,337 | 898,438 |
| Heap string releases | 5,479,571 | 5,479,571 | 2,477,919 |
| Peak live heap buffers | 46,889 | 46,889 | 45,264 |

Exactly 2,868,753 heap allocation/free pairs are eliminated (49.1% fewer
allocator calls, 64.5% fewer heap string creations). The i64 array, generic
array and dictionary allocation, retain/release, growth and CoW counts are
unchanged. This is allocation elimination, not work shifted to a region.

| Workload, n=1,024 | Original allocator calls | Static pool allocator calls |
| --- | ---: | ---: |
| Scratch | 8,192 | 6,144 |
| i64 array | 1 | 1 |
| Record array | 3 | 2 |
| i64 dictionary | 1,034 | 1,034 |
| Record dictionary | 1,035 | 1,034 |
| Shared array | 1,025 | 1,025 |
| Shared dictionary | 526,858 | 526,858 |
| Nested aggregate | 3 | 2 |

## Native performance

Median of five uninstrumented translations (seconds), with actual emitted C
compared byte for byte after every run:

| Toolchain | Running compiler string ABI | Ordinary output | Static output |
| --- | --- | ---: | ---: |
| Clang 17 | Flexible heap | 0.4886 | 0.4747 |
| Clang 17 | Descriptor heap | 0.5043 | 0.4700 |
| Clang 17 | Static pool | 0.4413 | 0.4625 |
| GCC 14.2 | Flexible heap | 0.5525 | 0.5328 |
| GCC 14.2 | Descriptor heap | 0.5516 | 0.5325 |
| GCC 14.2 | Static pool | 0.4844 | 0.5232 |

For identical ordinary output, the pooled compiler takes 9.7% less time with
Clang and 12.3% less with GCC. The descriptor-only control is 3.2% slower
with Clang and effectively unchanged with GCC; these small differences are
not independently statistically significant. Static output request timings
are noisier and do not establish an emitter-speed improvement.

| Toolchain | Flexible heap RSS (KiB) | Descriptor heap RSS | Static pool RSS | Flexible binary bytes | Pooled binary bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clang 17 | 39,172 | 39,384 | 39,272 | 999,208 | 1,017,232 |
| GCC 14.2 | 39,440 | 39,656 | 39,576 | 1,254,216 | 1,263,936 |

Ordinary compiler C is 5,168,848 bytes, pooled compiler C 5,154,241 bytes.
This is a 14,607 byte reduction; the native executable still increases in
size. These results are specific to the measured source graph and toolchains.

The observed allocator savings do not translate into a corresponding RSS
reduction. Static storage is not free, and the extra heap descriptor word
may change allocator size classes. Neither peak live heap bytes nor total
reserved bytes has been measured. Native Windows execution remains untested.

## Residual workload and next decision

| Backing family | Explicit residual site executions | Runtime heap creations |
| --- | ---: | ---: |
| Computed strings | 1,579,467 | 1,579,481 |
| i64 arrays | 830,674 | 1,232,523 |
| Generic arrays | 43,728 | 47,083 |
| Dictionaries | 2,654 | 4,269 |

The previous restrictive shortlist now has only **1,654** executed array
creations (1,148 i64, 506 managed-element). Including cyclic sites gives
9,460 fixed, local, no-update residual executions. The synthetic scratch
workload still shows local temporaries in cycles; this is not evidence that
such temporaries dominate the compiler. A much stronger measured next target
is computed strings (about 1.58 million explicit creations), then i64 array
analysis/CoW pressure (401,849 clones unattributed to explicit constructors).

Retain the opt-in experiment. Before adopting the representation by default,
assess native Windows correctness and the extra heap word/branch cost on
other workloads. Do not retain two ABIs indefinitely if promotion is chosen.
Static literals do not establish region, `Shared[T]`, or mutable buffer
semantics. Investigate computed-string allocation sites before further region
implementation; region decisions still require bounded sizes/lifetimes and
heap/region byte measurements.
