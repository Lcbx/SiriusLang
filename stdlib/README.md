# Standard library

Place [`Std.Functional`](Std/Functional.sirius) under the source root and use `import Std.Functional alias F` for sequential rank-one array transforms.

| Operation | Semantics |
| --- | --- |
| `map(values, callback)` | Transform each element into a typed result. |
| `filter(values, predicate)` | Keep matching elements in input order. |
| `fold(values, initial, callback)` | Left fold with `callback(accumulator, element)`; empty input returns `initial`. |
| `scan(values, initial, callback)` | Left fold retaining every state, starting with `initial`; result length is input length plus one. |
| `map_with_context(values, context, callback)` | Map using `callback(element, context)` with explicit context rather than capture. |
| `zip_with(left, right, callback)` | Pairwise mapping using `callback(left_element, right_element)`; stops at the shorter input. |
| `zip(left, right)` | Pairwise structural records `{left = ..., right = ...}`; stops at the shorter input. |
| `enumerate(values)` | Structural records `{index = ..., value = ...}` with zero-based indices. |
| `partition(values, predicate)` | One traversal into `{matched = ..., unmatched = ...}` in input order. |
| `generate(count, callback)` | Construct elements using `callback(index)` for zero-based indices; nonpositive counts return an empty array. |
| `map_indexed(values, callback)` | Map using `callback(index, element)`, with zero-based indices. |
| `count_if(values, predicate)` | Count matching elements. |
| `find_index(values, predicate)` | First matching zero-based index, or `-1` if none. |
| `any(values, predicate)` / `all(values, predicate)` | Short-circuit at the first true/false result respectively; empty input gives `false`/`true`. |
| `map_same(values, callback)` / `map_append(values, callback, output)` | Earlier generic helpers for same-type updates and appending into a supplied output. |

Callbacks can take and return managed values. Empty inputs skip callbacks. Exact-size results reserve capacity and ordinary CoW preserves snapshots.

[`Std.Types`](Std/Types.sirius) provides `narrow[S, T](value: S) -> Optional[T]` using generic match patterns and set subtraction. `T` must be a nonempty proper subset of `S` from the same parent. A successful result preserves the payload and remaps the tag. Import `Std.Types alias N` to call `N.narrow[Source, Subset](value)`.

[`Std.Filesystem`](Std/Filesystem.sirius) is a porting reference, not a usable
current library: its record bodies use unsupported syntax and its directory and
error helpers are not exposed by the active compiler. The accepted
[whole-file API](../docs/LANGUAGE_DESIGN.md#10-standard-library) uses a library
`Result[T, E]`, reports invalid UTF-8 and provides separate byte operations;
generic unions, `u8` and the required native adapters are pending.

## Porting references

| Module | Original role | Main porting dependencies |
| --- | --- | --- |
| [`Std.Numeric`](Std/Numeric.sirius) | Checked matrix operations | `f64`, record and union syntax, design-conformant numerical behavior |
| [`Std.Filesystem`](Std/Filesystem.sirius) | Directory walking and structured filesystem results | Port record syntax and implement the chosen library APIs and native adapters |

When porting a module, check the [library design](../docs/LANGUAGE_DESIGN.md#10-standard-library) and add native, invalid-input and ownership tests.
