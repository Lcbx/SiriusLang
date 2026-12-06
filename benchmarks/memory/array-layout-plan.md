# Explicit C array layout plan

The C backend now derives a private `CArrayLayout` from each verified array
type as needed. Its element ID, C storage family and managed-element fact
are separate from canonical type identity. `array_storage` is the shared ABI
selector for array handles and array operations. `array_item_abi` centralizes
generic cell size/callback emission for construction and rewrap. Cell helper
generation, audit registration, length, checked and optional indexing,
append/set, fused field updates and nested equality consult the plan. Generic
checked reads also reuse the ordinary typed value-store helper.

The packed i64 ABI retains signed `int64_t` cells. The generic ABI retains
contiguous C cells and uses NULL callbacks for trivial elements, specialized
copy/drop callbacks and a child scanner for managed elements. In particular,
boolean cells use C `bool`, even though local MIR slots use words. C computes
size and alignment; neither target sizes nor a physical representation ID
are added to the logical type table. There is no runtime ABI change, new
ownership policy, SoA storage or user-facing layout annotation.

Consuming-item construction/update and consuming extraction remain verified
operations that directly use the generic ABI. Nonidentity array rewraps still
assume generic-to-generic conversion. A future SoA representation needs
explicit operation dispatch for these paths, representation-specific handles,
call ABI, slot classes and root/child scanners. Start with a differential
flat-record prototype before generalizing nested columns and projections.

## Matched compiler measurements

Both hosts compile the same preceding revision's source graph with the same
runtime, Linux x86-64, Clang 17 `-O2`. Each ownership profile runs twice;
output hashes and counters must match on repetitions. All six ownership
policies produce byte-identical C between hosts. Raw results, source and host
hashes: `array-layout-plan-clang17-O2.json`.

| Policy | Peak requested bytes before | After | Generic retains before | After |
|---|---:|---:|---:|---:|
| Dense | 21,992,990 | 21,992,989 | 2,049,835 | 2,041,057 |
| Reuse | 21,993,002 | 21,993,001 | 2,046,486 | 2,037,708 |
| Conservative | 21,993,013 | 21,993,012 | 1,621,004 | 1,611,280 |
| Scope | 21,993,002 | 21,993,001 | 1,871,449 | 1,861,725 |
| Combined | 24,048,953 | 24,048,952 | 2,388,474 | 2,379,696 |
| Combined reuse | 24,460,987 | 24,460,986 | 2,385,125 | 2,376,347 |

In dense mode generic retains/releases decline by 8,778 each, and 285 fewer
strings are allocated. All CoW clone and copied-element counts are unchanged;
array/dictionary allocation and growth counts are unchanged. The one-byte
peak difference is immaterial. This is a preparatory refactor, not a memory
optimization. Requested allocation bytes are not RSS; timings were not measured.

## Validation and reproduction

The new mixed-layout regression checks the emitted ABI and executes with ARC
reconciliation in all six ownership modes. It covers packed i64, bool, enum,
trivial record, managed record, nested arrays, optional cells, field updates,
negative and missing indices, CoW snapshots and a managed union rewrap. It
passed. All 20 additional selected regression scripts passed, including the
independent generation-2 bootstrap, full compiler-process ARC audit, loan
and physical occupancy audits, invalid programs and bounds traps. The full
suite, GCC bootstrap, Windows and MemorySanitizer were not rerun.

Unpack the preceding project archive as `../before`, then run:

```sh
python tools/generate_bootstrap.py --cc clang --check
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --policy dense --policy reuse --policy conservative --policy scope --policy combined --policy combined-reuse --repeats 0 --json .build/array-layout-profile.json
CC=clang python tests/test_rewrite_array_layout.py
python tools/test_all.py --cc clang --match test_rewrite_arrays --match test_rewrite_trivial_arrays --match test_rewrite_managed_arrays --match test_rewrite_record_arrays --match test_rewrite_record_array_fields --match test_rewrite_nested_arrays --match test_rewrite_nested_text_arrays --match test_rewrite_aggregate_rewrap --match test_rewrite_rewrap_take --match test_rewrite_collection_extract_take --match test_rewrite_field_replace --match test_rewrite_field_take --match test_rewrite_collection_update_take --match test_rewrite_equality --match test_rewrite_types --match test_rewrite_compiler_audit --match test_rewrite_loan_audit --match test_rewrite_slot_occupancy --match test_rewrite_bootstrap --match test_rewrite_layout
```
