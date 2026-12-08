# Specialization assessment

## Current organization

The compiler already has canonical descriptors (`ir.sirius`), module-local
signature environments (`semantic.sirius`, `lower.sirius`), ordinary concrete
body checking, a specialization cache keyed by defining declaration and
argument type IDs, and a bounded MIR specialization worklist. Preserve these.

The original architectural problem was ordering: the semantic checker needs
the type of an expression before lowering, but the old specialization
worklist discovered and checked concrete instances only after lowering. The
old `inferred_expression` and `inferred_result` therefore implemented a
second, restricted expression/type checker (now removed). Its projection rules
were not general enough to express independent type relationships, multiple
constructed types, arbitrary local computation or result-dependent recursion.
Extending them would have increased maintenance burden.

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
query is retained for compatibility. A small transitional adapter initially
mapped named results to legacy forwarding rules; it has since been removed.
Named generic functions require explicit return annotations and argument-inferred
variables; generic function references, explicit type argument calls, generic
records, contextual inference of an empty argument from other arguments and
managed `Fn` signatures are deferred.

## Second slice: reuse prepared module declarations

`prepare_declarations` (formerly `prepare_module`) collects records, enum/union
labels, constructors, function signatures, import targets and parameter types.
`check_prepared` consumes that immutable declaration environment and a current
canonical type table. It checks ordinary bodies or a selected specialization;
only the selected body's concrete bindings and published signature differ.

Previously the MIR worklist called `check_specialization`, which replayed
module-wide declaration preparation for every instance. It now stores a
`Declarations` value once per module containing templates. At this stage,
modules without templates needed no retained semantic environment. The cached environment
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
This stage did not remove `ResultRule`. The subsequent resolver handles
concrete signatures by recursively checking an instance whose result is needed
by its caller. Avoid retaining entire module-sized checked arenas unnecessarily; measure memory as well as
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

The generic result resolver is bounded to 128 distinct inferred generic
signatures and 16 nested uncached requests. The latter is a temporary native-stack guard:
unbounded polymorphic recursion exhausted the large concrete-checker frames
before reaching the worklist's instance limit. Explicit result annotations
can break deep inference chains. The existing reachable MIR worklist retains
its independent 128-instance limit.

Only signatures are cached: reachable inferred instances are checked again
for MIR lowering. This intentionally avoids retaining whole checked module
arenas. At this stage, legacy projection inference still ran for fully annotated
parameters and the standalone API; direct linked generic calls no longer
depended on it.

## Fifth slice: unified result inference

Declaration preparation now collects signatures without attempting to infer
body-derived results. Modules register declaration locations for both generic
templates and ordinary functions whose result is omitted. Before a module's
ordinary body check and export, all omitted ordinary results are resolved using
the concrete checker and published into a separate concrete signature table.
References to inferred functions (including named intrinsic-map callbacks) use
the same resolver. The prepared declaration environment remains immutable;
only generic locations are removed as template placeholders by the linker.
The standalone semantic interface registers its own local environment and uses
the same path.

The resolver caches ordinary and generic signatures by global declaration and
canonical arguments. Ordinary results are eagerly validated, even if never
called, and do not count toward the 128 inferred-generic-signature limit.
Generic bodies remain lazy, and inferred call sites in checked but pruned
branches are still validated. `ResultRule`, string projection paths, the
symbolic expression checker and named-signature compatibility adapter have
been deleted. At that stage, the provisional `Fn.result_type` constructor
syntax remained independent of this change (removed in the eighth slice).

This extends the temporary 16-level native-stack guard to ordinary inference,
so deep forward chains formerly resolved by symbolic fixed-point inference may
now require explicit annotations. Recursive inference also requires an
annotated anchor. Ordinary inferred bodies are checked once for result
resolution and again for lowering. Prepared environments for modules with
ordinary inferred results remain retained for the duration of linking, even
if the module has no templates. These are implementation limitations, not
intended language restrictions.

