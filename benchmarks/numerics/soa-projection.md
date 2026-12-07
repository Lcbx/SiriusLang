# First-class SoA projections (December 7)

## Contract

`SoA[Row].field` is an owned, canonical ordinary `Array[FieldType]` value.
It shares the existing buffer, not the SoA value itself. Subsequent mutation or
append to either owner uses ordinary array CoW; extracted arrays may change
length without affecting the original SoA's equal-length invariant.

`ColumnProject(dst, input, field)` reads a verified SoA slot and writes an owned
array slot. The verifier checks the canonical field index and result array
type. It uses existing retain/store operations, including ARC root scanning
and physical slot lifetimes. It neither consumes the receiver nor creates a
borrowed loan. Simple projections from a borrowed parameter retain exactly
one column; enclosing temporary values follow the usual ownership rules.
Canonical column array descriptors are interned before their SoA descriptor,
so inferred and generic result paths can resolve them without mutating the
type table during lookup. Existing direct `ColumnRead` and `ColumnSet` paths
remain unchanged. Optional column reads use ordinary projected-array indexing.
No runtime code, allocation ABI or language-level mutable alias is introduced.

## Evidence

`tests/test_rewrite_soa_projection.py` exercises all six ownership policies,
normal and exact ARC builds, independent loan/occupancy checks, generic and
inferred module returns, and optional indexing. Its native C probe invokes the
actual emitted Sirius projection function, comparing physical pointer and
ARC object identity before and after projection. The column refcount changes
from 1 to 2 with unchanged allocation identity; mutation detaches the array,
and its contents survive destruction of the original SoA. This establishes
zero payload copying during the simple projection, without extrapolating a
wall-clock performance result. The malformed MIR tests also cover invalid
field indices, result types, receiver types and slots.

Reproduce (Linux, Clang 17):

```sh
python tools/generate_bootstrap.py --check
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_soa_projection.py
python tests/test_rewrite_explicit_soa.py
python tests/test_rewrite_soa_column_writes.py
python tests/test_rewrite_soa_inline.py
```

## Follow-up

Implement whole-column assignment as a checked mutation of an owned SoA root,
including nested writeback. Check the RHS canonical array type and length
before changing any column. Retain the incoming reference before releasing the
old one (or transfer a proven last-use credit); existing snapshots must remain
valid, including self-replacement and columns shared across fields. Do not
allow arbitrary ordinary array append to change a column inside a live SoA.

Borrowing or consuming projections to avoid the remaining retain is a future
optimization. No performance benchmark is claimed in this iteration. Flat
primitive fields remain the supported subset; managed/nested columns and
general numerical kernels are unchanged.
