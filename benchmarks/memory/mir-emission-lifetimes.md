# Progressive MIR release during C emission

## Dependency and lifetime change

`emit_function` previously received the complete function array; its only
cross-function reads were callee borrow conventions. It now receives the
existing `CallSignature` table. Module-wide type/helper discovery, literal
pool discovery (first-occurrence order), and prototypes are finished before
any verified rows are released. `emit_mode_with_escape` owns its prepared
value, emits one function using its existing verified cleanup/interval rows,
then replaces those rows with shared empty placeholders. The placeholders
are never read as function bodies or layout data. No verification or layout
analysis is recomputed. Diagnostics still return only code/error/line; the
raw module is not changed. A caller-retained snapshot is ordinary CoW.

The generated compiler C transfers the raw module into `prepare_emission`,
moves its result into the locally owned prepared record, updates the nested
arrays with `s_array_set`, and releases the record before the final string
join. No runtime or language change. The call signature table deliberately
shares the full borrow maps (only parameter entries are read by calls), so
those maps and parameter type arrays can remain live until their last use.

## Matched measurement

Clang 17 `-O2`, Linux x86-64, ordinary heap strings and array allocation.
Both hosts compile the **preceding revision's exact source graph**. The
new `tools/profile_rewrite_emission.py` instruments temporary generated C
and runtime copies. It obtains function IDs from escape-annotated output,
checks that stripped annotations reproduce the host C, instruments unique
preparation, function-emission and final-join calls, and samples the runtime's
existing requested-memory counter. Stage peaks are reset at each boundary;
phase 1 starts immediately after `prepare_emission` returns, phase 2 at the
final string join. Each sample is before `emit_function` after that function's
layout/audit construction. A phase includes all transient allocator requests
counted by the runtime but not allocator overhead, RSS, stack or C compiler
memory. The tool checks clean counters, deterministic profiles (two runs per
policy), and output hashes against uninstrumented execution. All four policy
output hashes also match across hosts. All values below are bytes.

| Policy | Preparation peak (both) | Post-preparation peak before | After | Saved | Global peak (both) |
|---|---:|---:|---:|---:|---:|
| Dense | 18,975,418 | 18,152,415 | 13,702,922 | 24.51% | 21,975,179 |
| Combined | 24,040,201 | 13,489,369 | 9,999,452 | 25.87% | 24,040,201 |
| Reuse | 19,310,160 | 19,349,331 | 14,974,147 | 22.61% | 21,975,191 |
| Combined reuse | 24,410,019 | 14,686,273 | 11,270,665 | 23.26% | 24,410,019 |

The peak before the final join drops by 3.26–4.24 MiB. The final join's
peak is unchanged: 10,400,834 dense; 8,598,815 combined; 10,044,424 reuse;
8,242,393 combined reuse. Generated C in the baseline already drops the
prepared record before joining all output strings. Therefore additional
body release cannot reduce that particular overlap; the remaining join
peak consists principally of output parts plus the joined string.

Dense per-function entry samples (294 functions):

| Function index | Before | After |
|---:|---:|---:|
| 0 | 12,431,508 | 12,444,302 |
| 73 | 13,176,765 | 11,774,833 |
| 147 | 14,482,946 | 9,979,712 |
| 220 | 16,268,868 | 7,206,153 |
| 293 | 17,356,999 | 5,944,669 |

Last function entry falls 65.75% in dense mode. This is a working-set
improvement during emission, not a reduction in compiler-wide peak.
The signature and empty row setup adds 17 allocation calls and 8 growth
requests on each measured policy, with unchanged i64/generic/dictionary
CoW clone counts. Independent generic payload peaks are unchanged because
other phases dominate those peaks. No hidden recomputation or extra C
reconstruction has been introduced.

## Validation

All eleven selected scripts passed: aggregate rewrap, independent bootstrap
(generation 2), compiler ARC audit, escape, functions, linked modules,
loan MIR, ownership IR, independent slot occupancy, slots and static literals.
The slot driver is now itself ARC-audited and explicitly checks that a
caller-retained module can be verified and re-emitted identically after
multiple emission policies. A malformed later body is rejected with the
same verification diagnostic, and the original snapshot still emits correctly.
The additional ordinary matched workload comparison checks all six policies
in total (including conservative and scope-only). The full suite, GCC
bootstrap, Windows and optional MemorySanitizer were not rerun. No policy
promotion.

## Reproduction

Unpack the preceding revision as `../before` and run from this revision:

```sh
python tools/profile_rewrite_emission.py --cc clang --host ../before/bootstrap/compiler.c --host-source ../before/src --source ../before/src --json .build/emission-before.json
python tools/profile_rewrite_emission.py --cc clang --host bootstrap/compiler.c --host-source src --source ../before/src --json .build/emission-after.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --repeats 5 --policy dense --policy combined --policy conservative --policy scope --json .build/emission-timing.json
python tools/test_all.py --cc clang --match test_rewrite_aggregate_rewrap --match test_rewrite_bootstrap --match test_rewrite_compiler_audit --match test_rewrite_escape --match test_rewrite_functions --match test_rewrite_linked_modules --match test_rewrite_loan_mir --match test_rewrite_ownership_ir --match test_rewrite_slot_occupancy --match test_rewrite_slots --match test_rewrite_static_literals
```

Raw phase reports: `mir-emission-before-clang17-O2.json`,
`mir-emission-after-clang17-O2.json`. The separate five-repeat ordinary timing
run (`mir-emission-timing-clang17-O2.json`) overlapped regression execution;
its timing results are noisy, but its deterministic profile and output hash
checks remain valid. The separate ordinary profiles differ by at most two bytes in global peak
(likely command-line path lengths); within the matched phase measurements
global peaks are exactly unchanged.

An additional isolated ordinary timing run after the regressions used
`clang -O2 -I runtime` to build both hosts against the same runtime, then
alternated host/policy order (one discarded warmup, nine recorded samples)
on the same workload and output path. Raw data and source hashes are in
`mir-emission-timing-isolated-clang17-O2.json`.

| Policy | Baseline median (s) | New median (s) | Change |
|---|---:|---:|---:|
| Dense | 0.4193 | 0.4106 | -2.1% |
| Combined | 0.5444 | 0.5654 | +3.9% |
| Conservative | 0.2131 | 0.2183 | +2.5% |
| Scope | 0.2902 | 0.2956 | +1.9% |

Timing results remain mixed and the runs are short. A small slowdown in
some policies is possible; no throughput improvement or rigorous bound on
regression is established. The measurable benefit is phase-specific memory.

## Follow-up

This completes the demonstrated emitter body overlap. Do not reopen pruning,
read history or combined-mode compaction solely because the global peak
remains earlier: require attribution and a materially different approach.
Prioritize observable language conformance (insertion-ordered dictionaries)
and outstanding independent correctness/portability gates next.
