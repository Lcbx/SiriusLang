# Explicit SoA collection identity and operation costs

## Design and implementation

`Array[T]` is row-oriented and `SoA[T]` is column-oriented. The new canonical
`IR.ColumnArray` descriptor is distinct from `IR.Array`; the element must be a
nonempty flat record of i64, bool or enum fields. `intern_soa` and the typed
verifier enforce that restriction. No implicit rewrap or contextual array
literal constructs a SoA. Both collections can appear in the same native
program. The existing `--experimental-soa` flag remains only for differential
experiments with ordinary Array; explicit SoA needs no emitter flag, but
native compilation still requires `-DSIRIUS_EXPERIMENTAL_SOA` on generated C
and the runtime. No runtime ABI change is introduced in this revision.

```sirius
def sum_mass(particles: SoA[Particle]) -> i64
	var total = 0
	for i in 0..len(particles)
		total += particles.mass[!i]
	return total
```

The parser and semantic checker resolve the field-first checked-index syntax
without a first-class column value. Lowering emits `IR.ColumnRead(dst, owner,
index, field)`; the verifier checks SoA identity, field index, i64 subscript,
scalar result and defined operands. Ownership flow, alias rewriting, slot
remapping and audits treat the owner and index as ordinary reads. No row or
fake partially populated record is needed. The C emitter selects one packed
column span and copies one statically typed cell with fixed-size `memcpy`.
Bounds are checked with the ordinary negative-index convention. The span
is borrowed only while its owner is alive and unchanged.

`rows[!i]` explicitly gathers a row; optional row reads also gather on success.
Append and replacement of a row scatter its fields. Row access visits each
field and row conversion between Array and SoA requires explicit iteration
and append (linear in rows and fields). Growth may reposition columns and
CoW presently clones the entire grouped payload. Independent column counts,
direct column writes, optional column reads and first-class column values
remain unimplemented. Direct Array/SoA comparison is still reserved with array
equality (D15); nested structural comparisons use existing helpers.

`Emit.soa_sum_field` recognizes the explicit scalar read in the existing
verified whole-function modular i64 reduction proof. It normalizes the one
ColumnRead to the proof's abstract row-read/field-read sequence, with a
virtual row identifier that cannot name a real MIR slot. The proof still
checks all operand roles, branch targets, the borrowed unchanged owner and
absence of alternate exits or side effects. Row-first indexing of explicit
SoA does not select this kernel. Ordinary Array emission remains unchanged
outside the legacy flag. Audit builds execute the reference body; independent
slot and loan tooling excludes the native kernel branch and reports the count.
Escape-report emission remains unsupported when explicit SoA is present.

## Matched measurement

Clang 17 -O2, baseline ISA, Linux x86-64. 262,147 three-i64 records (no
padding advantage), 32 scan passes, nine alternating wall-clock repetitions.
Both layouts use the same runtime built with SoA enabled. Each process builds
its array with row append; the construction case prints its length. The
full-row scan gathers/extracts each record and sums all three fields. The
single-field scan sums one i64 field, using field-first syntax for SoA and
row-first indexing for ordinary Array. Checksums are verified on every run.
No snapshot replacement is included. These are whole-process timings, not
isolated instruction, allocation, or kernel costs.

| Workload | Array median (ms) | SoA median (ms) | SoA / Array time |
| --- | ---: | ---: | ---: |
| Construction | 6.151 | 7.776 | 1.264 |
| Full-row scan | 32.918 | 121.820 | 3.701 |
| One-field reduction | 34.489 | 8.955 | 0.260 |

The result shows why source-level selection is valuable. Grouped SoA has
extra scatter and gather work, while its optimized column reduction can
hoist span acquisition and vectorize. These cases are not a general layout
performance prediction; the full-row case includes the current runtime's
out-of-line gather calls. The one-field case compares the optimized SoA
reduction against ordinary AoS; it does not isolate SIMD from loop hoisting.
No compiler-wide memory or timing profile was collected. No policy promotion
or SIMD library dependency follows from these results.

Raw timings and source/C/runtime hashes: `soa-explicit-clang17-O2.json`.
Reproduce from repository root:

```sh
python tools/benchmark_explicit_soa.py --cc clang --json /tmp/soa-explicit.json
```

## Validation

- Generation-2 bootstrap fixed point, regenerated committed C; independent
  bootstrap regression and full compiler-process ARC audit passed.
- Previous source graph produced byte-identical ordinary C under all six
  ownership policies using both revisions.
- 20 selected regression scripts passed, including type interning, front end,
  generic inference, ownership, rewraps, equality, escape reports, slot/loan
  auditing and the three legacy SoA suites.
- `test_rewrite_explicit_soa.py` additionally checks typed descriptor and
  operand rejection, mixed layouts, explicit scalar kernel vs reference,
  negative indices, bool/enum columns, empty/odd arrays, wrapping arithmetic,
  row snapshots, standalone-column rejection and invalid conversion/write
  syntax; inferred and generic cross-module access is checked under ARC.
- Separate mixed-layout native example passed ASan/UBSan; Clang reports
  two-lane vectorization of its explicit reduction at baseline ISA.

The full suite, GCC bootstrap, Windows, MSan, and compiler-wide performance
were not rerun. No independent runtime provenance proof was added for the
native kernel branch. The next step is a typed column-write operation with
owner uniqueness, then independent column CoW and first-class projections.