## Sixth slice: compact result checks and iterative dependencies

Selected result-only checks visit only the selected function's source interval.
Type/reference indexing and rewritten syntax storage are local to that interval;
parameter bindings are local rather than cloning the declaration-wide map.
Result-only attempts return the inferred ID without copying the signature table.
The normal lowering interface still uses module-global node indices.

A missing signature returns a concrete `ResultDemand` to a depth-first worklist.
The worklist marks active keys, resolves the dependency, then retries the blocked
body with the cached result. It preserves the former depth-first dependency order,
including type interning before a blocked call and contextual error reporting.
No separate expression checker, symbolic type rules, or speculative global
fixed-point sweeps are necessary. Failed walks discard tentative type-table and
result-cache updates. The 16-level native-stack guard has been removed; the
128-instance generic budget continues to bound polymorphic recursion. Ordinary
inferred chains of 512 functions and generic chains of 128 instances are covered.

## Seventh slice: module-wide result transactions

Previously each ordinary root called the dependency resolver separately. Its
rollback snapshot retained the previous result dictionary, forcing a CoW clone
on the first insertion for each root, even though a failed module check already
rolled back all of those roots. `resolve_jobs` now accepts an ordered root list
and shares one tentative resolver and type table across the entire ordinary
result pass. Cached roots (including those resolved by an earlier dependency)
are skipped. The depth-first stack is reused, and diagnostics still identify the
failing root and the dependency path. Generic demands outside this pass use the
same routine with a single root; the generic budget and active-cycle check are
unchanged. A failed result pass or subsequent body check still publishes no new
cache entries. No language semantics change.

Matched Clang 17 `-O0 -DSIRIUS_OWNERSHIP_PROFILE -DS_DICT_PROFILE` builds
produce byte-identical C on both independent-function workloads. These are
compiler-process counters:

| Functions | Dictionary entries copied, before → after | Allocation calls, before → after |
| ---: | ---: | ---: |
| 512 | 130,816 → 0 | 645,848 → 511,458 |
| 1,024 | 523,776 → 0 | 1,552,795 → 1,021,861 |

The one remaining clone in each fixture copies an empty dictionary. The result
cache may still detach once per transaction when it has previously resolved
entries, and this change does not eliminate per-demand transactions in ordinary
body checks of explicitly typed functions. Raw counters:
[512 ordinary](../benchmarks/memory/result-transactions-ordinary512-profile-clang17.json),
[1,024 ordinary](../benchmarks/memory/result-transactions-ordinary1024-profile-clang17.json).
Reproduce with the same compiler flags and `ordinary_fixture` procedure as the
sixth-slice profile below.

Seven alternating measurements of matched Clang 17 `-O0` compiler builds
(GNU time, 10 ms resolution) verify identical generated C and native results:

| Workload | Iterative | Batched |
| --- | ---: | ---: |
| 512 independent ordinary functions | 0.16 s | 0.15 s |
| 1,024 independent ordinary functions | 0.33 s | 0.30 s |
| 512-function forward chain | 0.09 s | 0.09 s |
| 96 generic call sites (48 inferred signatures) | 0.04 s | 0.04 s |

Raw timings: [512](../benchmarks/memory/result-transactions-ordinary512-clang17.json),
[1,024](../benchmarks/memory/result-transactions-ordinary1024-clang17.json),
[forward chain](../benchmarks/memory/result-transactions-forward512-clang17.json),
[generic](../benchmarks/memory/result-transactions-generic-clang17.json).
The improvement in ordinary compilation time is modest relative to allocation
counts. This is not a claim that the rest of the compiler scales linearly.

