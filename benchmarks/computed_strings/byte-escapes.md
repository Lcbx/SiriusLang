# Packed byte escapes in C emission

Follow-up to [semantic token comparisons](semantic-names.md), with `85f5966`
as the baseline and matched workload. Ordinary and static-literal C emission
both preserve the byte-exact `\\ooo` representation of every string byte.
The old emitter formatted a padded decimal integer, sliced its digits and
concatenated a backslash for each byte. The candidate builds a packed 1 KiB
string containing the 256 four-character escapes once per emission with
string support, and slices it at `byte * 4`. Unlike an array of managed
strings, this does not add a per-byte retain for sharing cached strings.
It still creates one temporary slice per byte. No runtime or ABI change.

## Reproduction

```sh
mkdir -p .build/previous-byte-escapes
git archive 85f5966 src | tar -x -C .build/previous-byte-escapes
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/previous-byte-escapes/src --cc clang --repeats 7 --json .build/byte-escapes.json
python tests/test_rewrite_string_emission.py
python tests/test_rewrite_static_literals.py
```

[Raw matched Clang 17 `-O2` report](byte-escapes-linux-clang17-O2.json),
Linux x86-64. The same source graph is translated by both compiler revisions;
every profile and timed run reproduces identical ordinary C. Separate
uninstrumented timing builds use seven serial alternating runs per host.
Other validation completed before the timing phase.

| Metric | Baseline | Candidate |
| --- | ---: | ---: |
| Executed `c_bytes` integer formats | 27,793 | 0 |
| Executed `c_bytes` binary concats | 27,793 | 0 |
| Executed `c_bytes` slices | 27,793 | 27,793 |
| Total computed string sites executed | 778,064 | 722,479 |
| Total literal sites executed | 2,654,053 | 2,626,269 |
| Allocator calls, heap literals | 4,833,080 | 4,749,711 |
| Allocator calls, pooled literals | 2,179,027 | 2,123,442 |
| String retains, heap literals | 1,028,903 | 1,028,903 |
| String retains, pooled literals | 894,837 | 894,837 |
| Peak live buffers, heap literals | 46,931 | 46,932 |
| Peak live buffers, pooled literals | 45,299 | 45,300 |
| Median elapsed ms, heap literals | 470.9 | 462.2 |
| Median elapsed ms, pooled literals | 454.2 | 445.6 |
| Native binary bytes, heap literals | 1,007,472 | 1,011,568 |
| Native binary bytes, pooled literals | 1,029,584 | 1,029,752 |

The 55,585 fewer computed allocations are exactly two removed computations
per encoded byte, less one table assembly. Removing 27,793 backslash literals
and adding nine literal constructions (eight table chunks and the initial
empty binding) accounts for the additional 27,784 heap allocations saved.
String release/free counts fall by the same amount as creation counts. All
other measured counters, including retains, reallocation, collection and
CoW operations, are unchanged within each ABI. The table adds one live
backing object at peak; this is not a reduction in peak heap bytes. The fixed
setup cost may outweigh savings for very small inputs, which were not timed.
The two timing medians are about 1.9% lower but individual runs overlap;
treat the allocation elimination, not a guaranteed speedup, as established.
A second toolchain performance matrix was not run.

The byte fixture checks every byte value that can occur in valid UTF-8 (243
values) against Python's independent octal encoder and executes native
programs under ARC audit; the ordinary fixture covers six ownership policies.
The static-literal regression also verifies the exact pooled representation.
The other 13 byte values are not valid UTF-8 source bytes. The preceding
compiler graph produces identical C under all six policies, ordinary and
pooled. Both pooled reused compiler graphs pass independent occupancy checks
and reproduce their native fixed points. Defaults remain unchanged.

The residual explicit computed-string total is 722,479. The largest functions
are `emit_c.emit_function` (335,163) and `emit_c.slot_layout` (116,463), with
`emit_c.storage_prefix` another 20,550. Next investigate reuse of formatted
storage prefixes and names, measuring sharing/retain costs separately from
allocation counts. Do not introduce a general string cache without evidence.
