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

## Next slice: demand-driven concrete checking

1. Separate module declaration/type preparation from checking an individual
   concrete function body. Retain the defining-module environment; do not
   copy the whole syntax arena for each dependency.
2. Discover specialization dependencies when checking concrete calls. Use a
   declaration-ID/argument-type-ID cache for concrete signatures and checked
   bodies. An explicit return type can be registered before visiting the body
   and anchors ordinary recursion; an unresolved inferred cycle is an error.
3. For omitted return annotations, infer from checked return expressions in the
   concrete body rather than a symbolic shadow checker. All returns must
   agree, and contextual conversions must still have a valid target type.
4. Lower from cached checked instances after dependency resolution; preserve
   deterministic function ordering, ownership/ARC and bounded specialization.
5. Retire `ResultRule`, string projection paths, `legacy_pattern_rule` and the
   callback-specific type-query parser once equivalent source coverage exists.
   Do not add a general compile-time evaluator to solve this narrower problem.

Validate against structural records with unequal layouts, named and mixed
parameters, imported/private definitions, recursive and forwarding calls,
managed aggregates, deterministic emitted C, both allocation budgets and the
self-hosted bootstrap. Compare compiler time and memory before promoting any
new scheduling or caching strategy.

## Validation and compiler cost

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