All 104 regression scripts passed with Clang. The prepared-declaration driver
passes ASan/UBSan with exact ARC reconciliation, including rollback with a
preexisting cache, a later failing ordinary root and generic children with
newly interned descriptors; the successful batch and a repeated cached batch
are tested too. The inferred-results suite passes all 39 valid and 28 invalid
cases with both Clang and GCC native drivers. Both unchanged allocation
budgets, the independent bootstrap fixed point and full compiler-process ARC
audit pass. Windows, interpreter execution and GCC sanitizer validation of
the large semantic driver were not tested.

Five alternating self-compilation measurements using the preceding iterative
compiler's own source graph give 3.809 s / 36.16 MiB for the baseline and
3.643 s / 36.04 MiB for the batched compiler, with byte-identical C. This small
sample indicates no general slowdown; it does not isolate a general compiler
speedup attributable to batching. [Raw self-compilation samples](../benchmarks/memory/result-transactions-self-clang17.json).

## Eighth slice: retire the provisional query and ordinary environments

The parser and concrete array-constructor checker no longer recognize the
provisional callback result query. The mapping test constructs result arrays
using named generic parameters and rejects the obsolete syntax even for valid
callback bindings. This is an intentional source-level compatibility break;
blind structural specialization and ordinary named signatures are unchanged.

The linker drops the environment payload of an ordinary-only module after
successful checking, lowering and publication of its concrete exports. A
module with any generic template retains its prepared namespace for later
result demands and MIR specialization. Environment slots are optional, so
retirement does not renumber declaration locations or disturb the result
cache. A missing result in a retired environment is diagnosed rather than
silently reopening it. The module graph still owns parsed sources separately;
this is not early release of the complete source graph. Retired slots and
scalar cache entries remain allocated. Regression coverage checks retirement,
snapshot independence and later specialization across retired modules.

The declaration-lifetime fixture in `tools/benchmark_prepared_declarations.py`
creates 64 ordinary-only library modules, each with 32 private record
constructors and 32 inferred functions. The entry module calls every exported
function. Matched Clang 17 `-O0 -DSIRIUS_MEMORY_PROFILE` builds measured the
following process-wide requested heap peaks (not RSS):

| Variant | Peak bytes | Live bytes on exit |
| --- | ---: | ---: |
| Previous result-transaction compiler | 14,432,049 | 0 |
| Callback-query removal only | 14,432,045 | 0 |
| With ordinary environment retirement | 13,208,513 | 0 |

All three generated byte-identical C; the native result is `33792`. The 8.5%
peak reduction is isolated to environment retirement, primarily private
declaration dictionary tables and entries. See [raw memory profiles](../benchmarks/memory/declaration-release-64x32-profile-clang17.json).
For reproduction, generate the fixture with `ordinary_modules_fixture(root,
64, 32)` from the timing runner, compile each revision's `bootstrap/compiler.c`
and matching runtime with `clang -std=c11 -O0 -DSIRIUS_MEMORY_PROFILE -I runtime`,
and invoke `--compile-modules <fixture-directory> Main <output.c>`. Use
`benchmark_rewrite_memory.parse_memory` to reconcile the byte report. The
intermediate build includes only removal of the parser and semantic query
paths; both stages reached a generation-2 bootstrap fixed point. This workload
isolates lifetime costs and is not representative of all source graphs.

Matched non-profiled Clang 17 `-O0` compiler builds show a time/memory
trade-off. The first seven-run alternating sample of the 64-module fixture
measures 1.02 s / 17,888 KiB RSS before and 1.15 s / 16,636 KiB after.
A second seven-run sample measures 1.25 s / 17,800 KiB and 1.39 s / 16,644 KiB
(CPU time 1.24 s and 1.38 s). The 96-call-site inferred generic workload
remains at 0.06 s. Three alternating compilations of the previous compiler's
source graph measure 4.59 s / 36,900 KiB and 5.37 s / 36,876 KiB. All outputs
are byte-identical across matched variants. The 11–13% many-module time
regression and possible 17% self-compilation regression should be investigated;
these are noisy samples, not a diagnosis of the cause. The retirement change
is retained for its measured memory benefit, not claimed as a speedup.
Raw samples: [many modules](../benchmarks/memory/declaration-release-64x32-clang17.json),
[repeat](../benchmarks/memory/declaration-release-64x32-repeat-clang17.json),
[generic](../benchmarks/memory/declaration-release-generic-clang17.json),
[self-compilation](../benchmarks/memory/declaration-release-self-clang17.json).

