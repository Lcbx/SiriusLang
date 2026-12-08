# Numerical SoA experiments: contiguous column spans

For the current ordinary array numerical operations and measured automatic
vectorization, see [rank-one integer arithmetic](array-arithmetic.md) and
[expression-DAG fusion](array-fusion.md). For binary64 see
[floating array arithmetic](f64-array.md), [strict floating fusion](f64-fusion.md)
[ownership-aware floating reuse](f64-reuse.md), [explicit FMA](fma.md),
[named scalar map validation](map.md), [ordinary checked-cell access](array-cells.md),
[typed result preallocation](array-capacity.md), [inline trivial append](array-append.md),
and [callback-derived result construction](callback-result.md).

For the current explicit `SoA[T]` collection and measured row/column tradeoffs,
see [explicit SoA](soa-explicit.md) and [independent column storage](soa-independent.md). The following records the earlier automatic
layout experiments; their type identity and row-projection descriptions are historical.

SIMD across independent elements is the principal motivation for contiguous
columns. The historical grouped SoA prototype was not yet a numerical kernel
lowering implementation. These C11 kernels consume actual runtime array
storage through the internal span API and serve as a differential reference.

## Implementation at the grouped baseline

`S_SoaColumn` is a read-only borrowed byte span with logical length. The
compiler supplies a packed field prefix and width from the verified layout.
The runtime checks that this range fits the packed row width, but does not
validate arbitrary field descriptors at each access. The caller must keep
the array live and unchanged; a span may not outlive growth, replacement,
consumption or release. Empty spans have NULL data. There is deliberately
no aligned typed pointer contract: odd capacities can place a word column
at an unaligned address, and fixed-size `memcpy` gives a well-defined typed
load. The existing generic column-copy ABI remains for compatibility with
previous experimental emitters and for differential tests.

The emitter's single-field helper now acquires a span, normalizes/checks the
index inline and loads one field into the partial record. The borrow cannot
escape that helper, which performs no owner changes. MIR auditing still
checks the enclosing array operand; the internal C span lifetime is a
runtime/backend contract, not an independently instrumented MIR loan. No
new MIR opcode, changed logical type or changed backing storage is needed.

## Matched end-to-end scalar scan

Clang 17 `-O2`, Linux x86-64, 262,144 rows, snapshot replacement and eight
scan passes over both arrays, nine alternating repetitions of the previous
and current emitters linked to the same runtime. All checksums match.

| Record fields | AoS (ms) | Prior SoA (ms) | Span SoA (ms) |
| --- | ---: | ---: | ---: |
| bool, i64, bool | 20.246 | 34.095 | 14.682 |
| i64, i64, i64 | 21.044 | 34.566 | 17.320 |

These are entire process timings, not isolated SIMD kernel timings. The
span helper removes one runtime call and exposes fixed-size load and bounds
logic in generated C. It still acquires a span per scalar read, not per
loop. Peak requested heap and CoW metrics remain unchanged between SoA
emitters: 5,243,008 bytes for the padded layout and 12,583,040 for the word
layout (AoS peak 12,583,024 for both). Raw samples and counters are in
`soa-span-scan-clang17-O2.json`. No general throughput or default-policy
promotion follows from this workload.

## Isolated numerical kernel reference

The input is a real runtime AoS or SoA array of 262,147 padded rows
(`bool`, two `uint64_t` fields, `bool`), including odd column offsets and
vector tails. Addition writes a separate `uint64_t` buffer; dot product
uses a modular unsigned reduction, equivalent to Sirius i64 wrapping.
Both inputs are read-only; only the distinct output buffer is `restrict`.
Every addition result and the exact reduction checksum are validated.
Setup, allocation, span acquisition and checks are excluded from the timed
region. Driver and kernels are separate translation units without LTO.
Each kernel runs 100 passes, with seven repetitions alternating scalar/auto
and AoS/SoA order. Timings are process CPU time from C11 `clock()`, not
wall-clock end-to-end timings. The scalar build disables loop and SLP
vectorization. The auto build uses the same optimization level plus compiler
vectorization diagnostics.

