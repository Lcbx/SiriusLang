# Choosing tests

Run commands from the repository root with Python 3.10+ and a C11 compiler.
Tests require Python assertions; do not use `python -O` or `PYTHONOPTIMIZE`.
The focused suites below are starting points: select every affected area, including
the language feature that uses a changed compiler or runtime mechanism. Add a
regression for a new behavior or a concrete failure, and inspect the relevant
suite for existing fixtures and its coverage.

## Normal workflow

1. Run focused suites while developing. For example:

   ```sh
   python tools/test_all.py --list --match '*lexer*' --match '*frontend*'
   python tools/test_all.py --match '*lexer*' --match '*frontend*'
   ```

   `--match` and `--exclude` accept shell-style patterns matched against each
   script's name or stem, not fixture names. Repeated matches are alternatives;
   exclusions still apply. Quote patterns so the shell does not expand them.
   `--list` previews selection. The runner executes up to four scripts at once
   by default (or fewer if the machine has fewer CPUs); set `--jobs 1` for
   sequential execution or choose another limit with `--jobs`. Output is grouped
   by script as each finishes. `--fail-fast` stops starting new scripts after a
   failure, while already running scripts finish. `--timeout` sets a per-script
   limit in seconds (0 disables it). Individual
   scripts can also be run as `python tests/test_rewrite_lexer.py`.
   To shorten repeated native builds, [select ownership modes](#selecting-ownership-modes).
2. If compiler sources in `src/` change, regenerate the committed seed and
   verify the fixed point:

   ```sh
   python tools/generate_bootstrap.py
   python tools/generate_bootstrap.py --check
   ```

   Regeneration checks the self-hosting fixed point but does not run fixtures.
   The bootstrap regression also checks a clean copy, the committed seed and a
   native program built with the regenerated compiler. No interpreter is needed
   for self-compilation.
3. Before finishing, run the full regression suite after any regeneration:

   ```sh
   python tools/test_all.py
   ```

   It discovers `tests/test_*.py`, including the independent bootstrap suite.
   Select a toolchain with `--cc gcc` or `--cc clang`, or set `CC`; standalone
   scripts use `CC`. Report failures or checks that could not be run.

## Selecting ownership modes

Use `--ownership default` for a quick run of the normal compiler policy.
Repeat `--ownership` to exercise several policies in the same run. For example,
these commands run one mode, compare two modes across the SoA suites, and
select a mode directly on a standalone script.

```sh
python tools/test_all.py --match test_rewrite_array_layout --ownership default
python tools/test_all.py --match 'test_rewrite_soa_*' --ownership default --ownership reuse-slots
python tests/test_rewrite_loan_mir.py --ownership combined-reuse
```

The choices are `default`, `reuse-slots`, `conservative`, `scope-drops`,
`combined-drops` and `combined-reuse`. See [ownership policies](TOOLING.md#alternate-ownership-modes)
for the compiler options. Repeated names are deduplicated in the order
given. Omitting the flag keeps each suite's usual selection, often all
six. Use the unfiltered command for full regression coverage.

The flag controls loops that repeat the same checks across ownership modes.
Suites print their selected modes. Fixed comparisons, fault injections and
audits can still compile other modes they require. Tests without a selectable
loop run as usual. Use `--match` and `--exclude` to choose scripts independently.
Participating standalone scripts list `--ownership` in their `--help` output.

When adding a suite, call `ownership_policies()` from `test_support` once in
`main()` and iterate over the returned argument lists with `*policy` in the
compiler command. Pass names such as `ownership_policies('default', 'reuse-slots')`
to set a smaller default matrix. Explicit selections replace those defaults.
Keep both sides of any required comparison together.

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

## Additional checks when relevant

- For compiler-process ARC changes, run `python tools/test_all.py
  --audit-compiler` and `python tools/generate_bootstrap.py --audit-compiler
  --check`. This audits the compiler process; fixture-level ARC tests exercise
  generated programs separately. Loan and slot audits are distinct opt-in
  checks; see [tooling](TOOLING.md#mir-driven-borrowed-reference-auditing).
- For a runtime or backend change involving borrowing, reused slots or sparse
  initialization, select the relevant `loan_*`, `slot_occupancy` and
  `sparse_init` suites. `sparse_init` is skipped unless explicitly enabled; a
  successful default run does not provide sparse-initialization coverage. It
  requires Linux x86-64 and Clang with the MemorySanitizer runtime:

  ```sh
  SIRIUS_TEST_MSAN=1 python tests/test_rewrite_sparse_init.py
  ```

  The [tooling reference](TOOLING.md#ordinary-emission-checks) describes
  full-compiler audits, additional MemorySanitizer options and their limitations.
- For an optimization or performance claim, run the relevant correctness
  suites first, then compare the affected workload against a matched baseline
  using the [benchmark protocols](../benchmarks/README.md). Keep machine-specific
  reports under `.build/`; a passing benchmark is not a correctness test.
- For Windows argument handling or native portability, run the affected tests
  on Windows with MinGW GCC as well as other relevant hosts. In particular,
  `io` exercises Unicode paths and argument boundaries; it passed natively on
  Windows with MinGW-w64 GCC 16.2.0, as well as on Linux. Record which hosts
  and toolchains were actually checked for subsequent changes.

See [build, test and audit tooling](TOOLING.md) for compiler overrides, audit
configuration, bootstrap options and benchmark commands. The full suite does
not automatically run every opt-in audit, sanitizer or benchmark.