All 104 regression scripts passed with Clang, including both unchanged
allocation budgets, independent bootstrap and compiler-process ARC audit.
The retirement driver passes Clang ASan/UBSan and exact ARC checks, and GCC
without sanitizers. The callback-result and named-generic tests pass with
both Clang and GCC sanitizers. A combined lifetime driver initially timed out;
splitting the new cases into a separate driver and correcting its missing
synthetic import resolved the test issues. Windows, interpreter execution and
GCC sanitizer validation of the large semantic driver were not tested.

## Ninth slice: local ordinary result cache

The prior retirement timing regression was investigated independently of
removing the callback-result query. A controlled experiment used the exact
same non-audited Clang 17 `-O0` compiler binary, with a temporary C hook that
skipped the retirement function when `SIRIUS_BENCH_KEEP_ENVIRONMENTS` was set.
The 64-module fixture was run on one CPU, with one warmup and nine alternating
measured repetitions per variant. CPU time is user plus system time from GNU
time, not inferred from allocation counters.

| Variant | Median wall s | Median CPU s | RSS KiB |
| --- | ---: | ---: | ---: |
| Query removal only | 1.184 | 1.17 | 18,016 |
| Previous compiler (retirement) | 1.225 | 1.21 | 16,612 |
| Same binary, keep environments | 1.238 | 1.23 | 17,964 |
| Same binary, release environments | 1.214 | 1.20 | 16,608 |
| Experimental module range index | 1.236 | 1.23 | 16,512 |

Every variant generated identical C. The controlled comparison does not
reproduce the earlier 11–13% retirement slowdown. This is not proof of no
regression on all graphs. A module-range index replacing the location
dictionary was discarded: it reduced peak bytes by about 1.5% but did not
reduce dictionary clones or measured time. The remaining copies instead come
from the growing result-signature cache.

The controlled [raw samples](../benchmarks/memory/declaration-retirement-control-clang17.json)
record the temporary instrumentation. To reproduce the toggle from the
preceding declaration-lifetimes archive, insert `#include <stdlib.h>` and add
`if (getenv("SIRIUS_BENCH_KEEP_ENVIRONMENTS")) return p0;` at entry of the generated
`f214(R267 p0, uint64_t p1)` definition. The source graph and generated C for
that revision identify this function as `release_completed_environment`;
its caller transfers ownership of `p0`, so the early return transfers it
unchanged. This is a measurement-only, non-audited build, not a production
compiler change. Use `ordinary_modules_fixture(root, 64, 32)` from the timing
runner and pin alternating runs of the same executable with `taskset`. Do
not apply the generated-C hook to other revisions without checking the ABI.

Ordinary-only modules now store pending markers and inferred types in an
`Array[i64]` indexed by declaration ID relative to the module base. Their
parameter types are already concrete, so these jobs need no string cache
key. The ordinary module's exports are fully typed before retirement; its
scratch cache can be released with its declaration environment. Generic
children, and ordinary results in retained mixed/template environments,
continue using the persistent dictionary. A standalone caller registering a
second environment before retiring the first uses the persistent cache for
the second rather than overwriting the first scratch range. The existing
transaction snapshots preserve rollback of both stores, the type table and
the generic budget.

Matched Clang 17 `-O0 -DSIRIUS_MEMORY_PROFILE -DSIRIUS_OWNERSHIP_PROFILE`
compilers on the 64-module fixture give:

