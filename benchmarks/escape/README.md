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
