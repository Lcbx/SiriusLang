# Scalar binary64 implementation and validation

This revision implements the first scalar `f64` subset on the consuming SoA
kernel baseline. No new physical array ABI, floating-point array arithmetic,
or SIMD optimizations are introduced.

## Design

- `f64` is a canonical, unmanaged primitive; its C physical storage and slot
  class use `double`, not an integer word. It can appear in ordinary array
  cells, explicit SoA columns, records, optionals, unions and dictionary values.
- `IR.Constant` carries the binary64 bit pattern for a float destination.
  The existing lexer recognizes decimal/exponent tokens; the compiler's
  Sirius lowering normalizes the exact decimal rational using integer
  digit vectors, extracts a significand, and rounds by comparing the remainder
  with half the divisor. Ties are even, including subnormal and overflow
  boundaries. Unary negation is distinct and preserves negative zero.
- `NumericConvert` verifies `i64`/`f64` operand and result types; runtime
  integer-to-float conversion rounds explicitly with integer bits, and
  float-to-integer conversion checks `[-2^63, 2^63)` before the C cast.
- Scalar addition, subtraction, multiplication, division, negation and
  comparisons retain operation order. No implicit mixed-numeric promotion.
- A forward fact over the verified acyclic type table marks all types that
  can contain a NaN. Shared backing-buffer identity is not sufficient for
  equality of those arrays/dictionaries, even when nested in a record.
- The C emitter checks binary64 evaluation, rejects fast-math/finite-only
  flags and requests no FMA contraction. Compile both translation units
  with `-ffp-contract=off` and without unsafe FP flags. The default floating
  environment is round-to-nearest; external changes are not supported.
- `print`, `eprint`, `str` and interpolation use 17 significant digits for
  finite values and canonical `nan`, `inf`, `-inf` spellings, not a shortest
  decimal formatter. NaN payload and sign are not portable guarantees.

## Reproduction

```
python tools/generate_bootstrap.py --check --cc clang
SIRIUS_TEST_SANITIZERS=1 CC=clang python tests/test_rewrite_f64.py
CC=gcc python tests/test_rewrite_f64.py
python tools/test_all.py --cc clang
```

The focused test compares 118 emitted decimal bit patterns to Python's
independent binary64 conversion: ordinary literals, large exponents, random
significands, and exact decimal halfway boundaries with neighbors. It also
checks six ownership policies, exact ARC, independent slot and loan checks,
IEEE comparisons, NaN-containing shared aggregate equality, signed zeros,
checked conversion traps, managed snapshots, SoA float columns, linked generic
specialization, invalid expressions and typed-MIR verification. The Clang run
includes ASan/UBSan and native-target optimized code with contraction disabled.
The focused suite passed with Clang 17 and GCC 14.2 on Linux x86-64.

A separate contraction-sensitive program `x*y+z` (x=1.0000000000000002,
y=0.9999999999999998, z=-1.0) gives zero with Clang and GCC at
`-O2 -march=native`, and with `-ffp-contract=off`. The deliberately unsafe
Clang flag `-ffp-contract=fast` produced a nonzero fused result despite the
source pragma. It is not a supported build mode. Both compilers rejected
`-ffast-math` for generated float code. GCC's strict warning build initially
failed on an existing unbraced SoA row-construction loop; the emitter now
uses braces. The focused GCC suite subsequently passed.

## Scope and limitations

The new primitive shifts subsequent canonical descriptor IDs. Frontend
fixture expectations were adjusted, and the loan fault-injection test now
matches the generated record slot rather than hard-coding its descriptor ID;
old generated C is not expected to be
byte-identical. Bootstrapping from the preceding compiler needed generation
3; regeneration from the new primitive reached generation 2.

Contextual integer literal adoption, float module constants, float dictionary
keys, direct array equality, `f32`, other widths, explicit FMA, deterministic
reductions, float array arithmetic/fusion and the MIR interpreter are pending.
Inferred return types for float array literals may require annotations.
The exact decimal algorithm is deliberately simple; no compilation-speed or
memory improvement is claimed, and unusually long decimal inputs can require
substantial digit-vector work. Floating operations use mainstream IEEE
binary64 C targets; mixed-endian or excess-precision targets, external rounding
mode changes, and Windows have not been independently validated.
