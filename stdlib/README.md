# Standard library — porting references

There is no supported Sirius standard library yet. These three modules are retained from the original compiler, under the intended `Std` namespace. They are not automatically imported, built or tested by the active compiler. All three failed when imported into a minimal current source-module graph (December 5, 2026).

| Module | Original role | Main porting dependencies |
| --- | --- | --- |
| [`Std.Functional`](Std/Functional.sirius) | Map, filter, fold, scan, zip and other array algorithms | Noncapturing callback values, specialization, supported record syntax; some definitions use `f64` |
| [`Std.Numeric`](Std/Numeric.sirius) | Checked matrix operations | `f64`, record and union syntax, design-conformant numerical behavior |
| [`Std.Filesystem`](Std/Filesystem.sirius) | Directory walking and structured filesystem results | Current record syntax and exposed directory/error primitives |

The current compiler provides a small built-in core instead (`len`, `str`, console output, arguments and text-file I/O, plus collection operations). Runtime C functions alone do not establish source-language support.

When porting a module, check the [language design, §10](../LANGUAGE_DESIGN.md#10-standard-library), adapt the API to current semantics and add native, invalid-input and ownership tests. Prefer implementing general missing language features over special-casing legacy library code. The eventual module root and import search policy are still design work; the current compiler uses one explicit source root.
