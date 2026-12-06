# Empty-array allocation experiments

The existing ABI distinguishes specialized i64 arrays (one header/payload
allocation) from generic arrays (a typed header carrying callbacks and a
separate payload). The baseline allocates a 24-byte i64 header for length zero
and a dummy element-sized payload for an empty generic array literal.

Two independent runtime flags preserve generated C and both string ABIs:

- `SIRIUS_EMPTY_I64_SENTINEL`: one immutable-in-use, actual typed static i64
  header, length/capacity zero; pointer-identity checks make retain/release
  no-ops. First append materializes a unique one-element array. The sentinel
  is not NULL and cannot be relocated or used for indexing. ARC registers
  its address at first construction; exact scans verify its physical
  refcount and zero extent.
- `SIRIUS_LAZY_EMPTY_ARRAY_DATA`: keep the typed generic header, but leave the
  payload NULL at zero length. Reserve already supports realloc(NULL, n)
  for `s_array_new`; that path allocates on first append. Generic element
  callbacks and independent edge scanners remain attached to each header.
  This is not a shared generic header sentinel.

Both flags are off by default. See `runtime/README.md` for usage and audit
contracts. A generic typed singleton would need a separate descriptor design,
not a universal NULL or sentinel that discards element metadata.

## Reproduction

```sh
python tools/benchmark_rewrite_empty_arrays.py --cc clang --repeats 7 --json .build/empty-clang.json
python tools/benchmark_rewrite_empty_arrays.py --cc gcc --abis heap --repeats 7 --json .build/empty-gcc.json
CC=clang python tests/test_rewrite_empty_arrays.py
CC=gcc python tests/test_rewrite_empty_arrays.py
```

The benchmark links identical optimized generated objects against four runtime
variants. Separate profiled runs reconcile byte and ownership counters;
ordinary runs have neither profiling nor ARC instrumentation. Timings are
serial, alternating traversal order per repetition, and output hashes are
checked outside the timed interval. The same compiler source graph is used
for dense and reused output requests. The reports contain raw samples,
source/runtime hashes and exact counters. The pooled compiler host uses
static strings; the requested output itself remains ordinary C.

## Matched requested bytes and ownership events

Clang 17 `-O2`, Linux x86-64, final source, ordinary dense output:

| Runtime variant | Fresh calls | Resize calls | Fresh requested bytes | Resize requested bytes | Peak live bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Heap baseline | 4,597,400 | 241,815 | 217,586,239 | 319,133,220 | 33,414,018 |
| Heap sentinel | 3,813,529 | 198,652 | 199,118,639 | 317,752,004 | 33,165,978 |
| Heap lazy | 4,554,445 | 241,815 | 216,911,902 | 319,133,220 | 33,411,454 |
| Heap both | 3,770,574 | 198,652 | 198,444,302 | 317,752,004 | 33,163,414 |
| Pooled baseline | 2,047,920 | 241,815 | 171,582,166 | 319,133,220 | 33,439,657 |
| Pooled both | 1,221,094 | 198,652 | 152,440,229 | 317,752,004 | 33,189,053 |

Both reduce fresh requests by 826,826 (18.0% heap, 40.4% pooled), and
resize calls by 43,163 (17.9%). Combined calls fall by 869,989. The i64
sentinel alone eliminates 827,034 combined fresh/resize calls. This accounts
for former first-append resize calls now materialized as fresh allocations;
fresh call savings alone are not the total eliminated empty-header count.
Lazy generic data independently removes 42,955 dummy payload allocations
and 674,337 freshly requested bytes. Its reserve path still issues the
same resize requests, with a zero old size instead of dummy bytes.

| i64 event (heap dense) | Baseline | Sentinel/both |
| --- | ---: | ---: |
| New heap arrays | 1,235,723 | 451,852 |
| Retains | 2,823,492 | 1,988,567 |
| Clones | 402,710 | 171,065 |
| Copied elements | 6,787,601 | 6,787,601 |

The 231,645 eliminated clones had zero elements; copied elements, generic
array clone/copy counts, dictionary clone/copy counts and all string
ownership events are unchanged within each ABI. The peak falls by 250,604
bytes (0.75%), while cumulative fresh + resize requests fall by 20,523,153
bytes (19.57 MiB). This is an allocation-churn optimization, not a solution to
the generic-array memory peak. These are requested bytes, not RSS or allocator
copy volume; the static header is excluded from heap metrics.

## Timing

Seven serial repetitions, Clang 17 `-O2`, median milliseconds:

| Variant | Heap dense | Heap reuse | Pooled dense | Pooled reuse |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 443.0 | 511.0 | 424.4 | 471.3 |
| Sentinel | 430.1 | 462.7 | 415.5 | 455.5 |
| Lazy | 450.5 | 498.1 | 411.2 | 458.3 |
| Both | 428.8 | 466.2 | 380.8 | 450.4 |

All 112 timed Clang translations reproduced their reference C byte-for-byte.
Both policies together improve the medians by 3.2–10.3%; the sentinel alone
improves all four medians. Lazy allocation alone is mixed. These are
descriptive medians, not confidence intervals. A preceding heap-only run
before the audit-only extent validation also reproduced the allocation
counts and favorable sentinel medians.

GCC 14.2 `-O2`, heap ABI, seven serial repetitions:

| Variant | Dense ms | Reuse ms |
| --- | ---: | ---: |
| Baseline | 500.5 | 551.5 |
| Sentinel | 479.0 | 513.6 |
| Lazy | 525.6 | 563.2 |
| Both | 489.2 | 517.7 |

All 56 timed GCC translations matched. All eight GCC profiles reproduce
Clang's exact ownership, requested-memory/capacity and peak-live-buffer
counters and output hashes. Sentinel-only medians improve 4.3–6.9%, both
improve 2.3–6.1%; lazy alone regresses. Retain the independent opt-in flags,
not a combined default. The sentinel is a stronger promotion candidate;
lazy allocation is a minor churn reduction with mixed elapsed results.

## Validation and limitations

- 16 independent memory-ledger/ARC configurations per toolchain (four
  variants, both string ABIs, audit on/off), Clang and GCC.
- 12 generated-C configurations per toolchain (both string ABIs, six
  ownership policies, both runtime flags, exact roots at every instruction
  and compiler-emitted loan auditing). Nested empty arrays and records,
  returns, recursive borrowed parameters, append and CoW snapshots pass.
- Sentinel identity, corrupted refcount, corrupted extent, forged root and
  invalid index probes passed on both toolchains. Existing static literal
  suite passed under Clang.
- Combined flags, both string ABIs, non-ARC byte-ledger probes passed
  Clang AddressSanitizer and UndefinedBehaviorSanitizer.
- Full bootstrap compiler linked with both flags and ARC auditing; dense
  self-compilation reproduced committed C, with 689 exact MIR root
  checkpoints at interval 2,000,000 and clean exit.
- All 168 final timed translations matched their reference C. No compiler
  source or generated bootstrap change. The full regression suite, MSan,
  native Windows and GCC pooled timing were not run. No RSS or lifetime
  histogram measurements; performance conclusions apply to this workload.

The next memory investigation remains attribution of generic array payload
peak and capacity growth to actual allocation sites and element types.
The generic empty-header sentinel is not implemented; its additional
complexity should be evaluated against the actual remaining header costs.
