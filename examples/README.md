# Historical Sirius examples

These programs and golden outputs predate the current compiler. They are retained as source material for future feature and example ports; they are not part of the current regression suite and not all compile today. See [the supported subset](../README.md) and [TODO](../TODO.md).

Build the current compiler with `python tools/build_compiler.py`. For a supported single-file example, run `./sirius examples/fibonacci.sirius output.c`, then `cc -std=c11 -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program`.