| Counter | Before | After |
| --- | ---: | ---: |
| Dictionary clones | 64 | 0 |
| Dictionary entries copied | 64,512 | 0 |
| Integer array clones | 6,147 | 6,211 |
| Integer array cells copied | 6,723 | 8,771 |
| String creations | 1,930,321 | 1,924,177 |
| Allocation calls | 2,747,536 | 2,674,888 |
| Peak requested heap bytes | 13,208,495 | 12,982,555 |
| Live requested bytes on exit | 0 | 0 |

The new cache replaces the accumulated dictionary copies by one 32-cell
array snapshot per module; it does not eliminate rollback snapshots. These
process-wide counts use both profiling flags, which can affect allocation
sizes; compare only matched builds. The [raw profiles](../benchmarks/memory/local-result-cache-64x32-profile-clang17.json)
include the discarded range experiment and are reconciled by the existing
profile parsers. Generated C hashes agree across all variants. The ordinary
scalar cache and environment release are independent of the still-retained
source graph and declaration-location dictionary.

Seven alternating CPU-pinned runs of the non-profiled compilers show modest
wall-time differences: 64 modules / 2,048 ordinary inferred functions,
1.21 s to 1.18 s (CPU 1.21 s to 1.16 s, peak RSS 16,776 to 16,252 KiB);
512 ordinary forward dependencies, 0.13 s to 0.12 s; 96 generic call sites,
0.06 s to 0.07 s. The last difference is one GNU time measurement increment
and remains a possible regression, not evidence of a universal speedup.
All variants emit identical C and the runner checks the native result.
Raw measurements: [many modules](../benchmarks/memory/local-result-cache-64x32-clang17.json),
[forwarding chain](../benchmarks/memory/local-result-cache-forward512-clang17.json),
[generic calls](../benchmarks/memory/local-result-cache-generic-clang17.json).
The timing runner now records CPU time in addition to wall time and RSS.
Five alternating compilations of the exact preceding compiler source graph
measure 5.114 s to 5.100 s wall time (CPU 5.09 s to 5.08 s, RSS 37,160 to
36,852 KiB). The emitted C is byte-identical. See [self-compilation samples](../benchmarks/memory/local-result-cache-self-clang17.json).

The local scratch cache is valid until a module is published. A retired
ordinary module's old unresolved declarations should not be rechecked through
that resolver; later imports use the published concrete signatures. Persistent
results from imported generic calls survive retirement. Regression coverage
exercises this path, earlier snapshots, and failed ordinary batches that had
already resolved a generic dependency and interned a new type.

## Tenth slice: reusing ordinary checked facts

A successful result-only attempt already computes all body-local lowering
facts. Rechecking an ordinary body after its signature is inferred repeats
its context preparation, name lookup, expression typing, node rewrites and
conversion bookkeeping. Reusing the result-only check is safe only when its
source/declaration identity, canonical type IDs and effective signature are
unchanged. The result-resolution transaction already provides that boundary.

Two implementations were measured with Clang 17 `-O0` compiler builds:

- A dictionary of per-function compact body records retained all successful
  ordinary attempts until the final module check. This increased peak RSS
  for the 512-function fixture (6,460 to 6,784 KiB) without a timing benefit.
  The experiment was discarded.
- The retained implementation transfers successful ordinary attempts into one
  module-local checked arena, sized once for the module. It retains rewritten
  nodes only through the usual copy-on-write parsed-node array and aggregates
  type/reference arrays, constructor/match facts and conversions. Requests
  are grouped by caller and replayed in source order, not dependency order.
  Ready bits skip completed intervals in the subsequent module check; annotated
  bodies and previously resolved signatures without checked facts follow the
  existing checker. A failed batch discards the arena along with its tentative
  type/signature updates. No checked arena is added to the persistent resolver.

The selected result-only attempt still uses body-local arrays. Only one
module-sized arena is assembled, rather than one per function; the final
module check passes it to the existing lowering path. Generic dependencies
remain signature-only, even when resolved during this batch. The implementation
is deliberately limited to the currently checked module, so large retained
mixed/template environments do not accumulate checked bodies.

