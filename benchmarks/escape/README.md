# Backing allocation site measurements

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_escape.py --compiler .build/sirius --cc clang --size 1024 --json .build/escape.json
python tests/test_rewrite_escape.py
python tests/test_rewrite_escape_scc.py
python tests/test_rewrite_escape_exposure.py
```

The runner verifies annotated C against ordinary output and instruments explicit allocation labels. Two executions must agree on checksums or C hashes, site counts and ARC/CoW counters. Visits count primary backing objects, while allocator calls can include multiple requests per object. Clones and helper-internal allocations are outside site attribution. Peak counts live buffers, so assess requested bytes, stack usage, RSS and lifetime separately before considering regions. [Analysis contract](../../docs/LANGUAGE_IMPLEMENTATION.md#backing-allocation-report-experimental)

## SCC and exposure comparisons

Use the same native flags, runtime, input graph and `--escape-report` mode for both compiler revisions. Require identical comments and ordinary C. The SCC and exposure suites compare the Sirius code with independent graph oracles, including long chains, cycles and duplicate edges.

Iterative Tarjan reduced reversed-graph storage compared to Kosaraju. The exposure worklist reduced repeated scanning on a deliberately unfavorable chain. These isolated results did not establish a whole-compiler speedup. Revisit only with measured attribution.
