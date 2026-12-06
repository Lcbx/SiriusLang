# Emitted SoA modular reduction

## Scope

Starting with the grouped-column span revision, this experiment recognizes the
verified logical MIR of a whole-function `i64` reduction:

```sirius
def sum_b(a: Array[Row]) -> i64
	var result = 0
	for i in 0..len(a)
		result += a[!i].b
	return result
```

Only one borrowed array parameter, an eligible flat primitive record, a single
`i64` field, a zero accumulator, a zero-based induction variable with step one,
and wrapping addition qualify. The matcher checks the complete non-Nop
instruction sequence (18 operations), data dependencies, distinct logical slots,
and the exact branch and backedge destinations. It accepts a single optional
clear/drop of the already-read trivial row. Verified MIR establishes operand types
and valid ownership conventions. No initialized owned managed value is created by
this sequence. The length bound cannot exceed `INT64_MAX` for a real allocation
with at least eight bytes per element on the supported 32/64-bit targets. Calls,
array mutations, multi-field reads, different bounds, other arithmetic, side
exits and other ownership conventions fall back. The matcher intentionally
rejects larger bodies rather than trying to perform general CFG analysis.

The kernel calls `s_array_soa_column` once using the C-computed packed field
prefix, reads unaligned cells with fixed-size `memcpy` into `uint64_t`, and adds
modulo 2^64. The array's borrowed parameter convention and complete effect-free
body establish owner lifetime. Empty spans do not dereference NULL. No runtime
or logical MIR change, SIMD dependency, floating-point reassociation, or new
source syntax is needed.

The original MIR emission remains in the same function as a C preprocessor
alternative. `SIRIUS_SOA_SCALAR_REFERENCE` forces it, and ARC builds always use
it. Explicit loan/slot-audit emission does not generate the kernel. Independent
native loan/slot tooling selects the scalar branch and reports
`excluded_soa_kernels`; it does not independently prove kernel span provenance.
The native fast path is separately tested by differential execution and sanitizers.
Conservative and scope-only policies do not infer borrowed parameters and retain
the scalar reference. SoA is still opt-in.

## Matched measurement

The benchmark uses `tools/benchmark_rewrite_soa.py`'s existing Sirius source
pattern, with 262,147 records (odd length), a retained snapshot, one field
replacement and 32 scans over both arrays. The emitted AoS and SoA C and a single
runtime object are compiled with Clang 17 `-O2`. Each variant is run nine times,
alternating order; wall time includes construction, CoW, scanning, output and
process startup. No LTO. The scalar kernel disables loop and SLP vectorization
in the generated translation unit; the scalar reference uses the same emitted
C with `SIRIUS_SOA_SCALAR_REFERENCE`. The runtime and representation are
identical between the three SoA variants. Values below are medians, milliseconds.

| Target | Layout | AoS | SoA reference | SoA scalar kernel | SoA auto kernel |
| --- | --- | ---: | ---: | ---: | ---: |
| Baseline | padded | 58.696 | 38.935 | 12.230 | 8.784 |
| Baseline | three words | 61.517 | 45.115 | 15.261 | 13.089 |
| `-march=native` | padded | 56.367 | 38.665 | 11.987 | 8.585 |
| `-march=native` | three words | 61.624 | 44.241 | 15.374 | 12.397 |

Linux x86-64, Clang 17. Diagnostics on the generated loop itself report width
2 / interleave 2 for the baseline target and width 8 / interleave 4 for native.
Both variants produce the exact reference result. On baseline, the auto kernel
is 4.43x/3.45x faster than prior scalar SoA and 6.68x/4.70x faster than AoS
(padded/words). The scalar kernel accounts for most of that gain; the auto
kernel is a further 1.39x/1.17x faster than the scalar kernel. These are
end-to-end figures for this reduction workload, not isolated SIMD instruction
throughput. No global performance claim, compiler-wide peak claim, or default
policy promotion follows. Raw samples, checksums and remarks are in
`soa-reduction-baseline-clang17-O2.json` and `soa-reduction-native-clang17-O2.json`.

## Reproduction

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_soa_reduction.py
python tools/benchmark_soa_reduction.py --cc clang --json .build/reduction.json
python tools/benchmark_soa_reduction.py --cc clang --native --json .build/reduction-native.json
```

Next: direct column updates with an explicit unique-storage contract, then
independently counted columns. A general kernel planner should be developed
when numerical transformations and projections have explicit logical operations;
do not broaden this exact MIR idiom into an ad hoc collection of loop patterns.

## Validation

All 14 selected regression scripts passed with Clang 17, including the
independent generation-2 bootstrap, whole compiler-process ARC reconciliation,
existing loan and physical slot occupancy checks, grouped SoA tests and the new
reduction suite. The new suite was rerun after tightening marker recognition in
the audit tooling. It executes ordinary AoS, optimized SoA, forced scalar
reference and ARC-instrumented reference under all six ownership policies. It
covers odd and empty lengths, a one-row input, a 67-element tail, wrapping sums,
negative values, snapshots and different loop bounds, mutation, multiple fields,
and side exits. The typed MIR driver rejects altered bounds, step/dataflow,
backedges and arithmetic including an overlapping bound/sum logical role.
The optimized native path (without ARC fallback) also passed ASan/UBSan at
`-O2`. Matched ordinary C is byte-identical across all six ownership policies
on the preceding revision's source graph. The ARC-audited experimental SoA
compiler reproduced both its own experimental C and the committed ordinary
bootstrap byte-for-byte; the compiler source graph itself contains no matching
sum kernel. The full suite, GCC bootstrap, Windows, MemorySanitizer and
compiler-wide memory/timing profiles were not rerun. No policy was promoted.
