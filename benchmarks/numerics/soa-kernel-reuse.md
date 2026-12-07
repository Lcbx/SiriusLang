# Consuming SoA column transformations

## Implementation and proof boundary

The existing numeric-region outliner may now absorb the immediately preceding
private integer-column projection (and an adjacent private receiver `CopyArray`
if lowering introduced one) and the following `SetField` of the same column.
The original projection has one definition and no reads outside the region;
the numeric output has one definition and only the writeback read. The receiver
must remain lexically live and the whole candidate must be in one block. The
projected column must be the first array leaf of the numerical helper, though
scalar arguments may precede it. Intervening nonnumeric operations remain
boundaries. The caller keeps its original PCs and uses a private output slot
of the SoA type, followed by ordinary aggregate writeback. The original numeric
helper is retained; the new wrapper's reference consists of `ColumnProject`,
`Call`, `SetField`, `Return`. All rewritten MIR is verified. Existing ownership
inference and last-use transfers manage the complete SoA argument and result.

The native emitter independently checks the exact verified wrapper shape and
the owned receiver and callee-column conventions. It records the selected
column's length, transfers its owned credit to the existing numerical helper
and clears the local field, then restores the returned column after a length
check. The incomplete aggregate exists only inside this private native C frame;
no incomplete aggregate is a MIR value or crosses a call boundary. The callee
only receives scalar and integer-array operands. The ARC frame registers the
actual remaining column roots and any owned extra arguments; its scanner skips
the cleared field. The numeric kernel checks all arithmetic shapes before
storage reuse and reads the old cell before writing it. A result of a different
length cannot reuse the original column, and traps on replacement. Ordinary
reference counts and the existing all-array-argument alias guard prevent
mutation of retained snapshots or aliased sibling columns. Other owned
arguments are transferred, retained or released according to the verified
callee conventions. The invariant is restored before a normal return.

`SIRIUS_COLUMN_RETAIN_REFERENCE` keeps numeric fusion but selects the wrapper's
ordinary verified projection/replacement; `SIRIUS_ARRAY_UNFUSED_REFERENCE`
selects both ordinary MIR references. `SIRIUS_ARRAY_FRESH_RESULT` forces a
fresh numeric output while retaining the native wrapper. Independent loan and
slot tooling recognizes a strict wrapper envelope and reports excluded column
kernels separately; it verifies the labeled reference, not the native
transient field state. Exact ARC reconciliation and differential/sanitizer
execution exercise the native path. No new runtime ABI or MIR instruction.

This optimization is intentionally narrow. Separately retained projections,
other-column replacement, effects between projection and writeback, earlier
array operands and cross-block expressions retain ordinary evaluation. Some
ownership policies or live aggregate copies can prevent caller transfer;
retaining an owned copy then forces fresh numerical output. Allocation-failure
ordering is not guaranteed. Additional outlining and native helper frames may
add code size, stack use or compile time; those were not measured.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_soa_kernel_reuse.py
CC=clang SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_regions.py
python tools/benchmark_array_fusion.py --cc clang --region soa --compare-reuse \
  --previous-fused-compiler /path/to/preceding-compiler \
  --json .build/soa-kernel-reuse.json
```

The benchmark uses 262,147 rows of two integer columns, 32 updates
`a.mass = a.mass * 3 + b - 1`, a retained original SoA snapshot and either a
full-length or singleton RHS. Linux x86-64, Clang 17 `-O2`, baseline ISA,
nine rotating repetitions. The previous and current compilers were built from
their committed C bootstraps with the same runtime; no concurrent regression
run during the numerical timing measurements. Process affinity allowed CPUs
0–4; no single-CPU pinning. Timings include construction and updates. Requested
heap is not RSS. See [raw measurements](soa-kernel-reuse-clang17-O2.json).

| Workload | Previous fused | Retained-column reference | Forced fresh | Native scalar | Native auto |
| --- | ---: | ---: | ---: | ---: | ---: |
| Equal length | 10.702 ms | 10.892 ms | 11.976 ms | 10.921 ms | 10.920 ms |
| Singleton | 15.286 ms | 13.873 ms | 13.530 ms | 12.196 ms | 12.059 ms |

| Workload | Previous peak bytes | New peak bytes | Previous / new i64 allocations |
| --- | ---: | ---: | ---: |
| Equal length | 16,777,384 | 14,680,184 | 35 / 4 |
| Singleton | 12,583,088 | 10,485,888 | 35 / 4 |

The first numerical update still allocates because the original snapshot is
live; the remaining 31 reuse the selected column. Cumulative requested i64
allocation bytes fall by 65,013,200, excluding growth. i64 retain calls fall
from 34 to 2, releases from 69 to 6, and CoW clone counts remain zero. Both
cases save 2,097,200 peak requested bytes. The forced-fresh wrapper retains
this ARC saving but not the allocation saving. Clang reports two-lane loop
vectorization with interleaving for the contiguous fast path. Equal-length
execution time is essentially unchanged; singleton timing improved in this
run, not a general speed guarantee. No SIMDe dependency is required.

## Validation

The new regression checks actual source-function buffer identities and exact
ARC counts, not merely contents, including first-column length mismatch,
arithmetic shape mismatch, shared receiver, independently retained projection,
aliasing sibling, empty columns, sentinel configuration and native/reference
parity. The retained snapshots remain unchanged on both trap paths. The source
fixture exercises all six policies; the direct ABI probe uses the default
owned receiver / borrowed bias convention. The region regression also covers
managed sibling columns, multiple regions, control-flow and lexical bounds.

The final emitter also requires that the called numerical helper actually
selected native DAG emission. A small table of successful earlier emission
IDs supplies this proof without retaining or decoding earlier function bodies.
A raw-MIR regression with a matching wrapper name and signature but an
ordinary array-returning callee verifies that the native wrapper is rejected.

All 32 selected regression scripts passed before this final emission gate.
The final bootstrap was independently regenerated to generation 2; six
focused scripts (fusion, regions, array reuse, compiler ARC, repository
layout, and SoA kernel reuse) passed again, with sanitizers enabled. All six
ordinary ownership policies produce byte-identical C on the preceding source
graph. The raw timing data precede the final emission gate, but both measured
workloads generate byte-identical C with the final compiler (verified against
the recorded SHA-256 digests). Full-suite, GCC bootstrap, Windows, MSan and
compiler-wide resource measurements were not repeated.