Clang 17 `-O2`, Linux x86-64 AMD EPYC 9V74, medians (ms per 100 passes):

| Target | Kernel | Scalar AoS | Scalar SoA | Auto AoS | Auto SoA |
| --- | --- | ---: | ---: | ---: | ---: |
| Baseline | Addition | 16.122 | 13.133 | 16.162 | 8.032 |
| Baseline | Dot | 9.493 | 10.123 | 9.293 | 11.841 |
| `-march=native` | Addition | 14.800 | 11.625 | 27.054 | 7.810 |
| `-march=native` | Dot | 9.352 | 9.700 | 24.136 | 4.473 |

The baseline compiler reports two-lane vectorization of both SoA loops but
not AoS. Addition benefits; the modular 64-bit dot product does not. On the
native target it reports eight-lane vectorization for both layouts. SoA
addition is 1.49x and SoA dot product 2.17x faster than their native scalar
versions. Native auto-vectorized AoS is slower than scalar AoS in this
workload, so comparing only the auto versions would exaggerate the benefit.
The fastest native AoS variants remain scalar (14.800/9.352 ms), against
7.810/4.473 ms for native auto SoA. These results establish that unaligned
fixed-size copies need not prevent vectorization, not that every vectorized
loop is faster. CPU choice, field widths and working set matter. See the
raw JSON files for individual samples and exact compiler remarks.

At this baseline, no SIMDe dependency, floating-point kernel lowering, loop hoisting,
writable span or independently counted columns had been introduced. The subsequent
[emitted reduction experiment](soa-reduction.md) now implements a limited read-only
whole-function reduction; the measurements below describe the preceding revision. The
active Sirius compiler still lacks floating-point arithmetic; this benchmark
uses only modular integer arithmetic. SIMDe should be evaluated on the
same kernel contract only where the C compiler leaves a measurable gap.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_soa.py
CC=clang python tests/test_rewrite_soa_kernels.py
python tools/benchmark_soa_kernels.py --cc clang --json .build/kernels.json
python tools/benchmark_soa_kernels.py --cc clang --native --json .build/native-kernels.json
python tools/benchmark_rewrite_soa.py --cc clang --before-compiler /path/to/preceding/compiler --repeats 9 --json .build/scan.json
```

Follow-up: the [emitted reduction experiment](soa-reduction.md) recognizes a narrow
verified full-range modular reduction and acquires its span once. [Direct column writes](soa-column-writes.md) now avoid row gathers/scatters.
[Independent column CoW](soa-independent.md) is now implemented; first-class projections remain pending. The current C driver uses canonical field indices and the independently allocated columns. Historical timings and packed-prefix descriptions above are not measurements of that representation.
Avoid adding general-purpose language-visible pointers to support these optimizations.

## Validation

All 14 selected regression scripts passed, including independent generation-2
bootstrap, compiler-process ARC reconciliation, independent MIR loan and slot
occupancy audits, array and rewrap verification, static strings and repository
layout. The SoA suite covers all six ownership policies, empty and odd literal
capacities, negative-index hits/misses, full-row fallbacks, growth and snapshots;
the kernel smoke test exercises 67 elements and scalar tails. AddressSanitizer
and UndefinedBehaviorSanitizer passed for the field-read source fixture, runtime
span/CoW probe and standalone kernel reference with ARC enabled. Matched ordinary
C generation is byte-identical across all six policies on the preceding compiler
source graph. The ARC-audited experimental SoA compiler reproduces both its own
experimental C and the committed ordinary bootstrap. Ordinary compiler-wide
memory/timing, the full suite, GCC bootstrap, Windows and MemorySanitizer were
not rerun. No layout or ownership policy has been promoted.
