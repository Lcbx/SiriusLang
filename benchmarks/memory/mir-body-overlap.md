# Release superseded MIR bodies during ownership passes

The preceding [flow lifetime experiment](mir-lifetimes.md) releases each
borrow-inference decoded flow row after rewriting its function. The next
source of overlap was the input `Module` retained alongside a growing array
of rewritten functions. The compiler's own inferred calling conventions
matter here: replacing a local copy of `module.functions` is insufficient
if an enclosing caller still owns the original module.

## Dependency and lifetime changes

`ir.CallSignature` carries only parameter types, the result type, and the
immutable borrow map. Call validation, transfer eligibility, loan/occupancy
plans and escape reporting use this view rather than an array of complete
functions. Only parameter positions in the borrow map are consulted by
cross-function checks. The map is shared rather than truncated or copied.
Full signature validation (including local slot types and borrow origins)
precedes body processing at the same boundaries as before. Each body is
still decoded and verified as before; no instructions are trusted because a
callee signature is available.

Ownership elaboration, lexical drops, borrow rewriting and last-use drops
replace one function at a time in a local `Module` value. Mutating the local
module record directly exposes the existing ownership demand analysis to
the module's caller: the generated compiler now takes the module credit
through `prepare_emission` and its passes, rather than borrowing a separate
owner held by the caller. Unique backing arrays can be updated in place;
caller-retained snapshots continue to use ordinary CoW semantics. No new
mutable shared objects, special lifetime primitive or runtime ABI is used.

The recursive convention fixed point still sees every elaborated body and
its decoded flows. Replacements begin only after convergence. The lexical
and last-use passes take a stable signature snapshot before replacing any
rows. Later bodies and recursive calls therefore see the original call ABI
of that pass, not a mixture of rewritten bodies. No extra decoding or fixed
point iteration is introduced. Existing final verification is unchanged.

An initial variant built signature views but updated a separate local
function-array binding. It reduced dense peak requested heap by only 30,089
bytes (0.10%). Inspection of generated C found that `prepare_emission` still
used a borrowed module parameter, preventing release of the original owner.
The retained direct-module-update variant instead receives an owned
parameter; the emitter passes a last-use transferred module to it. This is
an ownership-lifetime improvement, not merely an API or data-layout change.

## Reproduction

Use the unmodified input archive at revision
`4faf4d92be9769aade9c4a9ced84290a5547a896` as both baseline host and source
workload, with the current bootstrap as the second host. The host C, input
source hashes, runtime hashes and exact output hashes are recorded in the
raw reports. All profiles are ordinary heap-string, eager generic-payload
runtime builds using Clang 17 `-O2` on Linux x86-64, with no site headers or
ARC initialization. The driver requires two identical profiles per row and
byte-identical emitted C per policy across hosts.

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 5 --json .build/mir-body-overlap.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 0 --policy conservative --policy scope --policy combined --policy combined-reuse --json .build/mir-body-overlap-other.json
```

## Matched results

| Requested C | Peak heap before (B) | After (B) | Reduction |
| --- | ---: | ---: | ---: |
| Dense | 29,606,580 | 26,930,666 | 9.04% |
| Reuse | 29,606,592 | 26,930,678 | 9.04% |
| Conservative | 26,930,690 | 26,930,689 | ~0% |
| Scope | 28,972,602 | 26,930,678 | 7.05% |
| Combined | 35,659,995 | 26,930,681 | 24.48% |
| Combined reuse | 35,659,995 | 26,930,681 | 24.48% |

Combined-mode peak falls by 8,729,314 bytes (8.32 MiB). Its independent
array-data peak also falls, from 28,491,144 to 24,294,160 bytes. The
conservative and scope modes retain the same independent array-data peak
as dense. All six policies preserve their generic, i64 and dictionary CoW
clone and element-copy counts. The conservative path is effectively
unchanged: the original peak already occurs outside the eliminated overlap.
See the [other-policy raw report](mir-body-overlap-other-clang17-O2.json).

Dense peak requested bytes fall by 2,675,914 (2.55 MiB). Peak live backing
objects fall from 38,553 to 36,888. The independent generic-array data peak
remains exactly 24,294,160 bytes, so this is not a reduction in that maximum.
At the total-heap peak, generic-array data changes from 22,802,568 to
24,294,160 bytes and i64 backing bytes from 6,567,520 to 1,730,008. The
composition of the peak has changed; category maxima are not simultaneous.
The exact program point of the new maximum has not been located.

| Dense ownership counter | Before | After |
| --- | ---: | ---: |
| Fresh allocator calls | 4,597,941 | 4,597,945 |
| Reallocation calls | 241,816 | 241,824 |
| Generic header creations | 47,439 | 47,441 |
| Generic retains | 2,512,497 | 2,443,740 |
| i64 retains | 2,823,706 | 2,759,608 |
| String retains | 1,029,839 | 961,082 |
| Generic CoW clones | 3,361 | 3,361 |
| Generic elements copied | 1,014,539 | 1,014,539 |
| i64 CoW clones | 402,744 | 402,744 |
| i64 elements copied | 6,787,633 | 6,787,633 |
| Dictionary CoW clones | 1,617 | 1,617 |

The extra allocations and growth requests are small but not zero. Fewer
retains/releases and earlier release explain the benefit; no CoW-copy
reduction is claimed. The measurements count requested backing bytes, not
process RSS, stack use, allocator rounding or allocator-internal copies.
Five ordinary timing samples gave dense medians of 0.477 → 0.497 s and reuse
medians of 0.548 → 0.520 s. Other regression work ran on the same host during
this measurement, so these mixed results are not evidence of a speedup or a
reliable timing regression. See the [dense/reuse raw report](mir-body-overlap-clang17-O2.json).

## Validation and remaining work

All six distinct ordinary ownership policies and the explicit early-drop
alias emit byte-identical C on the unchanged full source graph. The bootstrap
fixed point converged at generation 2 and the independent bootstrap `--check`
passed with both Clang 17 and GCC 14.2. The new typed MIR regression holds raw, elaborated and inferred
snapshots across successive rewrites, checks their preserved instruction
kinds, and requires rejection of a malformed later body after a valid first
function has been rewritten. It passed under native ARC. Selected regression
coverage includes recursive borrowing, repeated consuming/borrowed arguments,
lexical/combined compaction, compiler-process ARC, MIR loan auditing, physical
slot occupancy, escape reporting, memory profiling and site attribution.
The full Clang regression run passed 74 of 75 scripts. The remaining
`test_rewrite_layout.py` fails on the missing `docs/history/` README link;
the identical failure was reproduced in a pristine extraction of the input
archive. Other pre-existing broken documentation links are outside this
change. Optional MemorySanitizer checks were skipped.

Combined-mode empty-clear compaction still retains the previous module for
its error result. Final C emission also retains the verified module for its
module-wide scans and function emission. Neither is silently changed here;
releasing their bodies requires examining the error contract and emitter
metadata dependencies separately. The unchanged generic-payload maximum
makes exact-capacity decoded-flow construction and attribution of its
remaining CoW sites appropriate next experiments. No ownership or runtime
policy has been promoted. The current compiler has no MIR interpreter, and
no Windows, GCC regression-suite, or MemorySanitizer validation was performed for this change.
