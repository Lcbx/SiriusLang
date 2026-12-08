# Computed strings

Compare two source graphs using the same emitter, runtime and workload. Obtain the previous source from Git or a previous archive.

```sh
python tools/build_compiler.py --cc clang --output .build/sirius
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source .build/previous/src --cc clang --repeats 5 --json .build/computed-strings.json
python tests/test_rewrite_parser_state.py
python tests/test_rewrite_escape.py
```

The runner emits ordinary and escape-annotated C and verifies that stripping
annotations does not change it. It counts native site executions with the
existing escape instrumentation, groups computed-string sites by native
constructor, and records the function and logical instruction position of each.
Unknown operation shapes fail classification. A separate static-literal host
profile must eliminate exactly the counted literal executions without changing
any non-string runtime counters. Both host revisions translate the same source
and must reproduce identical C, including the timed invocations. Timings use
separate uninstrumented executables, serial alternating order and verification
outside the measured interval; these are descriptive medians, not statistical
confidence intervals. The runner records source and runtime digests.


The integer formatter has a separate `benchmark_rewrite_integer_format.py --baseline-runtime PATH --json .build/format.json` runner. Previous slot-name caching experiments were rejected; do not reintroduce them solely to eliminate string allocations.
