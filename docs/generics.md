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

## Fourth slice: demand-driven generic result signatures

The linked checker registers template locations before checking ordinary
bodies. An omitted generic result is resolved after effective argument types
are known, using the same concrete body checker as the lowering worklist.
Named and explicitly annotated results still resolve without visiting the
callee body. Both imported and local calls use global declaration identities.
The signature-only cache uses the specialization key and a distinct active
marker; successful checks publish a canonical result and updated type table,
while failures discard the tentative resolver and its partial requests.

The first checked return supplies the concrete result context for subsequent
returns. A cycle through unresolved signatures requires a return annotation,
even if an earlier return in one body has already supplied a candidate type.
Generic bodies with omitted results are checked lazily at instantiation rather
than rejected during declaration preparation for lacking a symbolic rule.
Calls encountered in checked but later-pruned code still need a result type.

The result resolver is bounded to 128 distinct inferred signatures and 16
nested uncached requests. The latter is a temporary native-stack guard:
unbounded polymorphic recursion exhausted the large concrete-checker frames
before reaching the worklist's instance limit. Explicit result annotations
can break deep inference chains. The existing reachable MIR worklist retains
its independent 128-instance limit.

Only signatures are cached: reachable inferred instances are checked again
for MIR lowering. This intentionally avoids retaining whole checked module
arenas. Legacy projection inference still runs during declaration preparation
for fully parameter-annotated functions with omitted results and for the
standalone API; the named-signature adapter and provisional callback query
remain. Direct linked generic calls no longer depend on their projected result.

## Next slice: complete the migration

- Resolve omitted results of fully parameter-annotated functions (including
  function references) with the concrete checker and prepare signatures before
  exporting them. Remove the symbolic shadow checker, projection rules and
  compatibility adapter once this path has equivalent coverage.
- Investigate compact checked-instance storage or an explicit suspended checker
  worklist. Measure repeated checking, active stack usage and retained arenas
  before replacing the signature-only cache or lifting the nesting guard.
- Retire the provisional callback type query separately once coverage is
  migrated to named signatures. Do not introduce general compile-time reflection
  as a substitute for ordinary generic type checking.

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

## Concrete result resolver measurements

Matched Clang 17 `-O0` compiler builds from the preceding and regenerated
bootstraps. The declaration benchmark's `--infer-result` option omits the
blind template's result annotation: 48 inferred and 48 named instances, with
80 unused templates. Seven alternating measured runs after warm-up; generated
C is byte-identical across versions, and both native results are checked.

| Workload | Previous | Resolver | Peak RSS before / after |
| --- | ---: | ---: | ---: |
| 96 call sites | 0.04 s | 0.05 s | 5,032 / 5,184 KiB |
| 768 call sites | 0.13 s | 0.14 s | 7,016 / 7,232 KiB |
| Previous compiler source graph | 3.498 s | 3.436 s | 37,068 / 37,076 KiB |

The self-compilation sample uses five alternating runs after warm-up and
produces byte-identical C. The generic workloads show a small absolute cost
consistent with checking inferred bodies twice; GNU time has 10 ms resolution,
so the short-workload relative changes are not precise. The ordinary source
comparison does not establish a meaningful speedup. Raw samples:
[96 calls](../benchmarks/memory/result-resolver-sparse-clang17.json),
[768 calls](../benchmarks/memory/result-resolver-dense-clang17.json), and
[self-compilation](../benchmarks/memory/result-resolver-self-clang17.json).

All 104 regression scripts pass, counting the corrected inferred-result test
on rerun (a generated function name collided with reserved `f64`). The
inference suite covers 30 ARC-audited valid and 22 invalid cases under Clang
and GCC. The prepared-declaration driver passes Clang ASan/UBSan and exact ARC
checkpoints; both unchanged allocation budgets, independent generation-2
bootstrap and compiler-process ARC audit pass. The runaway inference test
produces a depth diagnostic with a 4 MiB process stack. Windows, interpreter
execution and GCC sanitizers for the large semantic driver were not tested.
