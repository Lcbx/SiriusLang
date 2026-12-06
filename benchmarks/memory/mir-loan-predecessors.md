# Pruning and loan predecessor storage

## Method

Linux x86-64, Clang 17 `-O2`, ordinary runtime. Both host versions compile
exactly the previous revision's source graph. The existing lifetime benchmark
runs each profile twice, checks deterministic counters, reconciles the
allocation ledger and requires identical generated C within each policy.
These are requested heap bytes, not RSS. No timing samples were taken.
Source/host/runtime hashes and raw counters are in the adjacent JSON reports.
A one-byte difference in an otherwise equal peak is argv length.

## Rejected pruning experiment

The dense-mode peak previously occurred at `ir.prune` while appending the
surviving instruction array. Its input is already owned (generated C transfers
it from `lower.lower_function`); the overlap is not a borrowed caller copy.
Lowering first remaps arena slot IDs and parser jump targets, then prunes
unreachable structural instructions. The experiment computed reachability
before remapping slots, composed the parser-start map with the survivor-PC
map, and emitted surviving instructions directly. It also replaced separate
visited and remap rows by one ID map and walked implicit fallthrough directly.
This still retains two instruction arrays, with additional mapping data live
while materializing remapped operands. The dense peak grew; the variant was
reverted, including its temporary regression. No new runtime or language
primitive was introduced.

| Dense metric | Previous host | Fused prune |
| --- | ---: | ---: |
| Peak heap | 22510575 | 22654607 |
| Generic payload allocations | 47037 | 46453 |
| Generic payload growth requests | 79626 | 76408 |
| Generic resize request bytes | 236556332 | 224244812 |

Combined peak: 24325310 / 24325309 bytes. CoW counts are unchanged in both
modes. Output is byte-identical. Independent bootstrap generation converged
at generation 2; `test_rewrite_compiler.py` passed (120 valid, 144 invalid,
47 ARC-audited output ownership cases, 28 arithmetic traps, direct IR).
The lower cumulative resize request volume is not actual allocator copy
volume. The retained revision leaves pruning unchanged. The rejected host
hash and measurement are in `mir-prune-fused-experiment-clang17-O2.json`.

## Retained loan predecessor storage

`borrow_facts` previously allocated one i64-array row for every instruction,
even when it had only its ordinary fallthrough predecessor. This happens in
both inference and explicit loan verification. First, replace the rows by
`FlowSlots`, the existing packed representation for up to three 20-bit IDs,
with a full-width array fallback. This preserves order, repeated edges and
arbitrary fan-in/PC width. The packed-per-PC intermediate host removes the
short-lived empty/singleton allocations but increases the generic row stride.
The final host stores rows only at basic-block entries. The existing
`block_boundaries` partition marks every explicit successor, branch
fallthrough and instruction after a terminator. For a non-entry PC there is
exactly one predecessor (`pc - 1`). At block entries preserve both explicit
edges and incoming fallthrough in their original order, including a self-loop
at a block entry. Reuse supplied block IDs when available, otherwise compute
the existing partition once. There is no new CFG recomputation per loan.

The backwards proof still visits instruction points; it must not skip owner
writes, consumes, lexical exits, uses of descendants or the implicit entry
path. No lifetime rule or ownership policy changes. The test driver constructs
a join with four incoming edges (three jumps and one fallthrough), verifies
inference for a stable loan, and mutates the owner separately on each path.
Each mutation must prevent inference and reject an explicitly asserted loan.
Existing tests cover sibling branches, loops, refreshes, non-textual dominance,
transitive reads, lexical lifetimes, and packed operand width fallback.

| Metric | Dense before | Dense after | Combined before | Combined after |
| --- | ---: | ---: | ---: | ---: |
| Peak requested heap | 22510575 | 22510574 | 24325310 | 24041861 |
| i64 allocations | 1236885 | 807872 | 2099214 | 1460969 |
| i64 clones | 403252 | 185295 | 632355 | 308689 |
| i64 elements copied | 6788683 | 6780689 | 10264979 | 10254426 |
| i64 retain calls | 2750211 | 2117310 | 4986449 | 4088140 |
| i64 fresh requested bytes | 86324264 | 74225464 | 136201608 | 118217304 |
| Generic payload growth requests | 79626 | 77771 | 103379 | 101117 |
| Generic resize request bytes | 236556332 | 232656972 | 328331896 | 322302904 |

The packed-per-PC intermediate peak was 22510574 / 24156549. It eliminated
exactly the same number of i64 allocations and clones as the final variant,
but increased generic resize request bytes to 241505740 / 335867960.
Restricting packed storage to block entries avoids that tradeoff and reduces
the combined peak by a further 114688 bytes. The final combined peak reduction
is 283449 bytes (1.17%); dense peak is unchanged. The independent generic
payload peaks and generic CoW copy counts are unchanged. The large clone-count
reduction is mostly elimination of tiny rows: i64 copied elements decrease
by only 7994 / 10553, not by half. No speedup is established by these counters.

The final peak locator still identifies `ir.prune` (dense, PC 673, caller
`lower.lower_function` PC 4610) and `ir.stable_loan` (combined, PC 255,
caller `ir.borrow_function` PC 226). The recorded allocation is an i64
worklist growth in the latter. These labels identify allocation sites, not
a complete retained-owner graph. The next steps are the remaining pruning
overlap, the backwards traversal worklist, or the largest parser clone lineage.

## Reproduction

Use the preceding project ZIP unpacked as `../before`, current sources as `.`.
The intermediate packed-only variant stores one `FlowSlots` row per PC,
indexes it by successor PC in `borrow_facts` and iterates that row by PC in
`stable_loan`, without the block-entry restriction. The rejected prune variant
is not part of the production compiler.

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --policy dense --policy combined --json .build/loan-predecessors.json
python tools/profile_rewrite_heap_peak.py --cc clang --host bootstrap/compiler.c --host-source src --source ../before/src --json .build/loan-peak.json
python tools/generate_bootstrap.py --cc clang --check
python tools/test_all.py --cc clang --match test_rewrite_borrows --match test_rewrite_loan_mir --match test_rewrite_slot_occupancy --match test_rewrite_compiler_audit --match test_rewrite_lexical --match test_rewrite_bootstrap --match test_rewrite_early_drops --match test_rewrite_ownership_ir --match test_rewrite_scalar_projection --match test_rewrite_generics
```

Raw reports: `mir-prune-fused-experiment-clang17-O2.json`,
`mir-loan-packed-pred-clang17-O2.json`, `mir-loan-block-pred-clang17-O2.json`,
`mir-loan-block-peak-clang17-O2.json`.
