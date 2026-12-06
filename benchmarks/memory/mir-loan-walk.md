# Direct backwards loan traversal

## Change

The cross-block path in `stable_loan` copied a read-history array by appending
its defining PC, then appended every unvisited predecessor to a cursor-based
queue. Processed entries remained allocated until the proof returned. Since
`BorrowFacts` already identifies implicit linear predecessors and explicit
block-entry edges, retaining these entries is unnecessary.

Read seeds directly from the history and separately check the definition,
sharing the same visited bitset throughout. Follow the linear predecessor
(or the first unvisited explicit predecessor) directly. Defer other incoming
edges on an explicit LIFO stack, with logical depth and reuse of popped cells.
The array's high-water length reflects pending alternatives rather than the
complete history of visits. Duplicate pending entries can occur at joins;
the visited test on retrieval prevents repeated instruction checks. Worst-case
pending storage still depends on the CFG, and the visited bitset still scales
with the instruction count. The local-block fast path is unchanged.

This changes traversal order, not the set of checked instructions: each seed
reaches the same reverse-reachable region with the defining PC as a stopping
point. All deferred paths are exhausted unless a check fails. The definition
itself is checked even when there are no reads. Owner writes, consumption,
mutation, lexical activity and the implicit entry predecessor are checked
before continuing, as before. No recursion, new language operation, runtime
primitive, change in ownership policy or approximation of lexical checks.

The extended `borrows_cfg_ir` driver exercises 24 successive diamonds, 32
reads on two separate paths, a long linear path and mutations on alternatives
and the later read path. It checks both inference and explicit loan rejection.
Existing cases cover repeated loop definitions, non-textual dominance, high
fan-in, stale loops and transitive reads. The native driver is ARC-audited.

## Matched measurement

Linux x86-64, Clang 17 `-O2`, ordinary runtime policy. Both hosts compile the
previous revision's exact source graph. The existing benchmark runs each
profile twice, reconciles the allocation ledger, checks deterministic counters
and requires byte-identical generated C for each policy. This is requested
heap, not RSS. No timing samples were taken.

| Metric | Dense before | Dense after | Combined before | Combined after |
| --- | ---: | ---: | ---: | ---: |
| Peak requested heap | 22530037 | 22530036 | 24119786 | 24079769 |
| i64 allocations | 808730 | 808730 | 1462514 | 1462514 |
| i64 growth requests | 161083 | 156654 | 206581 | 201330 |
| i64 fresh requested bytes | 74262368 | 74082664 | 118279824 | 118094664 |
| i64 resize request bytes | 70873704 | 61677896 | 101795968 | 87960856 |
| i64 CoW clones | 185439 | 183500 | 308915 | 306850 |
| i64 copied elements | 6782687 | 6762163 | 10257522 | 10236442 |
| Generic payload peak | 19122792 | 19122792 | 21081464 | 21081464 |

The dense peak is unchanged (one-byte argv difference); combined peak drops
by 40017 bytes (0.17%). The i64 resize request volumes decrease by 9195808
bytes (13.0%) and 13835112 bytes (13.6%), respectively. Counts of i64 fresh
allocations and generic allocation/copy metrics remain unchanged. Actual
allocator copy volume is not measured by resize request sizes. Keep the
change for reduced worklist growth and read-history copies, not a large
peak saving or established speedup.

The peak locator now identifies `ir.prune` PC 673 (caller
`lower.lower_function` PC 4610) in dense mode and `ir.expand_borrow_reads`
PC 60 (caller `ir.borrow_function` PC 247) in combined mode. The latter is
an i64 append in the expanded read histories. It is an allocation site,
not a complete retained-owner graph. Investigate sharing of the direct
and expanded read histories before assuming the append itself is the problem.

## Reproduction

Unpack the preceding project archive as `../before`. Current sources are `.`.
The raw reports include source, runtime and host hashes, counts and output
hashes. The peak instrumenter uses different executable/output path lengths,
so its absolute peak may differ slightly from the matched benchmark.

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --policy dense --policy combined --json .build/loan-walk.json
python tools/profile_rewrite_heap_peak.py --cc clang --host bootstrap/compiler.c --host-source src --source ../before/src --json .build/loan-walk-peak.json
python tools/generate_bootstrap.py --cc clang --check
python tools/test_all.py --cc clang --match test_rewrite_borrows --match test_rewrite_loan_mir --match test_rewrite_slot_occupancy --match test_rewrite_compiler_audit --match test_rewrite_lexical --match test_rewrite_bootstrap --match test_rewrite_early_drops --match test_rewrite_ownership_ir --match test_rewrite_scalar_projection --match test_rewrite_generics
```

Raw reports: `mir-loan-walk-clang17-O2.json`,
`mir-loan-walk-peak-clang17-O2.json`.
