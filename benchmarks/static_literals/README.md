# Static immutable string literals (experimental)

The preceding [escape benchmark protocol](../escape/README.md) found that string constants
accounted for nearly all fixed, noncyclic, caller-independent shortlisted
allocation sites. Unlike a frame region, immutable literal storage can safely
outlive a frame and can eliminate allocations even for escaping values.

This experiment adds a deterministic, deduplicated pool to native emission
(`--static-literals`), and a separate C11 descriptor ABI
(`SIRIUS_STATIC_STRINGS`). Both flags are opt-in. The normal flexible-array
string representation and all ownership-policy defaults are unchanged.
See [runtime contracts](../../runtime/README.md#experimental-static-string-abi)
and [language implementation](../../docs/LANGUAGE_IMPLEMENTATION.md#static-string-literal-pool-experimental).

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
