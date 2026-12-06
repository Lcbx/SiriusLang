# Computed string allocation profile and parser token comparisons

The [static literal experiment](../static_literals/README.md) eliminated
2,868,753 heap literal allocations on the preceding compiler graph. To assess
remaining opportunities, classify its existing escape-report sites by the
actual string operations emitted at their MIR labels. This identifies primary
explicit string creations, not hidden helper allocations or peak heap bytes.

## Reproduction

Use the preceding source graph (`33be766`, or the preceding project archive)
as the baseline; the current source graph is the candidate. The same emitter
builds both hosts; the default workload is the baseline source graph. The
runtime is unchanged. For example, with Git history available:

```sh
mkdir -p .build/previous
git archive 33be766 src | tar -x -C .build/previous
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/previous/src --cc clang --repeats 5 --json .build/computed-strings.json
python tests/test_rewrite_parser_state.py
python tests/test_rewrite_escape.py
```

The runner emits ordinary and escape-annotated C and verifies that stripping
annotations does not change it. It counts native site executions with the
existing escape instrumentation, groups computed-string sites by native
constructor, and records the function and logical instruction position of each.
Unknown operation shapes fail classification. A separate static-literal host
profile must eliminate exactly the counted literal executions without changing
any non-string runtime counters. Both host revisions translate the same source
and must reproduce identical C, including the timed invocations. Timings use
separate uninstrumented executables, serial alternating order and verification
outside the measured interval; these are descriptive medians, not statistical
confidence intervals. The runner records source and runtime digests.

## Results

[Clang 17 `-O2` raw report](linux-clang17-O2.json) and
[GCC 14.2 `-O2` raw report](linux-gcc14-O2.json), Linux x86-64.
The operation counts, runtime counters and peak live buffer counts agree
exactly across the two toolchains.

| Computed string operation | Baseline executions | Candidate executions |
| --- | ---: | ---: |
| Slice | 944,084 | 378,321 |
| Variadic concatenation | 335,117 | 335,117 |
| Integer formatting | 234,344 | 234,344 |
| Binary concatenation | 56,850 | 56,850 |
| Join | 9,072 | 9,072 |
| Boolean/optional formatting (`from_utf8`) | 0 | 0 |
| Total | 1,579,467 | 1,013,704 |

`parser.text` and `parser.next_text` accounted for 610,969 slice executions;
`semantic.name` accounted for another 287,903. The parser's comparisons now
use the source span directly, with length rejection before byte comparison.
The helper needs no token text cache or change to lexical offsets, MIR or the
runtime. Text materialization remains for cases requiring actual string values.
The parser's two original functions now account for only 45,206 slices.

| Matched ordinary translation | Baseline heap | Candidate heap | Baseline pooled | Candidate pooled |
| --- | ---: | ---: | ---: | ---: |
| Allocator calls | 5,845,972 | 5,280,209 | 2,977,219 | 2,411,456 |
| Heap strings created/freed | 4,448,234 | 3,882,471 | 1,579,481 | 1,013,718 |
| Heap string retains | 1,031,337 | 1,031,337 | 898,438 | 898,438 |
| Peak live buffers | 46,889 | 46,889 | 45,264 | 45,264 |
| Median seconds, Clang 17 `-O2` | 0.4942 | 0.4932 | 0.4672 | 0.4439 |
| Median seconds, GCC 14.2 `-O2` | 0.5686 | 0.5130 | 0.4956 | 0.4896 |

Exactly 565,763 allocations and matching releases/frees are eliminated in
either ABI. All other measured counters, including reallocation, array and
dictionary retain/release, clone and copied-element counts, are unchanged.
Literal site executions are unchanged (2,868,753). Allocation reduction is
9.7% in the heap build and 19.0% with static pooling; both changes together
eliminate 58.8% of the original heap build's allocator calls. This is not a
peak-byte measurement: object-count high water is unchanged. Clang timings
show no material heap-host speedup and a roughly 5% pooled-host improvement;
GCC shows roughly 10% heap-host improvement and a small pooled-host difference.
Run-to-run variation and concurrent validation during the Clang benchmark make
small elapsed-time differences uncertain. Allocation counts are the primary
retention criterion. The new allocation budget is independent
of timings: at 256 repetitions of the parser-state fixture, string creations
fall from 707,709 to 530,549 while array and string retains and clone counts
remain unchanged. Existing arena and scope fingerprints must still match.

The remaining profile motivates inspecting name materialization and repeated
C emission formatting/assembly. General substring views would change the
runtime representation and lifetime model and are not necessary for this
optimization. The string ABI and ownership policy defaults remain unchanged.
