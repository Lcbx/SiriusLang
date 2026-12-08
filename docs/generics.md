# Specialization assessment

## Current organization

The compiler already has canonical descriptors (`ir.sirius`), module-local
signature environments (`semantic.sirius`, `lower.sirius`), ordinary concrete
body checking, a specialization cache keyed by defining declaration and
argument type IDs, and a bounded MIR specialization worklist. Preserve these.

The architectural problem is ordering: the semantic checker needs the type of
an expression before lowering, but the specialization worklist discovers and
checks concrete instances only after lowering. The old `inferred_expression`
and `inferred_result` therefore implement a second, restricted expression/type
checker. Its projection rules are not general enough to express independent
type relationships, multiple constructed types, arbitrary local computation or
result-dependent recursion. Extending them with more string-based operations
would increase maintenance burden.

## First slice: explicit signature relationships

`def map[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]` now works.
Named type patterns are signature data, not runtime types. They bind canonical
argument types, enforce repeated-variable consistency, and instantiate a
result before ordinary body checking. Scoped type names are substituted into
existing annotations and constructors. No new MIR operation is involved.
Unannotated parameters remain independently specialized: Dog and Cat with
different layouts can both satisfy `animal.tail_length`; a missing field or
wrong result type is diagnosed when the instance is checked.

The semantic checker no longer temporarily replaces a template's signature
with the selected instance's signature. That previously required resetting
recursive call parameters at two separate locations and could make unrelated
inferred return rules depend on the selected instance. The declaration table
now remains unchanged throughout body checking. The selected parameter
bindings, return context and type namespace are concrete; the concrete
signature is published only on successful checking, for MIR lowering.

`Std.FunctionalCore.map` now uses `Array[R]`. The provisional callback result
query is retained for compatibility. A small transitional adapter maps named
results expressible in the **existing** single-parameter projection grammar to
legacy forwarding rules. It does not participate in checking concrete named
calls. Named functions require explicit return annotations and argument-inferred
variables; generic function references, explicit type argument calls, generic
records, contextual inference of an empty argument from other arguments and
managed `Fn` signatures are deferred.

## Second slice: reuse prepared module declarations

`prepare_module` collects records, enum/union labels, constructors, resolved
function signatures, import targets, parameter types and legacy result rules.
`check_prepared` consumes that immutable declaration environment and a current
canonical type table. It checks ordinary bodies or a selected specialization;
only the selected body's concrete bindings and published signature differ.

Previously the MIR worklist called `check_specialization`, which replayed
module-wide declaration preparation for every instance. It now stores a
`Declarations` value once per module containing templates. Modules without
such templates need no retained semantic environment. The cached environment
contains type IDs, not a historic `TypeTable` or checked syntax arena; the
current table is passed explicitly to every check. IDs remain stable as new
descriptors are appended. Error snapshots and original declaration visibility
are preserved. This change does not add another checker, change instance
identity, or move discovery out of the MIR worklist yet.

## Third slice: semantic call requests

The concrete checker records each successful direct generic call as a
`SpecializationRequest`: local caller and signature IDs, a source-node origin,
ordered effective argument type IDs and the result type. Argument conversions
are included. The selected instance's published signature never replaces the
template identity while recursive calls are being checked. Error snapshots do
not publish partial requests.

The linker translates local/imported signature IDs to global template IDs and
retains only the lightweight requests, not the checked syntax arenas. The
existing worklist uses source origins carried through MIR pruning to schedule
only reachable requests. It no longer reconstructs specialization keys from
MIR operand slots or scans every instruction for calls. The result type is
cached alongside the arguments and checked against the concrete body and
other calls to the same instance. Instance identity, definition-order numbering,
pruning behavior and the 128-instance limit remain unchanged.

This moves dependency **discovery** into semantic checking, not the full
resolution of inferred result types. The worklist still checks each requested
body and lowers it before scheduling its further reachable dependencies.
No `ResultRule` or projection syntax has been removed. The next step is a
semantic resolver for concrete signatures, capable of pausing or recursively
checking an instance whose result is needed by its caller. Avoid retaining
entire module-sized checked arenas unnecessarily; measure memory as well as
compilation time before choosing a cache policy.

## Next slice: demand-driven concrete checking

1. Resolve the already-discovered concrete call requests during semantic
   checking when a result type is needed. Use a declaration-ID/argument-type-ID
   cache for concrete signatures and checked bodies. An explicit return type can
   be registered before visiting the body and anchors ordinary recursion; an
   unresolved inferred cycle is an error.
2. For omitted return annotations, infer from checked return expressions in the
   concrete body rather than a symbolic shadow checker. All returns must
   agree, and contextual conversions must still have a valid target type.
3. Lower from cached checked instances after dependency resolution; preserve
   deterministic function ordering, ownership/ARC and bounded specialization.
   Decide how to handle dependencies from unreachable code deliberately,
   since the existing worklist sees MIR after pruning.
4. Retire `ResultRule`, string projection paths, `legacy_pattern_rule` and the
   callback-specific type-query parser once equivalent source coverage exists.
   Do not add a general compile-time evaluator to solve this narrower problem.

Validate against structural records with unequal layouts, named and mixed
parameters, imported/private definitions, recursive and forwarding calls,
managed aggregates, deterministic emitted C, both allocation budgets and the
self-hosted bootstrap. Compare compiler time and memory before promoting any
new scheduling or caching strategy.

## First-slice validation and compiler cost

