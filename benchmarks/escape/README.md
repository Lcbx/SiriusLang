# Backing allocation site measurements

This workstream is reporting-only. It does not choose frame allocation, a
region representation, a stack byte limit, or a runtime ABI. The compiler's
`--escape-report` mode emits comments on final verified logical MIR. See
[compiler internals](../../docs/COMPILER_INTERNALS.md#backing-allocation-report-experimental)
for the analysis contract and its false positives/limitations.

## Reproduction

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_escape.py --compiler .build/sirius --cc clang --size 1024 --json .build/escape.json
python tests/test_rewrite_escape.py
```

The runner compares annotated C with ordinary C, instruments the allocation
site labels in a temporary copy, and links a runtime with ownership and peak
live-buffer counters. Two successful executions must give identical site
counts, runtime counters and checksums (or the compiler's ordinary C fixed
point). The counters distinguish executed explicit allocation sites from
runtime object creations and allocator/reallocator requests. A site visit
corresponds to one primary backing-object creation for the reported
constructors, not necessarily one allocator call. For instance, generic
arrays have separate header and data storage; dictionaries allocate multiple
structures. The remainder includes CoW clones and helper-internal allocations
(e.g. CLI arguments, file reads); the report does not attribute those.

The run is instrumented, so it is not a timing benchmark. Peak is the existing
runtime's sampled **live buffer count**, not live capacity bytes, stack usage,
RSS or reserved region space. Measure those separately before implementing
regions. No region bytes are reserved here.

## Initial Linux/Clang 17 results

Raw per-site data and runtime counters:
[initial-linux-clang17.json](initial-linux-clang17.json).
Native workload builds use `-O2`; the compiler translates its current full
source graph using the default ownership policy. Accumulation and scratch
workloads use 1,024 iterations.

| Workload | Executed explicit sites | Local fixed, no update | Also noncyclic | Runtime new objects | Allocator calls | Peak live buffers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Compiler | 5,295,236 | 2,561,728 | 1,172,670 | 5,700,055 | 5,813,266 | 46,811 |
| Scratch | 7,168 | 4,096 | 0 | 7,168 | 8,192 | 4 |
| i64 accumulation | 1 | 0 | 0 | 1 | 1 | 1 |
| Record accumulation | 2 | 0 | 0 | 2 | 3 | 2 |
| i64 dictionary | 1 | 0 | 0 | 1 | 1,034 | 1 |
| Record dictionary | 2 | 0 | 0 | 2 | 1,035 | 2 |
| Shared i64 array | 1 | 0 | 0 | 1,025 | 1,025 | 2 |
| Shared dictionary | 1 | 0 | 0 | 1,025 | 526,858 | 2 |
| Nested aggregate accumulation | 2 | 0 | 0 | 2 | 3 | 2 |

“Local” means neither a modeled return path nor any call exposure. “Fixed” is
initial string payload bytes or array element count, not allocated bytes.
The restrictive shortlist additionally rejects update exposure and cyclic CFG
sites; it is not a proof of region safety. Flow-insensitive propagation can
mark overwritten definitions or sibling fields unnecessarily. All counts
measure the baseline's actual executions, not allocations guaranteed to be
eliminated by a hypothetical implementation.

The compiler has 3,485 static explicit sites, of which 689 meet the restrictive
shortlist. Of their 1,172,670 executions, **1,171,020 are string literals**;
1,144 are specialized i64 arrays and 506 are arrays with managed elements.
Another 1,389,058 executions meet the same local/fixed/no-update conditions
but are cyclic. The report attributes 5,295,236 of 5,700,055 runtime backing
creations (92.9%); the difference is especially significant for i64 arrays
(399,933 creations unaccounted for). Do not extrapolate the shortlist to all
allocations or heap bytes.

The scratch workload illustrates why local loop temporaries require a separate
lifetime/reset proof: 4,096 fixed local creations occur in cycles, even though
only four ARC backing objects are live at the observed peak. Returned arrays
are excluded from the caller-independent shortlist. Accumulation workloads
remain dominated by growth or CoW rather than fixed constructors.

## Next decision

Investigate eliminating literal allocations before introducing regions. The
language design already proposes static immutable literals with a non-owned
sentinel, shared with the potential region representation. Validate alignment,
embedded NUL/UTF-8 bytes, ARC reconciliation, ownership transfers and lifetime
accounting; measure ordinary retain/release overhead and compiler fixed-point
allocation counts before adopting any representation. Re-evaluate the residual
array/string workload afterwards. For actual regions, prove bounded byte sizes,
loop/reset lifetimes and callees separately, and collect peak live heap bytes,
reserved region bytes and RSS in addition to the counters above.