Matched timings (five or seven alternating measured runs after warm-up,
10 ms timer resolution) and native-output checks:

| Workload | Reference | Per-body experiment | Shared arena |
| --- | ---: | ---: | ---: |
| 512 independent functions | 140–150 ms | 150 ms | 140 ms |
| 64 modules x 32 ordinary functions | 840–880 ms | 820 ms | 830 ms |
| 512-function forwarding chain | 90 ms | 90 ms | 90 ms |
| 96 generic call sites, inferred blind results | 40–50 ms | 40 ms | 50 ms |
| 128 functions x 32 additional statements | 370–420 ms | 450 ms | 360 ms |

Each matched pair emits byte-identical C. Samples were taken in separate runs,
so compare each candidate with its own paired baseline, not the two candidate
medians directly. The larger-body timing samples were noisy; these results do
not establish a general compilation speedup. The shared arena's peak RSS on
512 functions is 6,472 KiB versus 6,464 KiB reference.

Matched `-O0 -DSIRIUS_MEMORY_PROFILE -DSIRIUS_OWNERSHIP_PROFILE` builds show
less allocation work while keeping requested peak heap approximately unchanged
or lower:

| Workload | Allocation calls before / after | Peak requested bytes before / after |
| --- | ---: | ---: |
| 512 functions | 509,405 / 500,740 | 3,100,304 / 3,100,303 |
| 64 x 32 modules/functions | 2,674,888 / 2,601,046 | 12,982,546 / 12,982,545 |
| 128 x 32 statements | 792,777 / 740,594 | 6,655,995 / 6,408,186 |

All memory ledgers report zero live bytes on exit. On the many-module fixture
64 empty dictionary clones appear, but the result cache still has no
accumulating dictionary-entry copies. The shared-arena approach is retained
for avoiding duplicated semantic work, with 1.7–6.6% fewer allocation calls
on the measured fixtures and no established peak-heap regression. Raw samples:
[512 ordinary](../benchmarks/memory/checked-facts-arena-ordinary512-clang17.json),
[many modules](../benchmarks/memory/checked-facts-arena-modules64x32-clang17.json),
[forwarding](../benchmarks/memory/checked-facts-arena-forward512-clang17.json),
[generic](../benchmarks/memory/checked-facts-arena-generic-clang17.json),
[larger bodies](../benchmarks/memory/checked-facts-arena-body128x32-clang17.json),
[allocation profiles](../benchmarks/memory/checked-facts-arena-profile-clang17.json).
Discarded experiment samples have the `checked-facts-per-body-` prefix in
`benchmarks/memory/`. Reproduce the timing comparisons with
`tools/benchmark_prepared_declarations.py`, supplying `--ordinary-functions 128
--body-steps 32` for the larger-body fixture. The optional profile compiler
arguments accept matched builds using the above profiling flags and reconcile
allocation and memory totals separately from timing.

Five alternating CPU-pinned compilations of the exact preceding compiler
source graph, after the regression runs finished, measure 3.515 s to 3.741 s
wall time (CPU 3.50 s to 3.72 s), and 37,196 to 37,408 KiB peak RSS.
The generated C is byte-identical. This is a 6.4% wall-time regression in
that sample, despite the allocation savings on inferred-body workloads.
See [self-compilation measurements](../benchmarks/memory/checked-facts-arena-self-clang17.json).
An earlier concurrent sample was discarded due to test-build contention.
The added cache-mode tests in the common checker are a candidate cost, not
an established attribution. Retain the checked-fact reuse for now, but
investigate the no-inference path before expanding the cache.