The complete 103-script regression inventory passes (the Markdown link
checker was corrected and rerun after it interpreted the generic declaration
syntax as a link). Both original allocation budgets pass unchanged. The new
named-generic suite exercises all six ownership policies, Clang and GCC
ASan/UBSan, independent loan/slot checks, exact ARC roots and a compiler built
with compiler-process ARC auditing. The independent generation-2 fixed point
matches the regenerated bootstrap.

Five alternating timed runs after one warm-up per compiler, using the previous
committed seed and the current compiler built by `tools/build_compiler.py`
with Clang 17, compiled the previous archive's `src/main.sirius` module graph:

| Metric | Previous | Named generics and separated signatures |
| --- | ---: | ---: |
| Median wall time | 3.15 s | 3.24 s |
| Median peak RSS | 35.69 MiB | 36.32 MiB |

The generated C is byte-identical (SHA-256 recorded with the [raw
measurements](../benchmarks/memory/named-generics-clang17.json)). Use
`/usr/bin/time -f '%e %M' <compiler> --compile-modules <previous-src> main <output.c>`
to repeat. This sample indicates a possible 2.9% time and 1.8% RSS cost, not a
performance improvement. The compiler source graph contains no new named
function declarations; this is a check of overhead on existing code, not a
benchmark of large named-generic programs. Windows and interpreter execution
were not tested.

## Declaration-reuse measurements

The synthetic benchmark in `tools/benchmark_prepared_declarations.py` passes
48 distinct record layouts through one named identity and one blind structural
function, yielding 96 instances (below the existing limit of 128). It checks
native results and output determinism for both compilers. Both variants emit
byte-identical C. Seven alternating measured runs after a warm-up, Linux,
Clang 17 compiler builds, with GNU time's 10 ms resolution:

| Module declaration workload | Previous | Prepared declarations | Peak RSS before / after |
| --- | ---: | ---: | ---: |
| Two templates | 0.04 s | 0.04 s | 5,072 / 5,072 KiB |
| Two used + 80 unused templates | 0.21 s | 0.05 s | 5,148 / 5,020 KiB |

Raw samples: [small module](../benchmarks/memory/prepared-declarations-small-clang17.json)
and [declaration-heavy module](../benchmarks/memory/prepared-declarations-clang17.json).
The second workload intentionally amplifies repeated preparation, not ordinary
body checking. The ~4x reduction is specific to this workload. RSS differences
are small and are not evidence of a general memory improvement. To reproduce,
build the preceding archive and current compiler with the same C compiler, then
run the benchmark with `--reference` and `--compiler` executable paths and
`--json` an output path. Use `--unused 0` for the small module.

All 103 preceding regression scripts pass, plus the new prepared-declaration
regression. The latter checks a retained declaration snapshot with later type
IDs, private constructors, different concrete layouts, a failed body check and
subsequent successful instances. Clang ASan/UBSan and exact ARC checkpoints
pass; GCC passes the same driver with exact ARC checks but without sanitizers.
GCC's sanitizer build of that large generated semantic driver was killed by the
environment; this is not a successful GCC sanitizer validation of that driver.
The named-generic tests pass with Clang and GCC sanitizers. The independent
bootstrap fixed point is at generation 2, the compiler-process ARC audit passes,
and parser-state and semantic-arena allocation budgets are unchanged.

Five alternating timed runs on the preceding compiler's own source graph
(after one warm-up per compiler) give 3.306 s / 37,444 KiB peak RSS before and
3.443 s / 37,900 KiB after. Generated C is byte-identical to the preceding
bootstrap. See [raw samples](../benchmarks/memory/prepared-declarations-self-clang17.json).
This sample suggests a possible 4.1% time and 1.2% RSS regression on ordinary
compilation, which merits monitoring as semantic scheduling changes. It does
not establish a general compiler speedup. Reproduce with `/usr/bin/time -f
'%e %M' <compiler> --compile-modules <previous-src> main <output.c>`.
Windows and interpreter execution were not tested.

## Semantic request measurements

Matched Clang 17 compiler builds compared against the prepared-declarations
archive. The two-template benchmark uses 48 distinct record layouts and 80
unused declarations, with 96 distinct specializations. Increasing
`--calls-per-instance` from 1 to 8 produces 768 generic call sites without
increasing the number of instances. Seven alternating measured runs after
warm-up; both generated programs pass their native result checks.

| Workload | Previous | Semantic requests | Peak RSS before / after |
| --- | ---: | ---: | ---: |
| 96 call sites | 0.04 s | 0.04 s | 5,084 / 5,076 KiB |
| 768 call sites | 0.13 s | 0.13 s | 7,072 / 7,060 KiB |
| Previous compiler source graph | 3.449 s | 3.461 s | 36,684 / 36,860 KiB |

The self-compilation workload uses five alternating timed runs after one
warm-up per compiler. All three workloads emit byte-identical C between
variants. These samples do not demonstrate a speedup or a meaningful regression;
request storage is not a measurable cost at these scales. See the raw samples:
[96 calls](../benchmarks/memory/semantic-requests-sparse-clang17.json),
[768 calls](../benchmarks/memory/semantic-requests-dense-clang17.json), and
[self-compilation](../benchmarks/memory/semantic-requests-self-clang17.json).

All 104 regression scripts passed with Clang. The expanded semantic driver
passes ASan/UBSan and exact ARC checkpoints; the named-generic suite passes
under both Clang and GCC sanitizers, and the ordinary generic suite passes
under GCC. Both allocation budgets, independent generation-2 bootstrap,
compiler-process ARC audit and specialization counts remain clean. Windows,
interpreter execution and a GCC sanitizer build of the large semantic driver
were not tested in this slice.
