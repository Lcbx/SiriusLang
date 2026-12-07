# Whole-column SoA replacement

## Scope

Baseline: `sirius-soa-projection.zip`. Explicit `SoA[T]` already uses an
inline aggregate of ordinary array pointers, with independently counted
columns. The new operation `rows.field = values` requires an ordinary
`Array[FieldType]` of exactly the receiver length. A mismatch traps with
`SoA column length mismatch` before releasing/replacing the column.
An empty column can be replaced with a typed empty array constructor.

## Implementation and invariants

* Reuse typed `IR.SetField`, including its `take_input` flag, mutation
  classification, logical slot remapping, borrow/consume checks and
  last-use transfer analysis. `IR.set_field_type` maps SoA fields to
  canonical ordinary array types and leaves ordinary record field types
  unchanged. `field_index` and `field_path_type` retain record-only
  contracts; record-only fused append/replace paths cannot bypass the check.
* Semantic checking resolves the field of the SoA row descriptor and
  checks the array RHS using the existing assignment rule. The parser
  and lowerer already provide mutable-root checking and reverse writeback.
* Emit a length comparison against the original receiver, before the
  existing retained or consuming field store. This is important even
  when replacing the first (length-defining) column. No runtime change or
  additional MIR instruction is needed. The normal store helpers release
  the old credit, and a consuming store clears its source slot.
* The direct replacement shares/transfers the incoming array allocation;
  it does not copy its elements. Unchanged columns retain their backing
  identities. Normal CoW subsequently preserves snapshots. Nested paths
  can still copy containing aggregates/arrays during writeback; this is
  not a claim that arbitrary nested assignment is allocation-free.
* No change to ordinary `Array[T]`, legacy automatic SoA, or the supported
  SoA element set (nonempty flat records of i64, bool and enums). No
  execution-speed or compiler memory improvement is claimed or measured.

## Validation

Linux x86-64, Clang. Commands run from the project root:

```sh
CC=clang python tools/generate_bootstrap.py
CC=clang SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_soa_replacement.py
CC=clang python tests/test_rewrite_explicit_soa.py
CC=clang python tools/test_all.py \
  --match 'test_rewrite_soa*' --match 'test_rewrite_*array*' \
  --match 'test_rewrite_field*' --match 'test_rewrite_nested*' \
  --match 'test_rewrite_loan*' --match test_rewrite_slot_occupancy \
  --match test_rewrite_ownership_ir --match test_rewrite_compiler_audit \
  --match test_rewrite_layout --match test_rewrite_bootstrap
```

All 30 selected scripts passed. The regenerated bootstrap reached its
fixed point at generation 2; the independent clean bootstrap and
compiler-process ARC audit passed. The focused replacement script was
rerun after adding a one-field i64 receiver, explicit emitted last-use
transfer check and RHS-before-trap check, with ASan/UBSan enabled.

The native suite covers all six ownership policies, audited and ordinary
execution, both column array ABIs, boolean and enum columns, retained SoA
and incoming-array snapshots, self-assignment, nested record/array
writeback, append after replacement, empty columns, length traps,
immutable roots and type mismatches. The actual generated conservative
replacement function is invoked from an independent C probe: the new
column is exactly the incoming allocation, unchanged columns keep their
identities, the old snapshot remains valid, and root reconciliation
passes before/after detachment and at teardown. The default generated
last-use store is also checked for length validation before transfer,
no extra retain and source clearing. The typed MIR driver checks valid
retained and consuming replacements, invalid field/type/slot combinations,
and borrowed receivers/loans across mutation with a positive control.
Independent loan operand and physical occupancy checks passed, as did
instrumented native loan auditing.

Matched ordinary C generation: build the previous bootstrap against the
unchanged runtime and compile the previous `src` graph with both compilers.
Compare the emitted files with the six module commands `--compile-modules`,
`--compile-modules-reuse-slots`, `--compile-modules-conservative-ownership`,
`--compile-modules-scope-drops`, `--compile-modules-combined-drops` and
`--compile-modules-combined-reuse`. All six outputs matched byte-for-byte.

The full suite, GCC bootstrap, Windows execution, MemorySanitizer and
compiler-wide resource profiling were not rerun. The independent audit
of optimized numerical-kernel span lifetimes remains a separate task.

## Next

Investigate managed fields in explicit SoA. Reuse ordinary array cell
copy/drop/scan callbacks for each column. A record-valued column should
initially be an ordinary `Array[Record]`, not silently recursively
transposed; any nested SoA representation should remain explicit. Check
row gather/scatter ownership, optional reads, partial detachment,
aggregate extraction and ARC before broadening the supported element set.