All 104 regression scripts passed, including both unchanged allocation
budgets, the independent generation-2 bootstrap, full compiler ARC audit,
and the expanded 40 valid/29 invalid inference suite. The declaration
rollback drivers pass Clang ASan/UBSan with exact ARC reconciliation. A new
mixed annotated/inferred native case checks union conversions, match fields,
contextual array returns and generic request order, with byte-identical C
against the reference for all ownership policies, Clang sanitizers and a GCC
native run. Full GCC compiler testing and Windows were not run.

## Next slice: compact generic lowering

- Generic instances still recheck selected bodies and allocate full-module
  placeholder arrays for lowering. Measure this independently before retaining
  generic checked instances across modules. Compact selected-body lowering
  should not require any persistent arena or change canonical type IDs.
- Unresolved dependencies may still cause body-prefix retries. Investigate
  resumable checking only if measurements establish a material cost.
- Investigate releasing obsolete declaration locations and source graph data
  independently if memory profiles justify the changes. Do not introduce
  general compile-time reflection as a substitute for ordinary generic typing.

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

## Unified result inference measurements

Matched Clang 17 `-O0` compiler builds from the preceding result-resolver
archive and the current bootstrap. Seven alternating measured runs after
warm-up using `tools/benchmark_prepared_declarations.py --infer-result` for
96 generic call sites (48 inferred and 48 named instances, 80 unused templates).
Use `--ordinary-functions 128 --unused 0` or `--ordinary-functions 512 --unused 0`
for the ordinary workloads; each calls that many independent, fully
parameter-annotated functions with omitted integer result annotations.
Generated C is byte-identical across versions and both native results are
checked. GNU time has 10 ms resolution.

| Workload | Previous | Unified | Peak RSS before / after |
| --- | ---: | ---: | ---: |
| 96 generic call sites | 0.05 s | 0.05 s | 5,220 / 5,184 KiB |
| 128 ordinary inferred functions | 0.03 s | 0.05 s | 4,804 / 4,864 KiB |
| 512 ordinary inferred functions | 0.14 s | 0.40 s | 6,344 / 6,644 KiB |
| Previous compiler source graph | 3.697 s | 3.521 s | 37,720 / 37,244 KiB |

The self-compilation sample uses five alternating runs after warm-up and
produces byte-identical C. There is no demonstrated general speedup. The
ordinary workload exposes a substantial scaling regression: each omitted
ordinary result now runs a concrete selected-body check, including
module-sized node-index arrays, before the ordinary body pass. The 512-function
case is about 2.9 times slower. This is an architectural migration, not a
performance optimization. Resolve the stack guard and avoid repeated
module-sized body checks before considering this implementation mature.
Raw samples: [generic](../benchmarks/memory/unified-results-generic-clang17.json),
[128 ordinary](../benchmarks/memory/unified-results-ordinary128-clang17.json),
[512 ordinary](../benchmarks/memory/unified-results-ordinary512-clang17.json),
[self-compilation](../benchmarks/memory/unified-results-self-clang17.json).

All 104 regression scripts passed with Clang. The expanded inference suite
passes 35 ARC-audited valid and 28 invalid cases under Clang and GCC; standalone
ordinary inferred function references and managed results are also covered.
The prepared-declaration driver passes Clang ASan/UBSan and exact ARC
checkpoints. The independent generation-2 bootstrap, full compiler-process ARC
audit and both unchanged allocation budgets pass. A 17-function ordinary
forwarding chain compiles with the preceding compiler but now receives a depth
diagnostic (also with a 4 MiB process stack); an annotated anchor permits a
longer chain. Windows, interpreter execution and GCC sanitizer validation of
the large semantic driver were not tested.

## Sixth-slice validation and compiler cost

The primary regression in the previous slice came from visiting and populating
module-sized semantic arrays for each inferred signature. The body-local
experiment isolates this cost without changing dependency scheduling. See the
paired measurements below.

