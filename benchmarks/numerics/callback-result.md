# Callback result type construction

Historical benchmark: this initial `Fn.result_type(binding)` query was compile-time only and has since been removed in favor of named generics. In a local
ordinary-array constructor it projects the result type of a concrete `Fn`
signature. No callback invocation or sample input is needed. The generic
return-rule mechanism now constructs an interned array descriptor from the
projected type, including through forwarded parameter-dependent rules.

`Std.FunctionalCore.map(values, callback)` uses normal generic function
resolution, ordinary capacity construction, indexed access and append. The
old named broadcasting intrinsic is retained as `map_intrinsic`; `map` is
no longer reserved. The unary library function does not implement N-ary
broadcasting or fusion. Managed callback signatures, generic function
references and broader type queries are separate work.

Focused tests: `python tests/test_rewrite_callback_result.py` checks mixed
result types, imported C callbacks, runtime-selected functions, generic
forwarding and projections, empty results without evaluating a trapping
callback, invalid inputs, all six ownership policies, exact ARC checks,
slot/loan audits and absence of the intrinsic helper in emitted C.

## Matched map comparison

```sh
python tools/benchmark_array_capacity.py --compiler /path/to/current/compiler \
  --repeats 11 --json benchmarks/numerics/callback-result-clang17-native.json
```

Clang 17 `-O2 -march=native -ffp-contract=off`, 262,147 integers mapped to
`f64` over 32 invocations, 11 alternating runs. All result and input cells
are checked, and times include startup, construction, checks and teardown.
An initial sample was noisy while four regression groups were running;
these are the repeated measurements with substantially less contention.

| Workload | Median ms | Generic array grows | Peak requested bytes |
| --- | ---: | ---: | ---: |
| Ordinary append | 145.693 | 576 | 8,388,688 |
| Explicitly reserved | 149.915 | 0 | 6,291,560 |
| Library map | 147.913 | 0 | 6,291,560 |
| Intrinsic reference | 147.226 | 0 | 6,291,560 |

All variants allocate 32 generic result arrays with no CoW clones. The new
library and explicitly reserved variants have identical full memory and
ownership ledgers and peak live-buffer counts. No meaningful timing difference
is established between the library and intrinsic paths in this workload.
The change is an ergonomics/type-inference improvement, not a new loop
optimization, and this result does not establish N-ary broadcasting or fusion
parity.

## Compiler-source comparison

```sh
python tools/benchmark_array_cells.py --baseline-compiler /path/to/preceding/compiler \
  --compiler /path/to/current/compiler --cases i64-loop --size 17 --passes 1 \
  --repeats 1 --compiler-graph /path/to/preceding/src --compiler-repeats 5 \
  --json benchmarks/numerics/callback-result-compiler.json
```

Five measured alternating compilations of the exact preceding source graph
with the standard compiler builds: median 3.345 s before and 3.179 s after;
median peak RSS 36,328 and 36,480 KiB, respectively. Generated C was byte
identical. This small sample does not establish a general compiler speedup.

## Validation and boundaries

Generation-2 fixed point and independent bootstrap test; 102/102 scripts
passed, including full compiler ARC auditing and both original allocation
budgets. The expanded callback result test passed under Clang and GCC with
ASan/UBSan, and independent slot/loan auditing. The reference intrinsic tests
also passed. Windows, interpreter execution and MemorySanitizer were not tested.

A wrapper such as `def wrapper(values)` returning `F.map(values, named_fn)`
may still require an explicit return annotation: named function references
are not generally inferred during body-derived return-rule discovery. Passing
and forwarding the callback as a parameter does work. No general dependent
annotation facility is introduced by this change.
