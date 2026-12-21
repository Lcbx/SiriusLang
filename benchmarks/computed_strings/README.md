# Computed strings

Compare matched compiler source graphs with the same emitter, runtime and workload.

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/previous/src --cc clang --repeats 5 --json .build/computed-strings.json
```

The runner checks that stripped site annotations reproduce ordinary C, classifies constructor executions and rejects unknown operation shapes. A separate pooled profile must eliminate exactly the counted literal allocations with equal non-string counters. Both hosts must emit identical C. Alternating serial timing runs use uninstrumented executables and verify outputs outside the measured interval. Reports include source and runtime digests.

Use `benchmark_rewrite_integer_format.py --baseline-runtime PATH --json .build/format.json` for formatter comparisons. Slot-name caching was rejected on matched evidence.
