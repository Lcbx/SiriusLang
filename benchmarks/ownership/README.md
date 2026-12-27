# Ownership accumulation

Run the emitted native accumulation workloads from the root.

```sh
python benchmarks/benchmark_ownership.py --json .build/ownership.json
python benchmarks/benchmark_ownership.py --rss --cases array_i64 array_shared --sizes 8192 16384 32768
python tests/test_rewrite_ownership_profile.py
```

Match compilers, runtime, native flags, inputs and ownership mode. The runner separates warmed uninstrumented timing, repeatable ownership reports and ARC-audited fixtures. Timings include startup, verification and cleanup. `--rss` uses a separate Linux GNU time run. Use `--compiler`, `--ownership` and `--help` to select variants.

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

Fixtures check every value and saved snapshot, then print `n*(n-1)/2`. Managed records reuse one string to isolate retain/release. Runtime controls check shared replacement, unique append/insertion/overwrite and dictionary counter parity.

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

## Dynamic callback accumulation

```sh
python benchmarks/benchmark_dynamic_fold.py --compiler path/to/sirius \
    --sizes 4096 16384 --repeats 5 --json .build/dynamic-fold.json
python benchmarks/benchmark_dynamic_fold.py --compiler path/to/sirius \
    --mixed --sizes 4096 16384 --repeats 5 --json .build/mixed-fold.json
```

Run once per compiler revision with the same toolchain. This compares
`Std.Functional.fold` with a known callback and a callback selected at runtime.
Both append integers into an initially reserved accumulator and validate every
result element. The runner reports balanced ownership counters from a separate
profiled executable, and alternating uninstrumented `-O2` native samples after
one warmup per variant. Timings include process startup, final verification and
cleanup. `--mixed` makes the unselected alternate callback borrow the accumulator
rather than consume it. A uniquely owned accumulator passed to a consuming target
should have the same copy counts as the direct callback even in that case; shared
data may require copies. The regression
`tests/test_rewrite_dynamic_call_take.py` checks this comparison, as well as
partial transfers, dispatcher-owned roots, mixed borrowed tokens and preserved snapshots.

## Managed SoA column replacement

`tests/drivers/managed_column_take.sirius` repeatedly replaces a string, an
integer array and a managed record in separate columns, while keeping an
original SoA snapshot live. Compare generated C from matched compilers with
identical runtime and native optimization flags. For example (POSIX shell):

```sh
mkdir -p .build
OLD tests/drivers/managed_column_take.sirius .build/columns-old.c
NEW tests/drivers/managed_column_take.sirius .build/columns-new.c
for mode in old new; do
    clang -std=c11 -O2 -DSIRIUS_OWNERSHIP_PROFILE -I runtime \
        .build/columns-$mode.c runtime/sirius_rewrite_runtime.c -lm \
        -o .build/columns-$mode
    .build/columns-$mode
done
```

Compare balanced string and i64-array retain/release totals independently of
allocation calls and column clone counts. Last-use transfer removes the
replacement's retain/release pair, not the snapshot's required CoW. For native
timing, use a larger loop count in the same fixture for both compilers, remove
the profile macro, warm up both executables and alternate execution order.
`tests/test_rewrite_managed_column_take.py` checks the default and reused-slot
profiles, all ownership policies, live and borrowed values, self-replacement,
nested managed columns, ARC, loans, slot occupancy and checked traps.

## Direct field-array reads

`field_array_reads.sirius` is a standalone workload, rather than an accumulation
runner case. It sums a nested record's integer array using an explicit bound;
a managed sibling array makes accidental aggregate copying visible. Compare
both default and conservative ownership, using the same compiler/runtime pair
for each revision. For example (POSIX shell, Clang):

```sh
mkdir -p .build
python tools/build_compiler.py --cc clang --output .build/sirius
.build/sirius benchmarks/ownership/field_array_reads.sirius .build/read.c
clang -std=c11 -O2 -DSIRIUS_OWNERSHIP_PROFILE -I runtime .build/read.c runtime/sirius_rewrite_runtime.c -lm -o .build/read
.build/read
.build/sirius --conservative-ownership benchmarks/ownership/field_array_reads.sirius .build/read.c
clang -std=c11 -O2 -DSIRIUS_OWNERSHIP_PROFILE -I runtime .build/read.c runtime/sirius_rewrite_runtime.c -lm -o .build/read
.build/read
```

Both must print `499500`. Compare retain/release totals, allocations and CoW
counters independently of timing. The default loan pipeline can already avoid
projection retains; direct path reads additionally avoid owned intermediate
projections in conservative mode. Use uninstrumented matched builds for any
native timing claims.

## Indexed field updates

```sh
python benchmarks/benchmark_indexed_field_updates.py --help
```

Use this runner for managed cells under indexed record fields. Select workload
sizes and repeats with its CLI, pass the previous compiler with `--reference` and
the candidate with `--compiler`, and keep native flags and runtime matched. Check values, preserved
snapshots and ownership/memory counters before comparing ordinary timings. Save
the JSON report under `.build/`.
