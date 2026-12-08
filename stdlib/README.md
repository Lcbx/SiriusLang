# Standard library — porting references

The provisional [`Std.FunctionalCore`](Std/FunctionalCore.sirius) module is native-tested and contains ordinary generic unary `map`, same-type mapping and mapping into a supplied output array. Its unary `map[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]` reserves the result using ordinary named type parameters, without invoking the callback. It requires the caller to include it in the explicit source root; no implicit library search path exists. These three historical modules are retained from the original compiler, under the intended `Std` namespace. They are not automatically imported, built or tested by the active compiler. All three failed when imported into a minimal current source-module graph (December 5, 2026).

| Module | Original role | Main porting dependencies |
| --- | --- | --- |
| [`Std.Functional`](Std/Functional.sirius) | Map, filter, fold, scan, zip and other array algorithms | Noncapturing callback values, specialization, supported record syntax; some definitions use `f64` |
| [`Std.Numeric`](Std/Numeric.sirius) | Checked matrix operations | `f64`, record and union syntax, design-conformant numerical behavior |
| [`Std.Filesystem`](Std/Filesystem.sirius) | Directory walking and structured filesystem results | Current record syntax and exposed directory/error primitives |

The current compiler provides a small built-in core instead (`len`, `str`, console output, arguments and text-file I/O, plus collection operations). The core also provides callback-first reference intrinsic `map_intrinsic(f, a, ...)` and scalar C interop. The historical `Std.Functional` module is not ported. Named scalar `Fn` values and bounded callback specialization are now implemented; managed signatures, lambda syntax and general type-query syntax remain gaps. Runtime C functions alone do not establish source-language support.

When porting a module, check the [language design, §10](../LANGUAGE_DESIGN.md#10-standard-library), adapt the API to current semantics and add native, invalid-input and ownership tests. Prefer implementing general missing language features over special-casing legacy library code. The eventual module root and import search policy are still design work; the current compiler uses one explicit source root.
