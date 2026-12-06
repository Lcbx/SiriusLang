# Selective specialization worklist

## Problem and change

Before final generic-function ID remapping, `lower_graph` discovers and
caches concrete instances in definition/instruction order. The old worklist
constructed a new instruction array for every function, even when it had
no template calls. The final ID remap had already been made selective.

The retained implementation edits a local function row only at template
call PCs, and commits it after all calls have been resolved. Non-call
instructions and concrete calls are never reconstructed. The original row
remains in the functions array until success, including when a later call
fails, so the error module has the same partially processed rows as before.
New instances are still registered and enqueued before their definitions
are checked, and recursive lookup, the 128-instance limit, lexical origins,
type IDs, argument order and final remapping are unchanged. Lowering still
produces all-owned conventions. The two rewrite stages have similar update
mechanisms, but distinct worklist discovery and final target validation
responsibilities; no generalized pass abstraction was added.

The compiler's source graph contains no generic templates. Skip the entire
specialization scan when `template_modules` is empty. The later ID remap
still validates call targets, so this does not remove a verifier boundary.

## Matched measurement

Clang 17 `-O2`, Linux x86-64, ordinary heap strings and runtime allocation
policy, prior compiler source graph used as the input for both hosts. The
harness checks output digests and repeats profiles for determinism. The
one-byte difference in requested peak comes from the executable path
(`before-1` vs `after-1`), not a meaningful heap improvement. No changes to
runtime or language semantics.

| Counter | Dense before | Dense after | Combined before | Combined after |
| --- | ---: | ---: | ---: | ---: |
| Requested heap peak | 21967234 | 21967233 | 24040336 | 24040335 |
| Generic arrays allocated | 47142 | 46848 | 54231 | 53937 |
| Generic growth requests | 78174 | 76565 | 101695 | 100086 |
| Generic resize request bytes | 201340600 | 189181112 | 290926128 | 278766640 |
| Generic CoW clones | 3051 | 3051 | 3052 | 3052 |
| Generic elements copied by CoW | 491995 | 491995 | 538300 | 538300 |
| i64 arrays allocated | 809908 | 809320 | 1464424 | 1463836 |
| i64 retains | 2124067 | 2114993 | 4098132 | 4089058 |
| All fresh allocation calls | 4183999 | 4182823 | 4716406 | 4715230 |
| All realloc calls | 235629 | 234020 | 304041 | 302432 |
| Median ordinary seconds (9 repeats) | .421908 | .435822 | .609354 | .582717 |

The 294 avoided generic array allocations and 1609 growth requests remove
12,159,488 bytes of cumulative resize requests (6.04% dense, 4.18% combined).
These requests are not actual copy volume or peak memory. Generic CoW
counts and copied elements are unchanged. The additional no-template fast
path avoids 294 i64 allocations relative to the selective-only variant.
Timing is mixed: the dense median is 3.30% higher, the combined median
4.37% lower, with variable individual samples. No stable speedup or peak
saving is established. The change is retained for simpler work and lower
allocation churn, not a claimed speed improvement.

### Generic-heavy workload

32 concrete functions, 24 updates each, alternating ordinary arithmetic
and repeated calls to a generic relay that discovers another generic. Two
concrete argument types are cached and reused. The new mixed-call native
regression separately checks actual output, ARC, deterministic C and
specialization count.

| Counter | Dense before | Dense after | Combined before | Combined after |
| --- | ---: | ---: | ---: | ---: |
| Peak requested heap | 2450806 | 2450805 | 2450821 | 2450820 |
| Generic arrays allocated | 7350 | 7329 | 7833 | 7812 |
| Generic growth requests | 6942 | 6687 | 8729 | 8474 |
| Generic resize request bytes | 20496752 | 18897008 | 24899164 | 23299420 |
| Generic CoW clones | 20 | 38 | 20 | 38 |
| Generic CoW elements copied | 5601 | 11067 | 5601 | 11067 |

The 18 extra clones are consistent with one clone each for the 16
generic-calling concrete bodies and two relay instances; individual clone
origins were not separately instrumented. Previously these bodies were rebuilt with appends;
now a changed body copies its shared storage once. CoW counters do not
count old reconstruction appends or possible allocator relocation. The
change trades some counted CoW copying for fewer allocations and growth
requests; it is not a reduction in measured CoW volume on generic-heavy
input. Both policies produce byte-identical C on both workloads.

