# Logical comparison and C storage classification

`Dict[K,V]` now accepts direct `==`/`!=` with the same order-independent
helper previously used for nested dictionaries. Semantic checking, lowering
and typed MIR verification share `IR.structural_comparison_type`. Direct array
comparison is still reserved (D15); ordered comparisons and mismatched types
remain invalid. `OrderedDict` remains a separate deferred library collection.

The emitter's private `CStorage` enum classifies the existing C representations
independently of logical type identity. Type spelling, ownership and replacement
helper selection, generic array selection and physical slot grouping use it.
`bool` is distinct at value boundaries but uses a scalar word slot; inline
aggregates preserve exact type IDs. No size/offset computation, new layout,
new runtime ABI or ownership policy is introduced.

## Matched measurement

The before host is the preceding emission-lifetimes revision; both hosts
compile its exact source graph using the same runtime, Clang 17 `-O2`, Linux
x86-64. The profile tool checks deterministic counters and byte-identical
output for each policy. All six policies passed the comparison. Requested
heap peak changes by one byte (not a meaningful memory saving); all backing
allocation and resize counts remain identical in dense mode. Generic-array
retain/release pairs decrease by 384,230 in dense mode, reflecting reduced
classification work, not eliminated copies. CoW counters are unchanged.

| Policy | Peak bytes before | Peak bytes after | Generic retains before | After |
|---|---:|---:|---:|---:|
| Dense | 21,979,169 | 21,979,168 | 2,434,993 | 2,050,763 |
| Reuse | 21,979,181 | 21,979,180 | 2,491,724 | 2,047,356 |
| Conservative | 21,979,192 | 21,979,191 | 2,028,010 | 1,621,811 |
| Scope | 21,979,181 | 21,979,180 | 2,407,996 | 1,872,485 |
| Combined | 24,040,715 | 24,040,714 | 2,774,231 | 2,390,001 |
| Combined reuse | 24,485,445 | 24,485,444 | 2,830,962 | 2,386,594 |

An intermediate variant assembled replacement helper names in separate
`store_named` calls. On a matched intermediate equality-only source graph
this introduced 7,823 string allocations in dense mode. The retained version
preserves the original fused string concatenations. No timing improvement is
claimed; timings were not measured in the final profile.

Raw final report: `type-storage-classification-clang17-O2.json`.

## Validation

All 14 selected regression scripts passed with Clang 17, including the
independent generation-2 bootstrap, compiler-process ARC audit, loan audit,
physical slot occupancy, layout/documentation links and all collection
comparison cases. The full suite, GCC bootstrap, Windows, and optional
MemorySanitizer were not rerun. No experimental ownership policy was promoted.

## Reproduction

Unpack the preceding project revision as `../before`, then run:

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --policy dense --policy reuse --policy conservative --policy scope --policy combined --policy combined-reuse --repeats 0 --json .build/type-storage-classification.json
python tools/generate_bootstrap.py --cc clang --check
python tools/test_all.py --cc clang --match test_rewrite_equality --match test_rewrite_types --match test_rewrite_dictionaries --match test_rewrite_optionals --match test_rewrite_enums --match test_rewrite_unions --match test_rewrite_slots --match test_rewrite_aggregate_rewrap --match test_rewrite_static_literals --match test_rewrite_compiler_audit --match test_rewrite_slot_occupancy --match test_rewrite_loan_audit --match test_rewrite_bootstrap --match test_rewrite_layout
```
