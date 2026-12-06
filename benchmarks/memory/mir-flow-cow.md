# Decoded-flow copying and generic ID remapping

## Method

Linux x86-64, Clang 17 `-O2`, ordinary runtime. All matched host comparisons
compile the source graph of the preceding revision (the body-lifetime
optimization), not their own changed source graph. The reports record source,
host and runtime hashes. Each profile is repeated, reconciled, and checked
against the reference C output. Dense and combined cleanup are measured.
Independent clone-site attribution uses `-O0`; its logical copy bytes count
cloned occupied elements times stride, not allocator movements or RSS.
One-byte heap differences in equal-peak experiments reflect argv lengths.

## Retained flow handoff

Identity-borrow canonicalization reads its progressively updated flow rows
once aliases are resolved. Scalar scheduling takes the existing
`CanonicalBorrows` pair and updates its nested arrays directly. This lets
inferred consuming calls and local last-use transfer avoid retaining a
second flow array; no new language semantics or runtime primitive is used.
An initial split-field return variant failed to alter the inferred convention;
a sparse field-path rewrite variant added 42 generic allocations without
reducing copies. Both were reverted.

| Dense metric | Before | Flow handoff |
| --- | ---: | ---: |
| Generic clones | 3379 | 3148 |
| Elements copied | 1014731 | 913520 |
| Logical bytes copied | 37329402 | 30163346 |
| Payload allocations | 47570 | 47339 |
| Peak heap bytes | 26949738 | 26949737 |

Combined mode clones: 3380 to 3149; elements: 1093791 to 959507.
The largest remaining measured clone lineage is the parser's `node` array
(16,886,520 logical bytes); the identity instruction array and field-path
rewrites also remain visible. Snapshot regressions retain the raw and
elaborated input modules while checking rewrites.

## Exact capacity experiment (not adopted)

`decode_body` knows its instruction count. In a temporary C host, reserve
that number of flow records when constructing the empty array. No logical
elements are initialized, and a zero count allocates no payload. The helper
uses the existing zeroing allocation routine for backing storage. Both hosts
use the same temporary runtime copy; the normal runtime and generated ABI
are unchanged. The site/count register must be independently inspected;
the tool's syntactic checks do not prove dominance or count liveness.

| Metric | Dense before/after | Combined before/after |
| --- | ---: | ---: |
| Generic growth requests | 81235 / 74728 | 104994 / 95519 |
| Generic resize request bytes | 248410572 / 187051596 | 340343832 / 238557144 |
| Peak requested heap | 26949738 / 26949737 | 26949753 / 26949752 |

No change in CoW copying. Five ordinary timing samples per configuration
show mixed results with concurrent test activity; no speedup is established.
Resize request volume is not actual allocator copy volume. A new source-level
capacity API is not justified by this isolated experiment alone.

## Remaining peak and retained generic remap change

The temporary label profiler identifies the first maximum in
`ir.owned_function`, function 40 PC 19 (empty i64 array), called directly
from `lower.lower_graph`, function 213 PC 1987, in both modes. Inspection of
the C call and Sirius source confirms the final generic ID remap retained
all compacted bodies while building a second generation. The profiler records
most recent MIR labels and the label at function entry, not a full call stack;
post-call allocations can inherit stale labels.

With the complete ID map, validate every call target as before, but update
only calls whose IDs change and replace only changed function rows. Preserve
body metadata, function order and the original all-owned convention. No
instruction is re-lowered. The preceding specialization pass is unchanged.

| Metric | Dense before/after | Combined before/after |
| --- | ---: | ---: |
| Peak heap bytes | 26949738 / 22510433 | 26949753 / 24325413 |
| Independent generic payload peak | 24307264 / 19106312 | 24307264 / 21009368 |
| Generic payload allocations | 47339 / 47046 | 54387 / 54094 |
| Generic growth requests | 81235 / 79632 | 104994 / 103391 |
| Generic resize request bytes | 248410572 / 236234572 | 340343832 / 328167832 |

The comparison isolates this change after the flow handoff. CoW clone and
copied-element counters are unchanged. Both output modes are byte-identical.
The overall default peak reduction for this iteration is 16.5%, combined
9.7%. No timing claim is made for retained changes.

The final host profile locates the new dense peak at `ir.prune` (PC 673,
array payload; entry from `lower.lower_function` PC 4610), and the combined
peak at `ir.stable_loan` (PC 247, i64 array; entry from `ir.borrow_function`
PC 226). These labels are diagnostic leads, not proof of the complete set of
retained owners. See `mir-heap-peak-after-clang17-O2.json`. The earlier
specialization worklist and the largest parser clone lineage are separate
remaining candidates. No ownership policy was promoted.

## Reproduction

Use the preceding revision as `../before`, current sources as `.`. The
intermediate flow-only host is obtained by reverting just the `src/lower.sirius`
change and regenerating the seed in a separate checkout.

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after ../flow-only/bootstrap/compiler.c --source ../before/src --repeats 0 --policy dense --policy combined --json .build/flow.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../flow-only/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --policy dense --policy combined --json .build/remap.json
python tools/benchmark_rewrite_flow_capacity.py --cc clang --host ../before/bootstrap/compiler.c --source ../before/src --function 72 --pc 65 --count-slot 6 --repeats 5 --json .build/capacity.json
python tools/profile_rewrite_heap_peak.py --cc clang --host ../before/bootstrap/compiler.c --source ../before/src --json .build/peak.json
python tools/profile_rewrite_heap_peak.py --cc clang --host bootstrap/compiler.c --host-source src --source ../before/src --json .build/peak-after.json
```

Raw reports: `mir-flow-cow-clang17-O2.json`,
`mir-flow-clone-sites-clang17-O0.json`, `mir-flow-capacity-clang17-O2.json`,
`mir-heap-peak-label-clang17-O2.json`, `mir-lowering-remap-clang17-O2.json`.
The clone-site reports refer to generated C line numbers of their respective
hosts; the original path was the working source tree before edits, which
contained the same bytes as the frozen workload.
