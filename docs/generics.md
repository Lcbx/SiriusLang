# Specialization and result inference

See [supported syntax](LANGUAGE_SUBSET.md#source-modules-and-specialization). This describes the current implementation in `src/semantic.sirius`, `src/modules.sirius` and `src/lower.sirius`.

## Signatures and specialization

Named type patterns bind canonical argument types, enforce repeated-variable consistency and instantiate an explicit result. Type names are substituted into local annotations and constructors; they are not runtime values. Unannotated parameters remain independently specialized by concrete type, including structural field access across distinct layouts. Named parameters must be argument-inferred; named generics require explicit result annotations. `Fn.result_type` has been removed; `Std.FunctionalCore.map` uses `Array[R]`.

`prepare_declarations` collects module-local records, constructors, labels, imports and signatures. `check_prepared` and the concrete checker consume the prepared namespace with the current canonical type table. The template signature stays unchanged; selected concrete bindings and return context are separate. A successful body check publishes the instance signature for lowering. `SpecializationRequest` records caller, source origin, target, effective argument types and result. The linker translates local/imported IDs to global declarations and uses surviving MIR origins to avoid scheduling pruned calls. The bounded MIR worklist caches instances by defining declaration and canonical argument IDs; unused templates are removed before final verification.

## Result resolution

Ordinary and blind generic omitted results use the same concrete body checker. A selected result-only attempt uses body-local nodes, type/reference arrays and parameter bindings. A blocked call returns a `ResultDemand` to the explicit depth-first `resolve_jobs` worklist. Resolve the dependency, then retry the blocked body; active keys diagnose recursive inference cycles, while explicitly annotated results anchor recursion. No secondary symbolic expression checker or recursive native checker frames are required. The generic result and MIR instance budgets are each 128; ordinary results do not consume them.

Ordinary roots in one module share a transaction. Type interning, result caches and checked facts are tentative until success; a failed check publishes no partial state. `ResultResolver` retains prepared namespaces for late generic demands, and persistent results are keyed by declaration and effective arguments. An ordinary-only module uses a declaration-indexed `Array[i64]` scratch cache instead of accumulating dictionary copies. After checking, lowering and export, `release_completed_environment` releases the ordinary namespace and scratch cache. Location IDs and persistent generic results remain valid; retired environments cannot be reopened. Parsed source graphs are owned separately. If a standalone caller registers a second unfinished environment, it uses persistent storage rather than overwriting the first scratch range.

## Reusing checked facts

Successful ordinary result checks transfer body-local facts into a single module-local `BodyFacts` arena: rewritten nodes, types, references, constructor/match facts, conversions and requests. Ready bits avoid repeating completed checks; requests replay in source order. Annotated bodies and already-resolved signatures without facts use the ordinary checker. Failed batches discard the arena. Generic dependency checks remain signature-only; concrete generic lowering rechecks selected bodies. No persistent checked-body cache is added to the resolver.

A previous dictionary of per-function body records and a module-range index were discarded after matched experiments showed no useful tradeoff. The shared arena reduces repeated checking and allocation work, but the latest self-compilation comparison indicated a slowdown. Recheck the no-inference path before expanding this mechanism; the cause is not established.

## Validation and next work

Regression coverage: `tests/test_rewrite_named_generics.py`, `test_rewrite_inferred_generics.py`, `test_rewrite_prepared_declarations.py` and `test_rewrite_generics.py` (all under `tests/`). Cover long dependency chains, recursive anchors, rollback after a later failed root, retired environments, mixed annotated/inferred bodies, source-order requests and generic/ordinary limits. Compare native results and generated C, not just inferred signatures.

Use matched compiler executables with `tools/benchmark_prepared_declarations.py --reference OLD --compiler NEW --ordinary-functions 512 --json .build/results.json`. Add `--forwarding` for chains, `--ordinary-modules 64 --ordinary-functions 32` for namespace lifetimes, or `--infer-result` for blind generic results (omit `--ordinary-functions`). Profile builds can be supplied separately. See [benchmark protocols](../benchmarks/memory/README.md). Pending work is in [TODO](../TODO.md).
