# Static immutable string literals (experimental)

The preceding [escape benchmark protocol](../escape/README.md) found that string constants
accounted for nearly all fixed, noncyclic, caller-independent shortlisted
allocation sites. Unlike a frame region, immutable literal storage can safely
outlive a frame and can eliminate allocations even for escaping values.

This experiment adds a deterministic, deduplicated pool to native emission
(`--static-literals`), and a separate C11 descriptor ABI
(`SIRIUS_STATIC_STRINGS`). Both flags are opt-in. The normal flexible-array
string representation and all ownership-policy defaults are unchanged.
See [runtime contracts](../../runtime/README.md#experimental-static-string-abi)
and [language implementation](../../docs/LANGUAGE_IMPLEMENTATION.md#static-string-literal-pool-experimental).

## Reproduction

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_static_literals.py --compiler .build/sirius --cc clang --repeats 5 --rss --json .build/static-literals-clang.json
python tools/benchmark_rewrite_static_literals.py --compiler .build/sirius --cc gcc --repeats 5 --cases compiler --rss --json .build/static-literals-gcc.json
python tests/test_rewrite_static_literals.py
```

On Windows with MinGW GCC in `PATH`:

```powershell
python tools/benchmark_rewrite_static_literals.py --cc gcc --repeats 7 --rss --json .build/static-literals-windows-gcc.json
python tools/test_all.py --match test_rewrite_static_literals
```

The three matched builds are the original flexible-array heap ABI, the
experimental pointer descriptor with **all** literals still allocated on the
heap, and the same descriptor with pooled static literals. Heap strings
continue to use a single allocation; the experimental descriptor costs one
additional machine word. The heap-only descriptor control isolates the cost
of the extra pointer and sentinel checks from allocation elimination.

The runner counts heap literal constructor calls in a temporary instrumented
copy of ordinary emitted C, with the same optimizations as pooled emission.
Each executed call must account for one fewer `string_new`, `string_free`,
and `alloc_calls` in the pooled profile. Non-string counters, including
reallocation and CoW, must match. Static retain and release require no heap
transitions. Peak live buffers count heap objects. Use the separate
[escape benchmark](../escape/README.md) for site attribution by allocation
kind and lifetime.

Timings use separate ordinary uninstrumented executables on a matched source
module graph, rotating run order serially. Time includes process launch and
native output writing but excludes output file verification. Each compiler
build must reproduce both the ordinary and pooled reference C byte for byte.
Peak process memory is measured separately for the ordinary output request
using GNU time on Linux and peak working set on Windows. The JSON reports
include raw timing samples, binary sizes, literal site counts and counter
totals. The default build uses `-O2` and default ownership.
[Windows counter definition](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters)

## Assessment

On Windows x86-64 with MinGW GCC, the descriptor increased the string header
from 16 to 24 bytes. The heap-only descriptor control kept the same allocation
counts and had overlapping translation times with the flexible heap build.
Pooling removed roughly three fifths of allocation calls and cut the median
compiler translation time by about a quarter over seven runs. The single peak
working-set measurement per variant put all three within half a MiB. The
earlier Linux GCC and Clang results in Git history also showed allocation and
translation savings with little change in peak RSS.

The Windows static-literal suite passed byte-exact output, exact MIR ARC and
emitted loan checks across all six ownership modes. The independent slot
occupancy comparisons and the mismatched-runtime link test also passed. Each
benchmark compiler variant reproduced both C outputs byte for byte. Keep
pooling opt-in. The measured timing benefit covers compiler self-translation,
and heap strings carry the extra descriptor word whenever the experimental
ABI is enabled.
