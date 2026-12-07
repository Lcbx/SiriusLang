# Verified integer-array fusion regions

## Implementation and proof boundary

The existing native whole-function expression DAG remains the only fused
kernel emitter. After raw typed MIR verification and before ownership
elaboration, the new outliner searches single basic blocks for a bounded
(25-PC) numeric region ending in an array arithmetic operation. It walks the
operand dependencies backwards, checks global single definitions and operand
occurrence counts, and requires every eliminated definition to have no reads
outside the region. Intervening non-Nop instructions must all contribute to
the result. External leaves must be distinct from region-defined slots and
lexically active throughout the original interval. Only wrapping integer
arithmetic, integer constants and numeric copies are allowed. Calls, control
flow, cell traps, mutation and other effects are boundaries. This does not
cross lexical scope ends of external values or reorder independent shape
traps. Pure numeric whole functions retain their existing planner; already
borrowed raw functions are not outlined.

The region is remapped into a private ordinary typed MIR helper returning the
original result type. Its argument slots are the external leaves in first-use
order; all intermediate slots are helper-local. The caller retains its original
PCs, lexical points and slot identities: private definitions become Nops and
the last operation becomes a Call. Helpers are appended, preserving original
function IDs. The transformed module is verified again before ownership
elaboration. Existing borrowed/owned call conventions, ARC, transfer analysis
and physical slots apply normally. The existing native helper computes shape
checks in original order and holds its owned input credits until exit. The
native branch audits its actual roots; independent loan and slot tools audit
the original labeled helper reference and the outlined caller. The reference
is not identical to the pre-outlining caller and can have different resource
lifetimes. `--escape-report` disables both outlining and native fusion.

There is no new runtime ABI, no new MIR opcode, no in-place reuse and no SIMDe
dependency. Intermediate results with escaping consumers, redefined slots, unrelated
operations in the middle, or cross-block dependencies can prevent outlining. Region planning is deliberately conservative, not a general
loop optimizer. If transformed module verification fails, the compiler reports
a kernel-outlining error; the new tests verify the intended positive and
negative cases. Allocation failure ordering is not guaranteed. The original
compiler snapshot is unchanged by the pass.

## Reproduction

```sh
python tools/generate_bootstrap.py --check
SIRIUS_TEST_SANITIZERS=1 python tests/test_rewrite_array_regions.py
python tools/benchmark_array_fusion.py --cc clang --region array --json .build/regions-array.json
python tools/benchmark_array_fusion.py --cc clang --region soa --json .build/regions-soa.json
```

Add `--baseline-compiler /path/to/preceding-compiler` to compare the same
source with the previous unoutlined compiler. An optional `--compiler` accepts
an already-built current compiler. The preceding compiler was built from the
array-fusion archive and its generated source matched that committed seed.
The same runtime is linked for all variants; `SIRIUS_ARRAY_UNFUSED_REFERENCE`
selects the outlined helper's ordinary MIR reference. The scalar build disables
loop and SLP vectorization. Results include construction and updates, not just
kernel arithmetic. The runtime counters measure requested backing bytes, not
allocator metadata, actual allocator copy volume or RSS.

## Measured workloads

Linux x86-64, Clang 17 `-O2`, baseline ISA, 262,147 elements, 32 passes and nine
rotating repetitions, pinned to CPU 4. A retained input snapshot is checked.
Timings overlapped the regression run; these are directional, not isolated
speed guarantees. The expression is `a * 3 + b - 1` directly in a loop, or
`a.mass = a.mass * 3 + b - 1` for the SoA case. The RHS `b` is full-length or
singleton. All four variants validate identical output and the snapshot.

| Workload | Previous unoutlined | Outlined unfused | Fused scalar | Fused auto |
| --- | ---: | ---: | ---: | ---: |
| Array, equal | 14.880 ms | 31.060 ms | 12.047 ms | 10.758 ms |
| Array, singleton | 10.431 ms | 23.117 ms | 10.018 ms | 9.766 ms |
| SoA, equal | 40.549 ms | 40.411 ms | 17.294 ms | 13.933 ms |
| SoA, singleton | 24.280 ms | 24.837 ms | 11.860 ms | 11.437 ms |

| Workload | Previous peak bytes | Outlined reference peak bytes | Fused peak bytes | Previous → fused integer allocations |
| --- | ---: | ---: | ---: | ---: |
| Array, equal | 12,583,056 | 14,680,256 | 12,583,056 | 98 → 34 |
| Array, singleton | 8,388,760 | 10,485,960 | 8,388,760 | 98 → 34 |
| SoA, equal | 18,874,584 | 18,874,584 | 16,777,384 | 99 → 35 |
| SoA, singleton | 14,680,288 | 14,680,288 | 12,583,088 | 99 → 35 |

Result allocations decrease from 96 to 32. Cumulative requested i64 allocation
bytes (excluding growth) fall by 134,220,800 bytes in each case. The ordinary
array's original peak is already lower than the outlined unfused reference;
its fused peak is unchanged against the actual prior compiler. The outlined
unfused path is slower in that workload, so it must not be used alone as a
performance baseline. Clang reports two-lane vectorization with interleaving
for the contiguous kernel. The scalar-to-auto difference is separate from
eliminated allocations/traversals. Raw measurements: [array](array-regions-array-clang17-O2.json)
and [SoA](array-regions-soa-clang17-O2.json).

## Compiler-process cost and validation

On the exact preceding compiler source graph the old and new compilers emit
byte-identical C under all six ownership policies. No region is selected on
that graph. Matched compiler-process requested heap is unchanged to within
one byte (Linux x86-64, Clang 17 `-O2`):

| Policy | Previous peak bytes | Current peak bytes | Allocation calls, previous → current |
| --- | ---: | ---: | ---: |
| Default | 24,708,747 | 24,708,746 | 4,694,701 → 4,694,703 |
| Combined drops | 26,004,953 | 26,004,952 | 5,285,610 → 5,285,612 |

Generic-array retains increase by 652 in each case. Compiler timing was not
measured. To reproduce, compile the preceding and current `bootstrap/compiler.c`
with the same runtime using `clang -std=c11 -O2 -DSIRIUS_OWNERSHIP_PROFILE
-DSIRIUS_OWNERSHIP_PEAK -DSIRIUS_MEMORY_PROFILE -I runtime` and run each
compiler with `--compile-modules` and `--compile-modules-combined-drops`
on the preceding revision's `src` module graph, entry `main`. Compare generated
C and parse stderr using `tools/benchmark_rewrite_memory.py`'s `checked_profile`.
Raw profiles: [compiler](array-regions-compiler-clang17-O2.json).

All 38 selected regression scripts passed on the final compiler, with the
sanitizer option enabled, followed by the repository-layout test. The
independent bootstrap reached generation 2 and the compiler-process ARC audit
passed. The new native suite covers two direct SoA column assignments inside
loop/conditional control flow, multiple independent regions, a reused
intermediate, a retained snapshot, empty and singleton inputs, an escaping
intermediate, non-taken invalid-shape branches, and shape traps before/after
observable output. Native and reference branches run with exact ARC in all
six ownership modes. The separate typed-MIR driver checks raw validation,
caller snapshot preservation, an externally read temporary, lexical leaf
expiry and a control-flow join. Independent slot/loan instrumentation verifies
the caller and ordinary helper reference, not the native kernel's physical
slots. ASan/UBSan cover the optimized native branch. The full suite, GCC
bootstrap, Windows and optional MemorySanitizer were not rerun.
