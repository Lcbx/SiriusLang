# Ownership accumulation

This measures the **emitted native program**, not compiler execution or self-compilation. The fixtures are Sirius functions;
the runner appends a `main` that supplies the requested size and prints the
checksum. No MIR ownership policy or runtime layout is changed by profiling.

From the repository root:

```sh
python tools/benchmark_rewrite_ownership.py --json .build/ownership-current.json
# Linux, with separate whole-process peak RSS measurements:
python tools/benchmark_rewrite_ownership.py --rss --json .build/ownership-current.json
# A faster correctness/instrumentation check (also in the rewrite test suite):
python tests/test_rewrite_ownership_profile.py
# Larger scalar arrays, where native runtime dominates startup more clearly:
python tools/benchmark_rewrite_ownership.py --cases array_i64 array_shared --sizes 8192 16384 32768
```

Ownership modes: default (last-use drops and call transfers), `--ownership
conservative` (verified elaboration only), and `--ownership scope-drops`
(experimental lexical cleanup). Reports record the selected policy. Use `--help` for all supported policies.

Defaults: sizes 512, 1024, 2048; C11 `-O2` with strict warnings; one untimed
warmup and five timed native processes per case/size; two separate profiled
runs; one separate ARC-audited run per case at size 16. Use `--sizes`, `--cases`,
`--repeats`, `--optimization`, `--cc` and `--audit-size` to control these.
`--compiler path/to/rewrite` uses an existing compiler; otherwise the
runner builds the current compiler from the committed seed. Use the same
C toolchain, optimization level, sizes, fixtures and machine when comparing
changes. Compilation is outside the timing; each sample includes process
startup, accumulation, content validation, output and final cleanup. Avoid
running other CPU-intensive tasks during timing. `--rss` requires GNU time on
Linux; its separate run records maximum process RSS in KiB, not heap-only
memory or total allocated bytes. Small-program times and RSS are noisy.

## Workloads

| Case | Accumulation | Sharing |
| --- | --- | --- |
| `array_i64` | Specialized scalar array append | No source-level snapshot |
| `array_record` | Generic array append of inline `(i64, string)` records | No snapshot |
| `dict_i64` | Distinct integer key/value inserts | No snapshot |
| `dict_record` | Distinct integer keys, inline managed record values | No snapshot |
| `array_shared` | Scalar array append | Old array used after every update |
| `dict_shared` | Distinct integer key/value inserts | Old dictionary used after every update |
| `aggregate` | Append inline managed records to an array field of a record | No snapshot |

Every fixture checks the final length and every ID/value; record cases also
check the string field. Shared cases check the old length and previous last
value after each append/insert. All print `n*(n-1)/2`, with negative checksums
on failure. A common string is intentionally reused in managed-record cases so
string retain/release costs are not obscured by per-item string construction.
The runtime control test additionally checks shared indexed replacement, unique
append/insert, unique dictionary overwrite and counter agreement with the
existing `S_DICT_PROFILE` instrumentation.

## Counter definitions

`SIRIUS_OWNERSHIP_PROFILE` emits one `S_OWNERSHIP_PROFILE` line at normal native
process exit. Compile the rewrite runtime with this macro; the runner uses a
separate instrumented executable. The regular timed build has no counters or
profile report. The optional profile counts operations on the active runtime
representations only (`i64`: specialized arrays; `array`: generic arrays;
`dict`: generic dictionaries; `string`: strings).

- `*_new`, `*_free`: managed allocation creations and final destruction,
  including CoW clones; resizing an existing object is not a new object.
- `*_retain`, `*_release`: actual non-null reference-credit changes (including
  those caused by copying/dropping fields of inline records).
- `*_clone`: shared-buffer CoW clones; `*_copied`: existing elements/entries
  copied by those clones, not the newly appended item, growth, ordinary reads,
  or recursive bytes of referenced buffers. A clone of an empty buffer counts.
- `*_grow`: array capacity-increasing reallocations or dictionary rehashes
  after initial allocation. Cloning a buffer itself is not growth.
- `alloc_calls`: malloc/calloc requests in the active array/string paths and
  shared `s_alloc` helper (including generic buffers, dictionary tables and
  entries, and any heap-backed temporary). `realloc_calls`: array growth
  realloc requests, whether or not the allocation moves. These are counts,
  not allocated bytes; exclude libc, audit bookkeeping, OS filesystem helpers
  and the unused legacy `S_Dict_i64_i64` API.

The runner rejects missing or duplicate fields, nonzero exits, incorrect
checksums, unexpected stderr, nondeterministic profile counts and aggregate
credit/lifetime imbalances (`new + retain = release`, `new = free`). This is
not a substitute for ARC shadow-credit checks or physical-root/edge auditing.
Counters do not track record/union wrapper ownership; records are inline and
only their managed fields contribute to these measurements.


Use `--expect-counters` with a report from your own matched baseline when exact counter stability is required. Unshared accumulation should avoid unnecessary CoW; shared workloads must preserve snapshots. Compare timings, RSS and copied volume separately.