Ownership-profile runs of the two committed compiler C sources, each built
with Clang 17 `-O0 -DSIRIUS_OWNERSHIP_PROFILE -DS_DICT_PROFILE`, confirm
that the regression is in semantic storage traffic. The workload is the
same 512 independent ordinary functions used by the timing runner; both
profiled compilers emit identical C. Counters are process-wide, not exclusive
semantic-phase measurements.

| Counter | Unified | Iterative/body-local |
| --- | ---: | ---: |
| Allocator calls | 2,085,844 | 645,848 |
| Generic arrays created | 296,598 | 34,966 |
| Generic array cells copied | 262,656 | 512 |
| Integer array retains | 3,348,262 | 209,702 |
| Dictionary entries copied | 524,288 | 130,816 |
| Strings created | 345,916 | 345,916 |

Raw counters: [512 ordinary](../benchmarks/memory/iterative-results-ordinary512-profile-clang17.json).
For reproduction, generate the ordinary fixture using
`tools/benchmark_prepared_declarations.py`'s `ordinary_fixture`, compile each
version's `bootstrap/compiler.c` with the above defines and its matching
runtime, and run `--compile-modules <fixture-directory> Main <output.c>`.

The remaining 130,816 dictionary entries are exactly the sum of the first
511 integers: result-cache snapshots still impose one CoW copy per
independently resolved ordinary signature. This should be investigated as a
separate transaction-boundary optimization if larger modules demonstrate a
need. The dependency scheduler retries a blocked body from its start; it is
not a resumable per-node continuation, so many uncached dependencies in one
large body can still repeat significant work.

Seven alternating runs with Clang 17 `-O0` compiler builds (GNU time, 10 ms
resolution) compare the previous unified resolver and the new implementation.
All timed outputs are byte-identical across each pair; generated programs
are built and executed once per variant by the timing runner.

| Workload | Previous unified | Iterative/body-local |
| --- | ---: | ---: |
| 128 independent ordinary functions | 0.05 s | 0.03 s |
| 512 independent ordinary functions | 0.40 s | 0.14 s |
| 1,024 independent ordinary functions | 1.32 s | 0.32 s |
| 96 generic call sites | 0.04 s | 0.04 s |

A separate matched comparison against the older symbolic implementation
measures 0.15 s for both variants on the 512 independent functions. On a
512-function forward chain (`--ordinary-functions 512 --forwarding`), the
symbolic fixed-point solver takes 0.85 s, whereas the new dependency worklist
takes 0.09 s. The previous unified resolver rejects the chain. A separate
512-function fixture compiled with the new resolver under a 4 MiB process
stack and executed correctly.

Raw timings: [128](../benchmarks/memory/iterative-results-ordinary128-clang17.json),
[512](../benchmarks/memory/iterative-results-ordinary512-clang17.json),
[1024](../benchmarks/memory/iterative-results-ordinary1024-clang17.json),
[old symbolic comparison](../benchmarks/memory/iterative-results-symbolic512-clang17.json),
[forward chain](../benchmarks/memory/iterative-results-forward512-clang17.json),
[generic](../benchmarks/memory/iterative-results-generic-clang17.json).

All 104 regression scripts passed with Clang. The expanded inference suite
passes 39 ARC-audited valid and 28 invalid programs with both Clang and GCC.
The prepared-declaration driver (including failure after resolving a sibling
and interning new types) passes Clang ASan/UBSan and exact ARC checkpoints.
Both original allocation budgets, independent generation-2 bootstrap and
compiler-process ARC audit pass. Windows, interpreter execution and GCC
sanitizers for the large semantic driver were not tested.

Five alternating self-compilation runs (compiling the previous unified
compiler's source graph) give 3.324 s / 35.71 MiB for the baseline and
3.390 s / 36.01 MiB for the new resolver. Output remains byte-identical.
The small increase (2.0% wall time and 0.8% peak RSS) does not establish a
significant regression, but the specialized inference improvement is not a
general compiler speedup. [Raw self-compilation samples](../benchmarks/memory/iterative-results-self-clang17.json).
