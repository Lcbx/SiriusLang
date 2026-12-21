# Sirius examples

These examples compiled with the current compiler and matched their [golden outputs](expected_output/) on Windows with MinGW GCC. Use the [language guide](../docs/LANGUAGE_GUIDE.md#run-a-program) to compile and run them.

| Example | Demonstrates |
| --- | --- |
| [Fibonacci](fibonacci.sirius) | Functions, local state and ranges |
| [FizzBuzz](fizzbuzz.sirius) | Remainder and conditionals |
| [Bitwise RGB](bitwise_rgb.sirius) | Bitwise operations |
| [Insertion sort](insertion_sort.sirius) | Indexed array updates |
| [Prime sieve](prime_sieve.sirius) | Array-based numerical algorithms |
| [Word frequencies](word_frequencies.sirius) | Dictionaries and string counting |

[Generic choose](generic_choose.sirius) also matched its golden output. Compile it with `./sirius --compile-modules examples generic_choose choose.c` to specialize the function for integers, strings and structural records.

## Awaiting porting

| Example | First issue in single-file compilation |
| --- | --- |
| [Nested CoW](cow_nested.sirius) | Binding syntax |
| [Event log](event_log.sirius), [Game of Life](game_of_life.sirius), [Matrix multiplication](matrix_multiplication.sirius) | Standalone call statements |
| [Filesystem walk](filesystem_walk.sirius) | Unavailable `list_dir` |
| [Geometry](geometry.sirius) | Undeclared `sqrt` |

These programs and their golden outputs are porting references.
