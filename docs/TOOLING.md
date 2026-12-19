# Build, test and audit tooling

Run these commands from the repository root. Python 3.10+ and a C11 toolchain (Clang or GCC) are required; Python is orchestration only. The CLI examples use a POSIX shell; Windows uses `.exe` binaries and its own environment-variable syntax.

## MIR interpreter (experimental)

```sh
python tools/build_compiler.py
./sirius --interpret examples/fibonacci.sirius
./sirius --interpret-modules source-root Entry
./sirius --interpret program.sirius -- argument1 argument2
python tests/test_rewrite_mir_interpreter.py
```

These modes prepare and interpret single-file or linked source programs' typed
MIR through the default native compiler pipeline without generating C. They support
scalars, strings, named function values and a subset of recursively nested
aggregates and collections. Programs containing an `inline C` block or an
`extern C def` declaration are rejected, as are unsupported MIR instructions
and types. Use `--` to separate program arguments from compiler options.
The interpreter's call/step limits are safety guards, not language limits.
See [the supported subset](LANGUAGE_SUBSET.md#reference-mir-interpretation)
for operations and restrictions.

## Test configuration

For suite selection by affected functionality and required final checks, see
the [testing guide](TESTING.md).

The regression runner and individual suites require Python assertions (`-O` and
`PYTHONOPTIMIZE` are rejected). The ordinary Python build and test tools select GCC by default,
falling back to Clang and then `cc` if GCC is unavailable. Select an executable
with `--cc` or `CC` (`--cc` takes precedence); use a name on PATH or an explicit
path, not a command with flags. An invalid explicit selection does not fall back.
For example:

```sh
python tools/test_all.py --cc gcc
python tools/test_all.py --compiler ./sirius --match '*ownership*'
python tools/build_compiler.py --cc clang
```

`--compiler` (or `SIRIUS_COMPILER` for standalone tests) selects the compiler
used for both source fixtures and internal Sirius drivers. The historical
`SIRIUS_REWRITE_COMPILER` environment variable remains a fallback. Override
built drivers are isolated to the test process rather than reused from the
persistent cache. The clean-tree bootstrap test intentionally ignores the
Sirius override so it still verifies the committed seed independently.
The build and seed-regeneration commands always use the committed seed.

For an opt-in optimized native compiler, use `python tools/build_compiler.py --optimize`.
The seed, current compiler and their runtime use `-O2`; ordinary test drivers
and generated test programs retain their diagnostic defaults. The build cache
separates these variants. Use `python tools/generate_bootstrap.py --optimize --check`
to verify optimized generations, or combine either command with `--audit-compiler`.

To check the optimized compiler with ARC instrumentation, rather than only
building it, run the following opt-in sequence on a host that can complete
the full-compiler checkpoints:

```sh
python tools/generate_bootstrap.py --optimize --audit-compiler --check
python tools/build_compiler.py --optimize --audit-compiler --output .build/sirius-o2-audit
SIRIUS_COMPILER=.build/sirius-o2-audit SIRIUS_COMPILER_AUDIT=1 python tests/test_rewrite_compiler_audit.py
SIRIUS_COMPILER=.build/sirius-o2-audit SIRIUS_COMPILER_AUDIT=1 python tests/test_rewrite_arc_mir.py
SIRIUS_COMPILER=.build/sirius-o2-audit SIRIUS_COMPILER_AUDIT=1 python tests/test_rewrite_loan_mir.py
```

The compiler-process test honors explicitly audited overrides, verifies
full-source C equality and sampled exact ARC checkpoints, and rejects
missing clean-exit markers. The fixture tests retain exhaustive native
checks; their generated program builds still use their own diagnostic C
flags, independently of the compiler executable's optimization level.
This validates correctness, not a speed advantage over `-O1`; `-O2`
remains opt-in because it also increases native compiler build cost.

For **compiler-process ARC auditing** (as distinct from auditing generated
programs), use:

```sh
python tools/test_all.py --audit-compiler
python tools/generate_bootstrap.py --audit-compiler --check
python tools/build_compiler.py --audit-compiler --output sirius-audit
python tools/test_all.py --audit-compiler --compiler ./sirius-audit
```

The audited build links both the seed/current compiler and every bootstrap
generation with `SIRIUS_ARC_AUDIT`. The runner selects the audited compiler
through the same override mechanism for source fixtures and internal driver
compilation; the clean-tree bootstrap remains independent but uses audited
generations in this mode. A standalone suite can select an already audited
binary using `SIRIUS_COMPILER` and `SIRIUS_COMPILER_AUDIT=1`. The harness
requires a clean audit completion marker on every registered compiler command,
including expected compile errors (exit 1) and usage/I/O errors (exit 2).
For `--interpret` and `--interpret-modules`, the interpreted program's exit status may be any process
status in the range 0–255; the harness still requires a clean ARC marker and
keeps the existing 0/1/2 status constraint for compilation commands.
Missing markers, credit errors, leaks, crashes and panics fail the suite rather
than masquerading as expected diagnostics. Ordinary compiler builds and
fixture runtime choices are unchanged. Override binaries must support the
current audit completion protocol; older binaries must be rebuilt.

This mode checks tracked heap credit transitions and zero live ARC objects at
normal process exit. It also supports independent heap-edge scans at generated
function boundaries. Enable a scan at the first entry and then every N entries
or returns by setting `SIRIUS_ARC_AUDIT_EDGE_INTERVAL=N` (unset or 0 disables
scans; 1 checks every boundary). For example, on a POSIX shell:

```sh
SIRIUS_ARC_AUDIT_EDGE_INTERVAL=100000 python tools/generate_bootstrap.py --audit-compiler --check
SIRIUS_ARC_AUDIT_EDGE_INTERVAL=100000 SIRIUS_ARC_AUDIT_EDGE_REPORT=1 ./sirius-audit --compile-modules src main output.c
```

The optional edge report writes the checkpoint count to stderr on clean exit;
use it for direct invocations, not suites with exact diagnostic assertions.
All enabled intervals must execute at least one checkpoint on normal exit;
do not export them globally for mixed runtime-only regression probes.
Scanners count actual buffer references in arrays and dictionaries, recursively
through records, present optionals and active union alternatives. They check
that every child is tracked and has at least as many credits as incoming heap
edges. All heap, root and MIR scans independently re-read each live buffer's
physical reference count and require equality with shadow credits; changes
that bypass retain/release hooks can therefore be caught at checkpoints.
To check exact equality including physical frame roots, use the
separate root interval (same sampling convention):

```sh
SIRIUS_ARC_AUDIT_ROOT_INTERVAL=100000 python tools/generate_bootstrap.py --audit-compiler --check
SIRIUS_ARC_AUDIT_ROOT_INTERVAL=100000 SIRIUS_ARC_AUDIT_ROOT_REPORT=1 ./sirius-audit --compile-modules src main output.c
python tests/test_rewrite_arc_roots.py
```

The root interval requires generated C and runtime compiled with
`SIRIUS_ARC_AUDIT`; do not set it globally for mixed runtime-only regression
probes. Exact scans exclude borrowed cells and enumerate reused cells once.
Audit-only initialization of otherwise unwritten sparse managed cells avoids
invalid reads, but is not a test of ordinary sparse initialization. The mode
is not a general memory-safety sanitizer or a proof between checkpoints.
For more granular exact checks, use the independent MIR interval. It checks
before prepared MIR instructions (including edge-split cleanup blocks) and
reports the generated function and label on failure. It enables frame-root
registration without requiring the function-boundary root interval:

```sh
python tests/test_rewrite_arc_mir.py
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 python tools/generate_bootstrap.py --audit-compiler --check
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 SIRIUS_ARC_AUDIT_MIR_REPORT=1 ./sirius-audit --compile-modules src main output.c
```

As for the function-root interval, do not export the MIR interval globally
for suites with runtime-only probes. The MIR checker counts owning roots;
borrowed-pointer validity remains a separate property. Frequent whole-heap
scans are costly, so use interval 1 for small tests and sample compiler-sized
workloads. All instruction checkpoints compile out of ordinary binaries,
but their macros increase generated C size. The emitter combines each label
and checkpoint as `S_MIR_LABEL(n)` with one `S_MIR_FUNCTION(id)` per function.

`tools/test_support.py` provides shared subprocess and runtime-build helpers;
`tools/build_support.py` checks that successful compiler invocations produce
fresh, nonempty C. Native runtime objects are cached by toolchain, build recipe,
source, headers and flags (plain, ARC-audited and profiled variants remain
separate). Test-specific outputs, diagnostics and ownership counters remain
in the individual suites.

## Alternate ownership modes

The default compiler enables inferred borrowing and last-use transfers. For differential checks use `--conservative-ownership`, `--scope-drops`, `--reuse-slots`, `--combined-drops` or `--combined-reuse` before the single-file input and output arguments, or their `--compile-modules-*` counterparts for linked modules. `--early-drops` is an alias for the default. The two combined modes run lexical cleanup before the default ownership passes, then remove verified-empty clears before final layout; the latter also enables physical slot reuse. They remain experimental. See [language implementation](LANGUAGE_IMPLEMENTATION.md) for the exact pass selection and constraints.

## MIR-driven borrowed-reference auditing

Prefix any emission command with `--loan-audit` to generate additional
logical loan, lexical edge, physical generation and caller-token checks.
The generated audit C must be compiled with `SIRIUS_ARC_AUDIT` and the tools
include directory. The regular `--audit-compiler` build option alone enables
only ARC auditing, not these loan checks. For an audited compiler using the
experimental combined reuse policy:

```sh
python tools/build_compiler.py --output .build/sirius
.build/sirius --loan-audit --compile-modules-combined-reuse src main .build/loan-compiler.c
clang -std=c11 -O0 -DSIRIUS_ARC_AUDIT -I runtime -I tools .build/loan-compiler.c runtime/sirius_rewrite_runtime.c -lm -o .build/loan-compiler
SIRIUS_ARC_AUDIT_MIR_INTERVAL=2000000 SIRIUS_ARC_AUDIT_REPORT=1 .build/loan-compiler --compile-modules-combined-reuse src main .build/rebuilt.c
.build/sirius --compile-modules-combined-reuse src main .build/expected.c
cmp .build/expected.c .build/rebuilt.c
python tests/test_rewrite_loan_mir.py
```

For repeatable full-compiler validation of both default and combined-reuse
policies, including the independent ordinary-C operand comparison, use:

```sh
SIRIUS_TEST_LOAN_AUDIT_FULL=1 python tools/test_all.py --match test_rewrite_loan_mir --timeout 0
```

This opt-in suite requires a clean ARC/loan exit, multiple sampled ARC edge
and MIR-root checkpoints, nonzero single-tag and multi-tag union projection
coverage, and byte-identical ordinary C after self-compilation for each policy.
Default emission must also match the committed bootstrap.
The ordinary fixture suite does not incur this full-compiler cost. To repeat
just one compiler policy without rerunning the fixtures, use:

```sh
python tests/test_rewrite_loan_mir.py --full-only default
python tests/test_rewrite_loan_mir.py --full-only combined-reuse
```

`--full-only all` runs both. These invocations use the same assertions and
sampling intervals as the opt-in suite; the separate function-boundary root
sampling interval is disabled explicitly, so an inherited setting cannot
change the full-compiler audit workload. Native self-compilation has a
1200-second limit per policy; on slower hosts, set `--full-timeout SECONDS`
with `--full-only` to allow a longer run without changing checkpoint sampling.

Use interval 1 for small audited programs; loan checks themselves are not
sampled. Do not use instrumented binaries for stack or performance benchmarks.
The external C-derived observer remains separately available. See the
[runtime loan audit contracts](../runtime/README.md#experimental-mir-driven-loan-audit)
for coverage and limitations.

## Ordinary emission checks

Use the same compiler, input graph and ownership mode for both emissions.
The static checker consumes the ordinary C and MIR-derived annotations from
separate emissions; it never runs the annotated executable:

```sh
.build/sirius --compile-modules-combined-reuse src main .build/ordinary.c
.build/sirius --loan-audit --compile-modules-combined-reuse src main .build/annotated.c
python tools/check_rewrite_loan_operands.py .build/ordinary.c .build/annotated.c
python tests/test_rewrite_loan_operands.py
```

This checks borrowed operand sets, definitions, parameters and recognized
owner writes at instruction labels. For borrowed union payloads, the MIR
capture addresses also determine the required single-tag guard or grouped
switch selector, exact tag-to-field assignments and mismatch trap. This is
not a general C parser or a proof of operand order or arbitrary side effects.

For physical slot reuse, compare a separately annotated **dense** reference
with ordinary reused C of the same prepared logical graph. The reference
option only adds comments; do not combine it with `--loan-audit` or a reuse,
scope-only or conservative policy. Pair the policies as follows:

```sh
.build/sirius --slot-audit --compile-modules src main .build/slot-reference.c
.build/sirius --compile-modules-reuse-slots src main .build/slot-reuse.c
python tools/check_rewrite_slot_occupancy.py .build/slot-reference.c .build/slot-reuse.c
.build/sirius --slot-audit --compile-modules-combined-drops src main .build/slot-reference.c
.build/sirius --compile-modules-combined-reuse src main .build/slot-reuse.c
python tools/check_rewrite_slot_occupancy.py .build/slot-reference.c .build/slot-reuse.c
python tests/test_rewrite_slot_occupancy.py
SIRIUS_TEST_SLOT_AUDIT_FULL=1 python tests/test_rewrite_slot_occupancy.py
```

The last command additionally checks both complete compiler graphs. The
checker recovers the actual physical mapping from ordered operand occurrences
and propagates possible logical occupants over all prepared CFG edges. It
checks scalar, borrowed and owning cells, actual ordinary zero initialization,
owner overwrite, consumes and cleanup, including loops and joins. It is
independent of the reused interval/mapping calculation but trusts the dense
reference, decoded MIR effects and helper contracts. See
[implementation notes](LANGUAGE_IMPLEMENTATION.md#independent-physical-occupancy-checking-experimental).

For backing allocation investigation, generate ordinary C with an opt-in
escape report (comments only). It can precede any ownership policy, but is a
separate diagnostic mode from the loan and slot audits:

```sh
.build/sirius --escape-report input.sirius .build/escape.c
.build/sirius --escape-report --compile-modules src main .build/escape-compiler.c
python tools/benchmark_rewrite_escape.py --compiler .build/sirius --size 1024 --json .build/escape.json
python tests/test_rewrite_escape.py
```

The benchmark checks annotation-stripped C against ordinary output, counts
actual site executions in temporary instrumented C, checks two deterministic
runs against runtime ARC/CoW counters and the expected native output, and
records per-site flags and peak live buffer count. It measures neither heap
bytes nor region savings. See [escape benchmark protocol](../benchmarks/escape/README.md)
and [analysis contract](LANGUAGE_IMPLEMENTATION.md#backing-allocation-report-experimental).

To try static immutable string literals (independent of ownership policy), put
`--static-literals` first, before an optional loan or slot audit prefix:

```sh
.build/sirius --static-literals --combined-reuse input.sirius .build/static.c
cc -std=c11 -DSIRIUS_STATIC_STRINGS -I runtime .build/static.c runtime/sirius_rewrite_runtime.c -lm -o .build/static
.build/sirius --static-literals --loan-audit --combined-reuse input.sirius .build/static-audit.c
cc -std=c11 -DSIRIUS_STATIC_STRINGS -DSIRIUS_ARC_AUDIT -I runtime -I tools .build/static-audit.c runtime/sirius_rewrite_runtime.c -lm -o .build/static-audit
SIRIUS_ARC_AUDIT_MIR_INTERVAL=1 .build/static-audit
python tests/test_rewrite_static_literals.py
python tools/benchmark_rewrite_static_literals.py --compiler .build/sirius --cc clang --rss --repeats 5 --json .build/static-literals.json
```

The macro must match for both C translation units. It is also possible to compile
ordinary non-pooled C with the descriptor ABI to measure its cost alone. Do not
combine `--escape-report` and `--static-literals`: the former describes heap
allocation sites. The benchmark independently checks the actual eliminated
literal allocations and residual counters, using ordinary uninstrumented
binaries for timed translations. See [static literals benchmark protocol](../benchmarks/static_literals/README.md).

For computed-string optimization measurements, compare two Sirius compiler
source graphs while translating one unchanged input graph:

```sh
python tools/benchmark_rewrite_computed_strings.py --compiler .build/sirius --baseline-source path/to/previous/src --cc clang --repeats 5 --json .build/computed-strings.json
```

The runner classifies counted heap allocation sites by emitted string operation,
checks the same workload output and reconciles literal elimination with an
actual pooled runtime profile. It times separate uninstrumented heap and pooled
hosts. It does not measure string payload bytes or promise region lifetime
properties. See [computed strings benchmark protocol](../benchmarks/computed_strings/README.md).

For initialization validation without ARC audit's managed-frame zeroing, use
Clang with MemorySanitizer on Linux x86-64. The test compiles both ordinary C
and the runtime at `-O0` with MSan and without `SIRIUS_ARC_AUDIT`. The opt-in
fixture test uses a fixed low executable address (`-fno-pie -no-pie`) to
avoid incompatible randomized PIE mappings in this environment. Failure to
build or run MSan is a failure when explicitly enabled, not a silent skip.
The ordinary regression runner skips this optional test unless requested.

```sh
SIRIUS_TEST_MSAN=1 python tests/test_rewrite_sparse_init.py
SIRIUS_TEST_MSAN=1 SIRIUS_MSAN_SELF_HOST=1 python tests/test_rewrite_sparse_init.py
```

`SIRIUS_MSAN_CC` selects the Clang executable (default `clang`). The second
command adds default and combined-reuse native self-compilation fixed points;
it is slower than the fixture-only test. MSan does not establish that an
already initialized cell contains the correct logical occupant; a deliberately
aliased scalar passes MSan with incorrect output and fails the occupancy
checker. Do not use
these instrumented executables for stack or performance measurements.

## Native runtime boundary

The compiler seed, compiler and IR drivers use the same runtime. The rewrite C emitter includes `sirius_rewrite_runtime.h` and calls `s_rewrite_init`
in native `main`; link generated C with `runtime/sirius_rewrite_runtime.c`
relative to the repository root. See
[runtime/README.md](../runtime/README.md).

## Bootstrap and compiler I/O

The committed `bootstrap/compiler.c` builds independently of the removed compiler. The seed-built compiler compiles the complete module graph rooted at `src/main.sirius`, and subsequent generations reproduce the committed C. The clean-tree test copies only the seed, sources, runtime and Python orchestration into an empty directory, verifies the fixed point and executes a generated CoW snapshot program.

```sh
python tools/build_compiler.py
python tools/generate_bootstrap.py --check
python tests/test_rewrite_bootstrap.py
```

Regenerate the seed (omit `--check`) after compiler source changes. The compiler and its generated programs use `arguments()`, `read_text(string)` and `write_text(string, string)` for command-line arguments and text I/O. See [runtime contracts](../runtime/README.md) for ownership and byte-oriented behavior.

The fixed point has been verified on Linux with Clang and GCC and on Windows with MinGW GCC. The prior compiler-process credit-audit regression run passed all 61 then-existing scripts on Linux/Clang. The subsequent recursive heap-edge scanner was verified with focused ownership tests and a sampled audited Clang fixed point. Exact physical-root reconciliation has since passed focused four-mode tests and a sampled audited Clang self-hosting fixed point. Broader Windows and exact-audit coverage remain open. Do not treat historical test counts as a fresh full-suite result.

## Benchmarks

Run from the root (use `--help` for configuration):

```sh
python tools/benchmark_rewrite_lexer.py
python tools/benchmark_rewrite_compiler.py
python tools/benchmark_rewrite_ownership.py
python tools/benchmark_rewrite_memory.py --json .build/memory.json
python tools/benchmark_rewrite_frames.py
# Compare dense and reused compiler hosts on the same output policies:
python tools/build_compiler.py --output .build/promotion-compiler
python tools/benchmark_rewrite_slot_promotion.py --compiler .build/promotion-compiler --cc clang --cc gcc --repeats 3 --json .build/promotion.json
```

The memory runner records requested live backing bytes, cumulative fresh and
reallocation requests, category composition at the global peak and logical
capacity. It checks outputs, compares two independent process runs and
reconciles allocation events with the ownership profile. It does not time the
instrumented code or measure RSS; see [memory benchmark protocol](../benchmarks/memory/README.md).

The promotion runner builds each host at `-O0` and `-O2` (select with
`--optimization`), checks both requested output layouts byte for byte, and
runs serial timings after parallel builds. On Linux x86-64/aarch64 it also
records stack-write extent and compiler frame reports; repeat
`--stack-limit-kib` to request constrained main-thread runs (e.g. 512, 1024,
4096). For Windows use a native compiler executable and the available C
compiler(s), without Linux stack-limit flags; the runner uses the project
linker stack reservation and omits the pthread watermark. Windows execution
has not yet been validated. See the [promotion gate](../TODO.md#correctness-and-promotion-gates).

To compare analysis changes rather than host layouts, build old and new
compilers with matching native flags and run
`python tools/benchmark_rewrite_slot_analysis.py --baseline old-compiler --candidate new-compiler --source old-src --json result.json`.
Both must accept the same source graph; every policy's output hash must agree.
The runner alternates host/policy order, supports selecting modes/repetitions,
and optionally records process peak RSS with `--gnu-time /usr/bin/time`.
See [slot analysis cost](../benchmarks/frames/README.md#slot-analysis-cost).

For optimizations affecting generated host code (such as borrowed union
projections), distinguish emitter cost from the performance of the resulting
compiler. Use two emitters differing only in the optimization, generate the
same unchanged compiler source with each, and build the two generated hosts
with the same runtime and native flags. Run the above matched-graph benchmark
with `--mode default` on those hosts after warm-up; require identical workload
C and keep instrumented ownership counters separate from timing. An emitter
with an optimization disabled may intentionally generate different C, so
comparing those emitters directly is not the same experiment.

The lexer and small compiler workload are not full self-compilation benchmarks. Ownership and frame measurement protocols are maintained in [ownership](../benchmarks/ownership/README.md) and [frames](../benchmarks/frames/README.md). Measure like-for-like workloads before attributing changes to an optimization.

## Array fusion and reuse

```sh
python tests/test_rewrite_array_fusion.py
python tools/benchmark_array_fusion.py --cc clang --json .build/array-fusion.json
# Same source and C, optional host-specific ISA:
python tools/benchmark_array_fusion.py --cc clang --native --json .build/array-fusion-native.json
python tools/benchmark_array_fusion.py --cc clang --cell f64 --fma --native --compare-reuse --json .build/fma.json
```

The runner compares unfused auto-vectorized, fused scalar and fused
auto-vectorized builds of identical generated C. Define
`SIRIUS_ARRAY_UNFUSED_REFERENCE` to select the unfused branch. ARC audits
execute the fused branch by default, with exact root checks. Independent loan
and physical-slot tools validate the retained labeled reference and report
`excluded_fused_kernels`; `--escape-report` also emits the unfused reference
so its allocation sites correspond to executed operations.

## SoA benchmarks

Explicit `SoA[T]` uses the ordinary runtime and compiler options. To compare
row-oriented arrays with explicit column storage, run:

```sh
python tools/benchmark_explicit_soa.py --cc clang --include-optional --json .build/explicit-soa.json
python tools/benchmark_soa_column_writes.py --cc clang --include-scatter --json .build/soa-writes.json
python tools/benchmark_soa_kernels.py --cc clang --json .build/soa-kernels.json
# Optional host-specific ISA comparison (not portable output):
python tools/benchmark_soa_kernels.py --cc clang --native --json .build/soa-kernels-native.json
```

The isolated C kernel benchmark uses ordinary typed column arrays and excludes
setup and allocation. `--escape-report` also supports explicit SoA: column
allocations are ordinary array sites, with the same conservative aggregate
provenance analysis as records. See the [runtime contract](../runtime/README.md#explicit-soa).
