# Backing allocation site measurements

This workstream is reporting-only. It does not choose frame allocation, a
region representation, a stack byte limit, or a runtime ABI. The compiler's
`--escape-report` mode emits comments on final verified logical MIR. See
[language implementation](../../docs/LANGUAGE_IMPLEMENTATION.md#backing-allocation-report-experimental)
for the analysis contract and its false positives/limitations.

## Reproduction

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_escape.py --compiler .build/sirius --cc clang --size 1024 --json .build/escape.json
python tests/test_rewrite_escape.py
python tests/test_rewrite_escape_scc.py
python tests/test_rewrite_escape_exposure.py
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

## SCC implementation comparison

The cycle flag is computed by iterative Tarjan in `src/escape.sirius`, in a
single DFS pass over the two-successor logical CFG. The former iterative
Kosaraju implementation built a reverse adjacency array for every PC, then
made two graph traversals. Both are linear in vertices plus edges, but the
reversed arrays cost additional managed buffers and allocations.

To compare implementations, use the same host, C optimization flags, runtime,
source graphs and `--escape-report` invocation on both compiler revisions.
The dedicated SCC regression tests the actual Sirius function with an
independent graph oracle, including long depth and duplicate/self edges. The
full compiler report is an end-to-end benchmark; most of its time is spent
outside SCC computation. Isolated repeated large-graph SCC evaluations
showed a faster and lower-RSS Tarjan candidate, but end-to-end full-compiler
report timing varied enough that no compiler-wide speedup was established.
The report and emitted C must remain byte-identical for identical inputs.

## Report pipeline and exposure propagation

Escape reporting directly uses the already decoded `mir_flow.Flow` objects and
packed logical operands, rather than copying inputs/consumes into the
slot-audit's per-instruction `SlotAuditStep` arrays. The independent slot
and loan audit plans remain unchanged. After the same MIR decoding/validation,
functions without reportable allocation constructors emit only their function
header; they do not allocate SCC or exposure graphs. The update classifier
returns the receiver and whether the operation mutates in place together.

Backing exposure is a separate graph from the logical CFG. It uses reverse
adjacency and a monotone worklist to propagate four flag bits from targets
back to sources. Cycles, duplicate edges and multiple seeds are supported.
The dedicated exposure regression runs the actual Sirius helper on 1,289
synthetic graphs and compares its result with an independent Python graph
oracle, including 12,000-node chains. The native run has ARC auditing.

For like-for-like performance measurement, build both compiler revisions with
the **same C optimization flags** and run `--escape-report` against identical
source graphs. The previous reversed full-edge scan and new worklist give the
same annotations. In a separate optimized, ARC-audited native propagation
microbenchmark on a 6,000-node unfavorable-order chain, the repeated scan
required about 4.1–4.4 s, versus about 0.005–0.009 s for the worklist (three
runs). This is an adversarial graph, not a representative compiler benchmark;
whole-compiler report timings remain subject to noise and need no claim of a
compiler-wide speedup. Additional Tarjan state compaction was not attempted
without a demonstrated cost in the full pipeline.
