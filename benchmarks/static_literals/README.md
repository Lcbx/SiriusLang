# Static immutable string literals (experimental)

An escape-site profile identified fixed string literals as the dominant allocation candidates. Compare the opt-in pool and descriptor ABI independently of ownership policy. [Runtime ABI](../../runtime/README.md#experimental-static-string-abi)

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


Compare the flexible heap ABI, the pointer descriptor with heap literals, and that same descriptor with pooled literals. The heap-only control isolates the extra header word and sentinel checks. The runner counts temporary instrumented literal constructor calls and requires the same reduction in `string_new`, `string_free` and `alloc_calls`. Non-string counters must match.

Run serial rotating timings on uninstrumented hosts with byte-identical ordinary and pooled output per request. Samples include process startup and writing, excluding verification. RSS is measured separately with GNU time on Linux or peak working set on Windows.

## Assessment

Matched Linux and Windows profiles showed fewer allocations and lower compiler translation times with pooling, with little measured peak process memory change. Keep the experiment opt-in. The measured workload is self-translation, and heap strings still pay for the extra descriptor word.
