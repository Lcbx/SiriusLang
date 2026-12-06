# Semantic token comparisons

Follow-up to the [parser token comparison experiment](README.md), using
`67a5aac` as the baseline source graph and workload. The runtime and ordinary
emission policy are unchanged. Reuse the same matched-workload benchmark:

```sh
mkdir -p .build/previous-semantic
git archive 67a5aac src | tar -x -C .build/previous-semantic
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/previous-semantic/src --cc clang --repeats 5 --json .build/semantic-names.json
python tests/test_rewrite_semantic_arena.py
python tests/test_rewrite_arrays.py
```

The semantic pre-intern pass scans token text for `Array` and `Dict` followed
by `[`, preserving the existing canonical type ID order. It now rejects
impossible name lengths before evaluating comparison literals and uses the
parser's existing span equality helper. Other equality-only name uses
(collection punctuation, a record-name diagnostic and explicit array
construction) share that helper. Names used as actual dictionary keys or in
qualified names and diagnostics still require materialization. There is no
new name cache or runtime representation.

## Matched allocation profile

[Clang 17 `-O2` raw report](semantic-names-linux-clang17-O2.json) and
[GCC 14.2 `-O2` raw report](semantic-names-linux-gcc14-O2.json), Linux x86-64.
All measured site executions, ownership counters and peak live buffer counts
agree exactly across both toolchains.
All timed and profiled invocations reproduce the same reference C.

| Metric | Baseline | Candidate |
| --- | ---: | ---: |
| Slice executions | 378,386 | 142,019 |
| Of which `semantic.name` | 288,130 | 51,763 |
| Literal-site executions | 2,869,303 | 2,652,537 |
| Computed string executions | 1,013,980 | 777,613 |
| Allocator calls, heap literals | 5,283,033 | 4,829,900 |
| Allocator calls, pooled literals | 2,413,730 | 2,177,363 |
| Peak live buffers, heap literals | 46,814 | 46,814 |
| Peak live buffers, pooled literals | 45,186 | 45,186 |

The 453,133 eliminated heap allocations consist of exactly 236,367 slices
and 216,766 literals. With pooling enabled only the slice reduction affects
allocation counts. Within each ABI all retain counters, collection counters,
reallocation counts, and other computed-string operation counts match. String
creation, release and free counts fall by the same number as allocator calls.
This establishes allocation elimination, not a reduction in peak live bytes.

The semantic-arena regression at 128 repetitions retains identical syntax
fingerprints and ownership/CoW counters while reducing string creations from
27,558 to 23,695. A new string allocation budget guards that improvement.
The array regression also covers equal-length near-matches to built-in names,
nested collection annotations in records, and interpolation token offsets.

## Timing and follow-up

| Host ABI | Clang 17, before / after (5 runs) | GCC 14.2, before / after (7 runs) |
| --- | ---: | ---: |
| Heap literals | 479.1 / 455.0 ms | 571.5 / 521.2 ms |
| Pooled literals | 426.5 / 456.3 ms | 482.2 / 497.5 ms |

Other validation overlapped the Clang timing phase. The GCC timing phase ran
after other validation completed. Both show a lower heap-host median but a
higher pooled-host median (3.2% for GCC); the small sample and mixed results
do not establish an unconditional speedup. Allocation counts are the primary
retention criterion. No change to the string ABI or ownership policy defaults.

The largest remaining function totals are `emit_c.emit_function` (334,980),
`emit_c.slot_layout` (116,367), and `emit_c.c_bytes` (87,899). In particular,
`c_bytes` formats octal digits using `str`, slices those digits, then concatenates
a backslash for each byte. A focused experiment can investigate table-driven
escaping and reuse of formatted names, preserving exact generated C and
embedded NUL/UTF-8 behavior. Measure allocation and retain effects rather than
assuming a cache improves performance.
