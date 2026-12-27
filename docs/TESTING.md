# Choosing tests

Run from the root with Python assertions enabled and a C11 toolchain.

## Normal workflow

```sh
python tools/test_all.py --list --match '*lexer*' --match '*frontend*'
python tools/test_all.py --match '*lexer*' --match '*frontend*'
python tools/test_all.py
```

`--match` and `--exclude` accept quoted shell patterns against script names or stems. `--jobs` defaults to at most four scripts. `--timeout` is per script (0 disables it). `--fail-fast` finishes already running scripts and skips pending ones. Standalone suites are also runnable from `tests/`. Toolchain and compiler overrides are described in [tooling](TOOLING.md#test-configuration).

After a compiler change, run `python tools/generate_bootstrap.py` and `python tools/generate_bootstrap.py --check` before the full suite. The independent bootstrap suite also builds a clean copy and executes a generated snapshot program.

## Selecting ownership modes

```sh
python tools/test_all.py --match 'test_rewrite_soa_*' --ownership default --ownership reuse-slots
python tests/test_rewrite_loan_mir.py --ownership combined-reuse
```

Choices are `default`, `reuse-slots`, `conservative`, `scope-drops`, `combined-drops` and `combined-reuse`. These select repeatable fixture matrices. Fixed comparisons and fault tests retain their required modes. Omit the option for full coverage. Participating suites use `ownership_policies()` from `test_support` to select the matrix. [Compiler policies](TOOLING.md#alternate-ownership-modes)

## Focused suites by affected area

Names below omit the `tests/test_rewrite_` prefix and `.py` suffix. For example,
`lexer` means `python tests/test_rewrite_lexer.py`. The list is deliberately
selective; use `python tools/test_all.py --list --match '*term*'` to discover
related suites and check their contents when choosing coverage.

| Change affects | Start with | Also check |
| --- | --- | --- |
| Tokens, indentation, literals, parser or syntax | `lexer`, `parser_state`, `frontend` | `compiler` and the feature suite; include valid and malformed input and diagnostics. Lexer golden fixtures live in `tests/lexer_fixtures/` and `tests/lexer_expected/`. |
| Types, semantic checking, records, enums, unions or match | `types`, `frontend`, `records`, `enums`, `unions`, `match` | `record_literals`, `optionals`, `equality`, `contextual_unions` or `generic_match` when affected; include rejection and exhaustiveness cases. |
| Functions, callbacks or generics | `functions`, `function_values`, `generics`, `named_generics` | `generic_references`, `inferred_generics`, `functional_core`, `callback_result` and `managed_function_values` as applicable. |
| Source modules, imports or specialization | `modules`, `linked_modules`, `generics` | `imported_unions`, `named_generics`, `prepared_declarations` and `source_graph_lifetime` when affected. Exercise linked modules as well as single files. |
| MIR lowering, verification or C emission | `compiler`, plus the feature suite | `ownership_ir`, `layout`, `slots` or the relevant IR-driver suite for changed instructions or layouts. Test malformed MIR where verification changes and execute generated C. |
| Reference MIR interpreter | `mir_interpreter` | Differential native/interpreter tests for supported operations, traps and unsupported cases; add relevant collection or type suites. The interpreter is partial and does not validate ownership optimization. |
| Ownership, borrow inference, ARC or cleanup | `borrows`, `ownership_ir`, `early_drops`, `arc_edges`, `arc_roots`, `arc_mir` | Relevant `*_take`, `loan_*`, `slot_occupancy` and feature suites; exercise managed values, snapshots and alternate paths. Consider compiler-process auditing below. |
| Arrays, dictionaries, records or CoW updates | `arrays`, `managed_arrays`, `dictionaries`, `records`, `nested_updates` | Choose relevant `nested_*`, `recursive_updates`, `array_*`, `collection_*` and `*_take` suites. Include shared and unique buffers, snapshots, bounds and managed elements. |
| Explicit SoA | `explicit_soa`, `soa_inline`, `soa_managed`, `soa_projection`, `soa_replacement` | Select `soa_gather`, `soa_scatter`, `soa_column_writes`, `soa_append` or `soa_kernels` for the operation; check independent column CoW and length mismatch where relevant. |
| Numeric operations, array kernels, fusion or reuse | `f64`, `f64_array`, `array_arithmetic`, `array_fusion`, `array_reuse` | `fma`, `f64_fusion`, `f64_reuse`, `array_ranges`, `array_regions` or `soa_kernels` as applicable. Check numerical semantics, shape errors, traps and snapshots. |
| Strings, I/O, native interop or runtime ABI | `string_emission`, `io`, `ffi` | Relevant `integer_format`, `string_concat_fusion`, `static_literals`, ARC and collection suites. Check native execution and managed lifetimes for changed runtime contracts. |
| Build, test harness or bootstrap | `tooling`, `bootstrap` | Run the affected command directly as well; the bootstrap suite ignores compiler overrides to test the seed independently. |
| Standard library | `functional_core`, `callback_result`, `function_values` for `Std.Functional`; `generic_match` for `Std.Types` | Include native linked-module, invalid-input and ownership cases for the changed API. Historical modules are porting references. |

## Repository layout

`python tests/test_rewrite_layout.py` checks benchmark/profiler placement and names,
the complete [runner inventory](../benchmarks/README.md#runner-inventory), documented
commands and links, and standalone `--help` for every runner without a toolchain or
`PYTHONPATH`. It runs in the full suite and checks new runners automatically.
After moving a runner, also run its relevant native regression suites so that
subprocess paths, imported parsers and output validation are exercised.

## Additional checks when relevant

- For compiler-process ARC changes, run `python tools/test_all.py --audit-compiler` and `python tools/generate_bootstrap.py --audit-compiler --check`. Fixture ARC tests exercise emitted programs separately. [Auditing](TOOLING.md#arc-checkpoints)
- For borrowing, slot reuse or sparse initialization, select the relevant loan and occupancy suites and explicitly enable `sparse_init` on Linux x86-64 with Clang and MemorySanitizer. [Opt-in commands and limits](TOOLING.md#ordinary-emission-checks)
- For performance changes, check correctness first and compare against a matched baseline. Keep reports in `.build/`. [Benchmark protocols](../benchmarks/README.md)
- For native portability and argument handling, test applicable hosts, including Windows with MinGW GCC. The `io` suite covers Unicode paths and argument boundaries. Record the toolchains used.
