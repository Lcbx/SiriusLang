# Native compiler frames

```sh
python benchmarks/benchmark_frames.py --json .build/frames.json
python tests/test_rewrite_frames.py
```

Supply `--generated PATH` for existing compiler C. By default the runner measures three uninstrumented translations and one instrumented translation, requiring byte-identical fixed points. Use `--repeats`, `--sample-every`, `--optimization` and `--timeout` to adjust the workload.

The profiler checks storage declarations and typed cleanup ranges and counts exact entry and return visits. Entry visits count explicitly initialized owning cells. Borrowed and scalar cells are excluded. Inline aggregate cells count once independently of their bytes or child references. Return visits count the cleanup cells at the executed return.

The default clock sampling uses the first and every 256th call, excluding parameter retains and result transfers. Empty intervals provide a clock-floor reference. Reversed samples are discarded. Profiling overhead, sampling bias and recursive drops make weighted estimates unsuitable as speedup claims. Compare uninstrumented translation timings.

## Slot reuse promotion assessment

```sh
python tools/build_compiler.py --output .build/promotion-compiler
python benchmarks/benchmark_slot_promotion.py --compiler .build/promotion-compiler --cc clang --cc gcc --repeats 3 --json .build/promotion.json
```

The runner compares dense/reused hosts, checks byte-identical output per policy and times serially at `-O0` and `-O2`. Linux x86-64/aarch64 also records stack-write extent and frame reports. Repeat `--stack-limit-kib` for constrained-stack runs. Windows uses the linker reservation without a pthread watermark. Linux measurements favor reuse, while dense remains the default. Keep combined lexical cleanup separate. Frame sizes, stack writes and RSS measure different things.

## Slot analysis cost

```sh
python benchmarks/benchmark_slot_analysis.py --baseline OLD --candidate NEW --source old-src --json .build/slot-analysis.json
```

The runner alternates host/policy order and checks matching output hashes per policy. `--gnu-time /usr/bin/time` adds peak RSS. Full logical compaction remains experimental.

## Native stack writes

```sh
python benchmarks/benchmark_stack.py --compiler .build/sirius --cc gcc --repeats 3 --json .build/stack.json
```

This Linux x86-64/aarch64 runner links [stack_probe.c](stack_probe.c) to measure
stack writes in an uninstrumented native host. Compare matched compiler sources,
runtime and flags; the runner checks output hashes across repetitions and reports
stack-limit outcomes separately. Use the slot-promotion runner above for Windows
linker-reservation checks.
