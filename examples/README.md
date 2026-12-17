# Sirius examples

These programs originated in the original compiler. The following six were compiled with the current compiler, linked with the C11 runtime using Clang and executed against their existing golden outputs (December 5, 2026). They are not yet part of the automatic regression runner.

| Example | Demonstrates |
| --- | --- |
| [`fibonacci.sirius`](fibonacci.sirius) | Local state, functions and range loops |
| [`fizzbuzz.sirius`](fizzbuzz.sirius) | Integer remainder and conditionals |
| [`bitwise_rgb.sirius`](bitwise_rgb.sirius) | Integer bitwise operations |
| [`insertion_sort.sirius`](insertion_sort.sirius) | Array mutation and loops |
| [`prime_sieve.sirius`](prime_sieve.sirius) | Array-based numerical algorithms |
| [`word_frequencies.sirius`](word_frequencies.sirius) | Dictionaries and string counting |

From the repository root:

```sh
python tools/build_compiler.py
./sirius examples/fibonacci.sirius output.c
cc -std=c11 -ffp-contract=off -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program
./program
```

Expected output is in [`expected_output/`](expected_output/).

## Awaiting porting

The other seven examples are historical reference material and did not compile in the same check. Keep their source and golden outputs as migration targets, not claims of current support.

| Example | First observed obstacle |
| --- | --- |
| [`cow_nested.sirius`](cow_nested.sirius) | Old expression/record syntax |
| [`event_log.sirius`](event_log.sirius) | Standalone function call statement |
| [`filesystem_walk.sirius`](filesystem_walk.sirius) | `list_dir` not exposed by the current compiler |
| [`game_of_life.sirius`](game_of_life.sirius) | Standalone function call statement |
| [`generic_choose.sirius`](generic_choose.sirius) | Structural record literal syntax |
| [`geometry.sirius`](geometry.sirius) | Floating-point expressions |
| [`matrix_multiplication.sirius`](matrix_multiplication.sirius) | Floating-point expressions |

These are initial diagnostic sites, not exhaustive porting requirements. See the [current language subset](../docs/LANGUAGE_SUBSET.md).