### Alternatives

Selective-only rewriting (without the empty-template guard) saves the same
generic allocations and growth requests on self-compilation, but only 294
rather than 588 i64 allocations. An iterator loop with an explicit PC
counter, instead of indexed scanning, gives identical allocation profiles
on that graph. A nine-repeat, rotated-order timing comparison of baseline,
indexed and iterator variants gave dense medians .447/.456/.431 s and
combined .574/.580/.594 s. The separate fast-path bootstrap overlapped
part of this exploratory timing run; treat the numbers as inconclusive.
The iterator form adds bookkeeping without a demonstrated advantage, so
the indexed form is retained. The final nine-repeat profile above was run
before the final regression/stress jobs started.

## Validation

Final independent bootstrap reproduced the committed C at generation 2.
All ten selected test scripts passed: bootstrap, generics, inferred generics,
compiler audit, linked modules, modules, imported unions, loan MIR, slot
occupancy and ownership IR. The mixed-call regression adds ordinary calls
before, between and after generic calls, two concrete argument types,
repeated cached instances, and nested discovery; it checks native output,
ARC, exact function count and deterministic emission. No full-suite, GCC,
Windows or optional MemorySanitizer rerun. No policy promotion.

## Next architectural investigation

The C emitter still accepts `Array[IR.Function]` in `emit_function`, but
its cross-function accesses are limited to callee borrow conventions.
Prototypes use only parameter/result types. Module-wide prepasses inspect
bodies/types for string support, managed arrays, aggregate rewrap helper
pairs, and optional literal pooling (first-occurrence order). These can
finish before emission releases any row. Audit and escape paths already
use `CallSignature` tables. `prepare_emission` currently returns the full
verified module and per-function cleanup/interval rows; `emit_mode_with_escape`
retains these and accumulates output strings before the final join. A future
experiment can pass signatures to the emitter, own the prepared value,
and release emitted bodies and per-function plans. Error results contain
only code/diagnostic/line rather than the module; caller-retained MIR must
still obey CoW. First measure emission-phase live/peak bytes separately:
prior global peak labels are in lowering and loan analysis, so progressive
emission may reduce the retained working set without changing global peak.
Do not recompute verification, alter literal/helper ordering, or promote
experimental modes. No emitter changes in this patch.

## Reproduction

Unpack the preceding archive as `../before`. From this revision:

```sh
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 9 --policy dense --policy combined --json .build/specialization.json
python tools/test_all.py --cc clang --match test_rewrite_bootstrap --match test_rewrite_generics --match test_rewrite_inferred_generics --match test_rewrite_compiler_audit --match test_rewrite_linked_modules --match test_rewrite_modules --match test_rewrite_imported_unions --match test_rewrite_loan_mir --match test_rewrite_slot_occupancy --match test_rewrite_ownership_ir
```

Generate the stress graph using this Python tooling snippet (not compiler
logic) and repeat the benchmark with `--source .build/spec-stress --repeats 0`:

```python
from pathlib import Path
root = Path('.build/spec-stress')
root.mkdir(parents=True, exist_ok=True)
lines = ['def measure(value) -> i64\n\treturn len(value)',
         'def relay(value) -> i64\n\treturn measure(value)']
for i in range(32):
    s = [f'def f{i}(x: i64) -> i64', '\tvar result = x']
    for j in range(24):
        if i % 2:
            s.append(f'\tresult += relay([{j}, x]) + relay("text")')
        else:
            s.append(f'\tresult += x + {j}')
    s.append('\treturn result')
    lines.append('\n'.join(s))
lines.append('def main() -> i64\n' + '\n'.join(
    f'\tprint(f{i}({i}))' for i in range(32)) + '\n\treturn 0')
(root / 'main.sirius').write_text('\n\n'.join(lines) + '\n')
```

Raw reports: `mir-specialization-worklist-clang17-O2.json` (retained),
`mir-specialization-stress-clang17-O2.json` (retained stress),
`mir-specialization-selective-clang17-O2.json` (without guard),
`mir-specialization-iterator-clang17-O2.json`, and
`mir-specialization-timing-experiment-clang17-O2.json` (exploratory timings).
