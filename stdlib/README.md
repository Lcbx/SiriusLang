# Standard library — porting references

The native-tested [`Std.FunctionalCore`](Std/FunctionalCore.sirius) module provides ordinary sequential rank-one array transformations. Include the module in the explicit source root and use `import Std.FunctionalCore alias F`; no implicit library search path exists.

| Operation | Semantics |
| --- | --- |
| `map(values, callback)` | Transform each element into a typed result. |
| `filter(values, predicate)` | Keep matching elements in input order. |
| `fold(values, initial, callback)` | Left fold with `callback(accumulator, element)`; empty input returns `initial`. |
| `scan(values, initial, callback)` | Left fold retaining every state, starting with `initial`; result length is input length plus one. |
| `map_with_context(values, context, callback)` | Map using `callback(element, context)` with explicit context rather than capture. |
| `zip_with(left, right, callback)` | Pairwise mapping using `callback(left_element, right_element)`; stops at the shorter input. |
| `generate(count, callback)` | Construct elements using `callback(index)` for zero-based indices; nonpositive counts return an empty array. |
| `map_indexed(values, callback)` | Map using `callback(index, element)`, with zero-based indices. |
| `count_if(values, predicate)` | Count matching elements. |
| `find_index(values, predicate)` | First matching zero-based index, or `-1` if none. |
| `any(values, predicate)` / `all(values, predicate)` | Short-circuit at the first true/false result respectively; empty input gives `false`/`true`. |
| `map_same(values, callback)` / `map_append(values, callback, output)` | Earlier generic helpers for same-type updates and appending into a supplied output. |

Named type patterns relate the input, accumulator, context and result types; callbacks may take and return managed values. Empty inputs do not invoke callbacks. Exact-size results reserve their capacity; filtering grows only for accepted elements. All returned values preserve ordinary CoW semantics, including saved scan states. No broadcasting or fusion is implied by these sequential helpers.

The three historical modules below remain porting references, not supported modules. They are not automatically imported, built or tested by the active compiler.

| Module | Original role | Main porting dependencies |
| --- | --- | --- |
| [`Std.Functional`](Std/Functional.sirius) | Remaining aggregate-producing array algorithms (`partition`, `zip`, `enumerate`) | Generic records or structural record construction; lambda syntax remains deferred |
| [`Std.Numeric`](Std/Numeric.sirius) | Checked matrix operations | `f64`, record and union syntax, design-conformant numerical behavior |
| [`Std.Filesystem`](Std/Filesystem.sirius) | Directory walking and structured filesystem results | Current record syntax and exposed directory/error primitives |

The current compiler provides a small built-in core instead (`len`, `str`, console output, arguments and text-file I/O, plus collection operations). The core also provides callback-first reference intrinsic `map_intrinsic(f, a, ...)` and scalar C interop. The historical `Std.Functional` module itself is not supported; its helpers other than those constructing new record shapes have been ported into `Std.FunctionalCore`. Named `Fn` values (including managed signatures) and bounded callback specialization are supported; generic function references, lambda syntax and general type-query syntax remain gaps. Runtime C functions alone do not establish source-language support.

When porting a module, check the [language design, §10](../LANGUAGE_DESIGN.md#10-standard-library), adapt the API to current semantics and add native, invalid-input and ownership tests. Prefer implementing general missing language features over special-casing legacy library code. The eventual module root and import search policy are still design work; the current compiler uses one explicit source root.
