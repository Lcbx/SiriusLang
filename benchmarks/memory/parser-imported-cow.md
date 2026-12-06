# Imported-member parser arena ownership

## Finding and change

On the preceding revision's compiler source graph the generic array clone
site profiler attributes 101 clones (422163 elements, stride 40) to the
`parser.node` append. Temporary caller instrumentation of the same host
shows three immediate append callers in `parser.named_primary`: qualified
constant (87 clones), imported enum index with a bare name (10), and imported
function call (4). These are immediate callers, not necessarily the owners
of the sharing reference. The generated code retains the pre-qualifier
state while attempting the three-part member path, so recursive argument
parsing retains the original arena for fallback. The existing parser-only
repeated-local-expression regression already has zero clones.

Extract `imported_member` and inspect the member name and opening parenthesis
before invoking it. Commit to the imported-member parser when no supported
postfix method could reinterpret a failed call. Keep speculative fallback for
built-in method names and the original ordinary field-chain interpretation
when no call is present. Use the same postfix method predicate in two-part
recognition. No runtime, language feature, or ownership-policy change.

Valid parse precedence is unchanged. A malformed committed three-part call
now returns the member parser's syntax diagnostic rather than falling back
to `unsupported string method` (as already done for committed two-part
calls). The error-state arena can also differ on this path. Ambiguous
built-in methods still use the previous fallback. These paths can still
clone; zero clones is a workload result, not a universal parser guarantee.

## Matched measurement

Linux x86-64, Clang 17.0.0, ordinary heap runtime, previous source graph
unchanged between hosts. `profile_rewrite_clone_sites.py` uses temporary
instrumented `-O0` generated C and runtime; memory profiles use `-O2` with
existing allocation/ownership counters. Both dense and combined generated C
hashes match, and each memory profile is repeated by the benchmark runner.

| Metric | Before | After |
| --- | ---: | ---: |
| Dense generic array clones | 3148 | 3047 |
| Dense generic array copied elements | 914014 | 491851 |
| Dense logical generic array bytes copied | 30187473 | 13300953 |
| Dense parser node copies (logical bytes) | 16886520 | 0 |
| Dense peak requested heap | 22536801 | 21928240 |
| Combined peak requested heap | 24083233 | 24083232 |
| Dense independent generic payload peak | 19126888 | 18518328 |
| Dense generic payload fresh requested bytes | 30863240 | 13976720 |
| Dense string allocations | 3202918 | 3203928 |
| Dense generic growth requests | 77810 | 77716 |
| Combined generic array clones | 3149 | 3048 |
| Combined generic copied elements | 960340 | 538177 |

Dense logical copying falls by 55.9%, with all remaining measured clone
lineages unchanged in total. Dense requested heap peak drops 608561 bytes
(2.70%); combined is unchanged apart from the one-byte executable path
length difference. String allocation increases by 1010 requests, reflecting
extra lookahead comparisons. Logical copying does not measure allocator
relocation; requested heap is not RSS. No elapsed time or speedup claim.
The peak locator still identifies `ir.prune` PC 673 (entry from
`lower.lower_function` PC 4610) and `ir.expand_borrow_reads` PC 60 (entry
from `ir.borrow_function` PC 247) in dense/combined respectively. These
are allocation locations, not complete retained-owner graphs.

Parser-only imported-name regression, ARC/profiled native driver, same
baseline fingerprints at every size:

| Repetitions | Before clones | After clones | Before copied elements | After |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 0 | 30 | 0 |
| 32 | 160 | 0 | 38160 | 0 |
| 128 | 640 | 0 | 613440 | 0 |

Tests also preserve ordinary field fallback, speculative built-in method
fallback and imported members with built-in names. Malformed committed
calls have specific diagnostics. Eleven distinct selected scripts passed:
bootstrap, compiler_audit, frontend, imported_unions, lexer, linked_modules,
modules, parser_state, generics, loan_mir and slot_occupancy. Bootstrap
fixed point at generation 2; no full suite, Windows, GCC or MSan rerun.

## Reproduction

Unpack the preceding revision as `../before`, use the current revision as `.`.

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --policy dense --policy combined --json .build/parser-memory.json
python tools/profile_rewrite_clone_sites.py --cc clang ../before/bootstrap/compiler.c --compile-modules ../before/src main .build/before-out.c > .build/clones-before.json
python tools/profile_rewrite_clone_sites.py --cc clang bootstrap/compiler.c --compile-modules ../before/src main .build/after-out.c > .build/clones-after.json
python tools/profile_rewrite_heap_peak.py --cc clang --host bootstrap/compiler.c --host-source src --source ../before/src --json .build/peak.json
python tools/test_all.py --cc clang --match test_rewrite_bootstrap --match test_rewrite_compiler_audit --match test_rewrite_frontend --match test_rewrite_imported_unions --match test_rewrite_lexer --match test_rewrite_linked_modules --match test_rewrite_modules --match test_rewrite_parser_state --match test_rewrite_generics --match test_rewrite_loan_mir --match test_rewrite_slot_occupancy
```

For the one-off caller trace of the preceding host, instrument only temporary
copies of C and runtime. In generated C, add two external integer globals
`parser_node_site` and `parser_node_active`, set `parser_node_site` to the
original source line number immediately before each call assignment to
`f155` (the node helper; inspect the signature and body). Surround the append
at line 105344 with `parser_node_active = 1` / `= 0`. In runtime C define the
globals and, immediately after the unique-array early return in
`s_array_unique`, log the caller line, `a->length`, and `a->size` only when
`parser_node_active` is set. Build with Clang `-O0`, run the dense compilation
of the same source graph, and verify C equality. Sum `length * size` per
caller. This is diagnostic instrumentation for this exact host, not a
portable call-stack profiler. The totals reconcile with the ordinary clone
site report. No instrumentation is included in production C or runtime.

Raw reports: `parser-node-callers-clang17-O0.json`,
`parser-imported-clones-{before,after}-clang17-O0.json`,
`parser-imported-cow-clang17-O2.json`, `parser-imported-peak-clang17-O2.json`.
