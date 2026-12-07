# Ownership-aware ordinary binary64 array reuse

## Implementation

The existing verified homogeneous numerical DAG planner now prefers an owned
array parameter for `Array[f64]`, just as for `Array[i64]`. No new type, MIR
instruction, array representation or ownership convention is introduced.
Whole functions and outlined ordinary-array regions use the same path. The
first contributing array parameter is preferred; other inputs can be owned
when independently required by the inferred or explicit ABI.

All shape checks run in original operation order before transferring or writing
an input. A contributing owned input is eligible only when its length equals the
final length, it is unique, and its handle is distinct from every other array
parameter (even an unused one). The generic runtime already exposes
`s_array_is_unique`; the new internal `s_array_f64_unique_data` accessor also
checks uniqueness and ordinary trivial-cell layout before returning a writable
span. The output takes the original credit and the owned parameter root is
cleared. Previously captured read spans remain valid through the output credit.
Each full-length input cell is read before the corresponding output store;
expanding singleton inputs cannot be reused. No growth or length change occurs.
All other inputs keep their original ownership contract. Fresh allocation is
used when the guards fail. `SIRIUS_ARRAY_FRESH_RESULT` forces that path without
changing the ABI. Empty arrays with deferred payload allocation are supported.

Strict floating arithmetic is unchanged: no reassociation, implicit FMA or
new division fusion. The independent slot and loan audit tools still select
and validate the retained ordinary MIR reference, not the native spans;
native roots are checked directly by exact ARC. Their envelope grammar has
been extended narrowly to accept the guarded generic-array transfer.
Floating consuming SoA column wrappers are not implemented in this change;
retained column projections can still prevent reuse.

## Matched measurement

Linux x86-64, Clang 17 `-O2 -ffp-contract=off`, baseline ISA, 262,147 elements,
32 transformations (`a = a * 3.0 + b - 1.0`), one retained snapshot. Nine
rotating end-to-end wall-clock repetitions, unpinned; no regression tests
were running during the measurement. The actual preceding fused compiler and
current compiler outputs link the same runtime. All checksums match the
independent Python binary64 calculation. Scalar disables loop and SLP
vectorization. The fresh variant uses the current compiler and forces fresh
results, so it isolates the reuse decision without changing the inferred ABI.

| Workload | Previous fused ms | Current unfused ms | Fused fresh ms | Fused scalar ms | Fused auto ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Equal length | 27.648 | 43.863 | 27.880 | 20.901 | 22.283 |
| Singleton | 20.687 | 36.452 | 20.962 | 16.308 | 16.206 |

Relative to the actual preceding compiler, fused auto is 1.24x and 1.28x
faster respectively. Relative to the forced-fresh variant it is 1.25x and
1.29x faster. Width-two vectorization with interleaving is reported for the
contiguous loop; the scalar equal-length result is faster than the auto build.
These are end-to-end results including array construction, not isolated SIMD
throughput. No new vectorization technique is claimed.

| Workload | Previous/fresh peak bytes | Reuse peak bytes | Previous/fresh array creations | Reuse creations |
| --- | ---: | ---: | ---: | ---: |
| Equal length | 12,583,184 | 10,485,952 | 34 | 3 |
| Singleton | 8,388,888 | 6,291,656 | 34 | 3 |

Both workloads eliminate 31 of 32 numerical result allocations; the initial
snapshot still forces the first result allocation. Cumulative requested
`array_data` allocation bytes (excluding resize requests) fall from 67,109,648
to 2,097,192. The retain count (one), growth requests and zero CoW clones are
unchanged. These are requested backing bytes, not RSS. Raw evidence:
`f64-reuse-array-clang17-O2.json` (runtime header hash predates a subsequent
comment-only clarification of the writable span contract).

## Allocation budget investigation

The preceding compiler fails both `test_rewrite_parser_state.py` and
`test_rewrite_semantic_arena.py`; neither budget is changed here. Both drivers
run the parser, and `expression` attempts multiple built-in name comparisons
for most primary expressions. `matches` compares spans without slicing, but
under the default heap-literal ABI each comparison argument is itself a
string creation. The added numeric conversion comparisons contribute even
for tokens whose width cannot match `f64` or `i64`. An initial experiment
with only the conversion width gate made the first failing cases pass but
left larger cases above budget (parser n=32: 68,104 vs 67,900; semantic
n=128: 24,363 vs 24,180). This identifies avoidable primary-dispatch work,
not a failure in arena CoW or a reason to raise the budgets. The exact
historical introduction of all excess allocations was not bisected.

The final parser computes the head token width once and skips impossible
builtin spellings for `arguments`, `read_text`/`write_text`, `len`/`str` and
`f64`/`i64`. The full span equality check and call syntax test remain necessary
for possible matches. Matched driver profiles with the original heap-literal
ABI and exact ARC, using the preceding compiler/source graph and the current
compiler/source graph (all arena fingerprints unchanged):

| Driver | n | Previous strings | Current strings | Unchanged budget |
| --- | ---: | ---: | ---: | ---: |
| Parser | 1 | 2,824 | 2,574 | 2,800 |
| Parser | 32 | 69,970 | 63,148 | 67,900 |
| Parser | 64 | 139,282 | 125,676 | 135,100 |
| Parser | 128 | 277,906 | 250,732 | 269,500 |
| Parser | 256 | 555,154 | 500,844 | 538,300 |
| Semantic | 1 | 622 | 588 | 685 |
| Semantic | 32 | 6,481 | 6,137 | 6,420 |
| Semantic | 128 | 24,625 | 23,321 | 24,180 |

The preceding profiles continue after the failed string budget assertion only
to collect all sizes; all other test assertions remain active. The current
unmodified tests pass, including diagnostic cases, scope and arena hashes,
and CoW/retain budgets. No global compiler-time speedup is inferred from these
counter measurements.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang SIRIUS_TEST_SANITIZERS=1 python tools/test_all.py --match '*f64*' --match '*array_reuse*' --match '*parser_state*' --match '*semantic_arena*'
python tools/benchmark_array_fusion.py --cc clang --cell f64 --region array --compare-reuse --previous-fused-compiler /path/to/previous/compiler --json .build/f64-reuse.json
```

The new direct ABI probe verifies audit allocation identity and backing span
identity for unique, shared, borrowed, aliased, singleton and empty cases,
including forced-fresh and lazy-empty variants. A trap exit handler checks
that a mismatched input was not modified. The existing strict floating fusion
suite covers all six ownership policies, independent reference and native
ARC, and IEEE edge cases. Clang ASan/UBSan and generation-2 fixed point pass.

The full 95-script Clang regression inventory was run in four disjoint batches:
94 passed on the first run; the layout check ran while this report was being
written and failed on its not-yet-created link target. It passed once the
report existed. Both budget tests passed without modification. The independent
bootstrap regression and whole compiler-process ARC self-compilation/fault
controls passed. GCC 14.2 native strict floating fusion and reuse probes also
passed with ASan/UBSan, using the Clang-built current Sirius compiler. The GCC
probe initially encountered an unused generated helper after replacing `main`;
marking that helper as used in the test probe resolved the warning, and the
corrected probe passed under both C compilers. Independent GCC bootstrap,
Windows, and MemorySanitizer were not run. No interpreter is required by the
current compiler pipeline.
