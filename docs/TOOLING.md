# Build, test and audit tooling

Run from the repository root with Python 3.10+ and a C11 toolchain. Examples use a POSIX shell. On Windows, use `.exe` and PowerShell environment syntax. [Native build commands](LANGUAGE_GUIDE.md#run-a-program)

## Build and bootstrap

```sh
python tools/build_compiler.py
python tools/generate_bootstrap.py --check
```

The committed C seed builds the compiler from the graph rooted at `src/main.sirius`. A fixed point reproduces `bootstrap/compiler.c`. Omit `--check` to regenerate after compiler-source changes. The independent clean-tree suite stages the seed, sources, runtime and Python tools and executes a generated CoW snapshot program.

`--cc` overrides `CC`. The default searches GCC, Clang and then `cc`. Give an executable name or path. An invalid override is an error. `--optimize` builds compiler generations and their runtime with `-O2` in a separate cache. It leaves generated test program build flags independent.

For a linked module graph, the experimental split-object builder uses stable module filenames and caches native objects:

```sh
python tools/build_modules.py src main .build/sirius-split --static-literals
python tools/build_modules.py src main .build/sirius-split --static-literals
```

By default the builder checks and emits the whole graph on every build. Whole-graph C reuse requires `--compiler-inputs-complete`: this asserts that the captured inputs completely determine the compiler's output. Use repeated `--compiler-input PATH` options to track compiler dependencies such as wrapper scripts or libraries. Dependencies are not discovered automatically; leave reuse disabled if inputs such as dynamic libraries, external state, time or randomness cannot be accounted for. The cache checks the compiler executable, declared files, invocation paths, working directory, flags, environment, source digests and generated output digests. Missing or unreadable declared files fail the build, and detected changes during emission prevent publication. The builder records digests of the exact source bytes loaded by the compiler and rejects a detected source change before publishing staged outputs. Keep the source tree and compiler inputs stable during a build. `--no-emission-cache` forces emission even when completeness is asserted. Native object reuse remains available without whole-graph C reuse.

Native object reuse can still occur after a source edit. The builder preprocesses each manifest unit, hashes its exact source and opened files along with the preprocessed bytes, toolchain, target, flags and runtime inputs, and compiles those same preprocessed bytes. It checks each cached object's digest under its cache-key lock and rebuilds on a missing or mismatched digest. It publishes `generated.c.objects.json` with versioned unit inputs and object digests, then links the current objects. The command reports whether the whole C set was reused and how many native objects were reused.

`--compiler`, `--cc`, `--work-dir`, `--loan-audit`, `--cflag=FLAG` and `--ldflag=FLAG` select the compiler, work directory and build options. A compiler override must support the current split-build metadata and source recording. The builder locks each work directory through emission and linking. A failed emission or link preserves the previous executable. Direct compiler users must serialize access to a shared output set themselves.

## Test configuration

```sh
python tools/test_all.py --cc gcc
python tools/test_all.py --compiler ./sirius --match '*ownership*'
python tools/test_all.py --audit-compiler
python tools/generate_bootstrap.py --audit-compiler --check
```

The runner requires assertions. `--compiler` or `SIRIUS_COMPILER` selects the executable for normal fixture and driver compilation. `SIRIUS_REWRITE_COMPILER` is a historical fallback. Override drivers are cached per test process. Bootstrap tests always build their own generations.

Shared compiler, runtime and specialized test-driver artifacts are content-addressed, including their toolchain, sources and build flags. Concurrent requests for the same missing artifact coordinate with a per-key operating-system lock; different keys can build independently. A failed or terminated builder releases its lock, and only completed artifacts are published. Lock files remain in the cache so that waiters always lock the same file. Do not clear the cache with `--rebuild` while other test processes are using it. Changes to the shared build helper invalidate cached artifacts once.

Compiler-process ARC auditing builds generations with `SIRIUS_ARC_AUDIT`. To test an existing audited binary, use `--audit-compiler --compiler PATH` or set `SIRIUS_COMPILER` and `SIRIUS_COMPILER_AUDIT=1` for a standalone suite. The harness requires a clean marker even on diagnostic and usage exits. Interpreted runs may return any platform process exit status. [Suite selection](TESTING.md)

For an optimized audited host, build it first and pass it to the runner:

```sh
python tools/build_compiler.py --optimize --audit-compiler --output .build/sirius-o2-audit
python tools/test_all.py --audit-compiler --compiler .build/sirius-o2-audit
python tools/generate_bootstrap.py --optimize --audit-compiler --check
```

### ARC checkpoints

`SIRIUS_ARC_AUDIT_EDGE_INTERVAL` samples incoming heap edges at function boundaries. `SIRIUS_ARC_AUDIT_ROOT_INTERVAL` reconciles exact owned frame roots at those boundaries. `SIRIUS_ARC_AUDIT_MIR_INTERVAL` does the same before labeled instructions and requires no separate root interval. Exact scans need both generated C and runtime built with ARC auditing. Setting an interval to 1 checks every eligible point, and 0 disables it. Enabled sampling must reach at least one checkpoint on normal exit.

```sh
SIRIUS_ARC_AUDIT_ROOT_INTERVAL=100000 python tools/generate_bootstrap.py --audit-compiler --check
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 python tools/generate_bootstrap.py --audit-compiler --check
```

Matching `*_REPORT=1` settings print checkpoint counts for direct runs. Keep them out of suites with exact diagnostic assertions, and avoid globally exported intervals for mixed runtime-only tests. Physical counts are checked against shadow credits. Root scans exclude borrowed cells and enumerate reused cells once. Audit-only zeroing calls for a separate ordinary initialization check.

## Alternate ownership modes

Default emission infers borrowing and elaborates last-use transfers. Single-file alternatives are `--conservative-ownership`, `--scope-drops`, `--reuse-slots`, `--combined-drops` and `--combined-reuse`. Linked compilation uses the corresponding `--compile-modules-*` forms. Combined modes apply lexical cleanup before the default ownership passes. Combined reuse also colors physical slots. [Implementation](LANGUAGE_IMPLEMENTATION.md#default-ownership-optimization)

## MIR-driven borrowed-reference auditing

`--loan-audit` prefixes native emission. Compile the resulting C and runtime with `SIRIUS_ARC_AUDIT` and add `-I tools`. Loan checks run at every instrumented point. ARC sampling is independent.

```sh
python tools/build_compiler.py --output .build/sirius
.build/sirius --loan-audit --compile-modules-combined-reuse src main .build/loan.c
cc -std=c11 -O0 -ffp-contract=off -DSIRIUS_ARC_AUDIT -I runtime -I tools .build/loan.c runtime/sirius_rewrite_runtime.c -lm -o .build/loan
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 SIRIUS_ARC_AUDIT_REPORT=1 .build/loan --compile-modules-combined-reuse src main .build/rebuilt.c
python tests/test_loan_mir.py
```

For both full compiler policies, use `SIRIUS_TEST_LOAN_AUDIT_FULL=1 python tools/test_all.py --match test_loan_mir --timeout 0`. Use `--full-only default`, `combined-reuse` or `all` on the standalone suite to skip its fixtures. `--full-timeout` overrides the per-policy 1200-second limit. The full check requires multiple sampled ARC checkpoints, nonzero union projection coverage and exact ordinary C. Default C must match the seed. [Loan audit contract](../runtime/README.md#experimental-mir-driven-loan-audit)

## Ordinary emission checks

Compare emissions of the same input graph and matching policies.

```sh
.build/sirius --compile-modules-combined-reuse src main .build/ordinary.c
.build/sirius --loan-audit --compile-modules-combined-reuse src main .build/annotated.c
python tools/check_rewrite_loan_operands.py .build/ordinary.c .build/annotated.c

.build/sirius --slot-audit --compile-modules src main .build/dense.c
.build/sirius --compile-modules-reuse-slots src main .build/reused.c
python tools/check_rewrite_slot_occupancy.py .build/dense.c .build/reused.c
```

The loan checker compares recognized C operands, definitions, writes and union tag/field relationships. It is not a general C parser. The slot checker compares dense default with reuse, or combined-drops with combined-reuse. It recovers ordered physical uses from ordinary C and checks occupancy along CFG edges. `SIRIUS_TEST_SLOT_AUDIT_FULL=1` adds both complete graph comparisons to `tests/test_slot_occupancy.py`. [Occupancy checks](LANGUAGE_IMPLEMENTATION.md#independent-physical-occupancy-checking-experimental)

On Linux x86-64, run MemorySanitizer with Clang and ordinary C, which avoids audit-only frame zeroing.

```sh
SIRIUS_TEST_MSAN=1 python tests/test_sparse_init.py
SIRIUS_TEST_MSAN=1 SIRIUS_MSAN_SELF_HOST=1 python tests/test_sparse_init.py
```

The second command adds default and combined-reuse self-hosting. `SIRIUS_MSAN_CC` selects Clang. Fixtures use `-O0` and fixed low executable addresses. Explicitly enabled tests fail if MSan cannot build or run. MSan checks initialization. The occupancy checker can also detect the wrong value in an initialized cell.

### Emission experiments

`--escape-report` emits heap allocation site annotations. `--static-literals` selects the static string pool and requires `-DSIRIUS_STATIC_STRINGS` in both translation units. Put the static flag before an optional loan or slot audit. Escape, loan and slot are separate reporting modes, and escape reporting cannot be combined with static literals. [Escape protocol](../benchmarks/escape/README.md) · [Static literal protocol](../benchmarks/static_literals/README.md)

## Benchmarks

Benchmark and profiling entry points live in `benchmarks/`, named `benchmark_<topic>.py` and `profile_<topic>.py`. `tools/` contains build, test and audit infrastructure. Follow the [repository placement policy](../benchmarks/README.md#repository-placement) for new scripts and temporary experiments.

Use the [benchmark index](../benchmarks/README.md) for reproduction. Compare matched source, C flags, runtime and policies. For code-generation changes, use old and new emitters to build two hosts from the same compiler source, then time those hosts on identical workload C. Compare emitter costs separately. Keep machine-specific reports in `.build/` and timed runs free of instrumentation.

## Array fusion and reuse

`SIRIUS_ARRAY_UNFUSED_REFERENCE` selects the labeled unfused branch. ARC exercises the fused branch by default. Independent loan and slot checks cover the labeled reference and report `excluded_fused_kernels`. Escape reports also use the reference branch, keeping allocation sites aligned with execution. For fusion and SoA comparisons see the [numerical protocols](../benchmarks/numerics/README.md).
