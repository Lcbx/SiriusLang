# Generic array constructor-lineage profiling

The primary empty-array experiment is **lazy payload allocation**: retain the
normal typed header and allocate element storage on demand. The independently
selectable immortal i64 empty-header sentinel is a comparison, not a
prerequisite. Neither default changes here.

## Reproduction

```
python tools/benchmark_rewrite_array_sites.py --cc clang --json .build/array-sites-eager.json
python tools/benchmark_rewrite_array_sites.py --cc clang --lazy --json .build/array-sites-lazy.json
python tools/benchmark_rewrite_array_sites.py --cc gcc --lazy --json .build/array-sites-lazy-gcc.json
CC=clang python tests/test_rewrite_array_sites.py
CC=gcc python tests/test_rewrite_array_sites.py
```

The tool obtains `--escape-report` output from the ordinary bootstrap and
checks that removing annotations yields ordinary C. It labels generic array
constructors using the function ID, function name, MIR PC and emitted C
element type, also handling generated rewrap helpers. Runtime-internal
constructors are deliberately left in bucket 0. The runtime keeps a diagnostic
site ID on each generic array header. Clones inherit the original constructor
site; resize and destruction follow the actual array. This is **constructor
lineage**, not attribution to the call site that causes a clone or append.
The report reconciles every generic payload allocation/release/resize byte
and event total, the simultaneous payload peak, and clone/element counts
against the existing byte and ownership profilers. Its per-site maxima and
peak snapshot are different quantities; do not sum independent maxima.

The extra header word and diagnostic statistics table are instrumentation;
the report is intended to measure generic **payloads**, not to compare whole
heap peaks or native timings. Capacity/used snapshots are taken immediately
after the allocation or reserve, before the next append publishes its length.
Bytes are requested bytes (not allocator usable size, RSS, or actual realloc
copy volume). The copied-byte counter is the logical CoW element bytes,
excluding retain/drop callback work and allocator-internal copying.

## Matched compiler workload

Current bootstrap, Linux x86-64, Clang 17 `-O2`, heap strings, dense host.
Both output layouts reproduce their ordinary reference C. GCC 14.2 reproduces
all lazy-profile rows, including every individual site and counter.

| Dense generic payload metric | Eager | Lazy |
| --- | ---: | ---: |
| Generic header creations (including CoW) | 47,437 | 47,437 |
| Zero-length births (including runtime `new`) | 42,956 | 42,956 |
| First growth from zero capacity | 21,931 | 21,931 |
| Zero-length births never grown | 21,025 | 21,025 |
| Fresh payload allocations | 47,436 | 4,481 |
| Fresh payload requested bytes | 38,007,465 | 37,333,132 |
| Resize requests | 81,038 | 81,038 |
| Resize-in bytes | 248,438,740 | 248,438,740 |
| Resize-out bytes | 123,850,511 | 123,481,668 |
| Peak payload bytes | 28,923,968 | 28,921,408 |

Lazy allocation avoids 42,955 dummy payload allocations (the unlabelled
runtime `new` already has no data). 48.9% of initially empty objects never
grow. The baseline minimum allocation for empty literals is not an element
slot; it accounts for 2,560 bytes at the first simultaneous payload peak.
The lazy path still calls realloc(NULL, n) on first append, counted as a
resize with zero old bytes. Growth and CoW copies are otherwise identical.
This supports the allocation-churn rationale, not a large peak-heap saving.
No timings were taken here; the previous empty-array timing experiment
reported mixed results for lazy alone.

## Peak composition with lazy allocation

All 261 explicit sites plus runtime bucket 0 are covered. The same peak
composition occurs for both output policies. Source names for the major MIR
types were checked against `src/ir.sirius`, `src/lower.sirius` and the emitted
C layouts; structural type IDs are graph-local.

| Constructor lineage (MIR PC) | Element C type | Element bytes | At peak (B) | Used (B) | Max length |
| --- | --- | ---: | ---: | ---: | ---: |
| `ir.decode_body` (65) | R79 (Flow) | 72 | 7,614,144 | 5,275,800 | 8,712 |
| `ir.elaborate_function` (267) | U67 (Instruction) | 64 | 6,768,128 | 4,689,600 | 7,629 |
| `ir.borrow_function` (346) | U67 (Instruction) | 64 | 6,704,640 | 4,621,184 | 7,629 |
| `lower.lower_graph` (1763) | U67 (Instruction) | 64 | 6,074,368 | 4,292,864 | 6,527 |
| `lower.lower_function` (4418) | R68 (two i64 fields) | 16 | 1,484,192 | 1,017,072 | 5,744 |
| Other sites | | | 275,936 | 168,842 | |
| **Total** | | | **28,921,408** | **20,065,362** | |

Five constructor lineages account for 99.05% of the simultaneous peak;
three generations of Instruction arrays alone account for 19,547,136 bytes
(67.6%). Flow arrays contribute another 7,614,144 bytes (26.3%). There are
8,856,046 reserved but not occupied payload bytes at this instant. This does
not imply that shrinking all capacities is profitable or that all live
snapshots are avoidable.

## Growth and CoW

The largest resize-in contributor is `ir.decode_body`: 61,327,872 bytes
from 6,488 requests. It constructs one Flow for each input instruction
(`count = len(program.instructions)`), so capacity planning can target a
known size. The next is `parser.parse` (Node, 40 bytes): 39,348,880 bytes
of requests. Together they represent 40.5% of the generic resize-in volume.
`Instruction` arrays across all sites account for 102,777,856 resize-in
bytes (41.4%). These are requested sizes, not measured copying.

Actual logical CoW element bytes total 37,319,292 for dense or reuse; the
three largest lineages are `parser.parse` (19,534,040), `ir.decode_body`
(8,772,336), and `ir.borrow_function` (7,797,632). These are separate from
resize requests and unaffected by lazy empty payloads. Clones are attributed
to the original constructor, so the profile identifies where to inspect but
not exactly which mutation forced each clone.

## Next priority and limitations

The most promising peak-memory investigation is whole-module snapshot
lifetime: `prepare_emission` passes the raw module through ownership
elaboration and borrow inference. `infer_borrows_checked` retains decoded
flows for every function while computing call conventions/demand and
constructing another function array. Investigate releasing superseded
bodies and per-function analysis when no longer needed, without weakening
validation or changing value semantics. Independently test exact-capacity
construction for `decode_body` (and other proven-size loops), with no eager
payload for length zero. Avoid adding a general reserve language feature or
reducing geometric growth factors globally without evidence. A subsequent
profile can identify the mutation sites responsible for parser/Flow CoW.

The profiler is single-threaded, as are the existing runtime diagnostics. It
covers generic arrays, not specialized i64 arrays, dictionaries, or string
payloads; runtime helpers share an explicit bucket. Full compiler attribution
uses heap-literal emission because the current CLI rejects combining
`--escape-report` and `--static-literals`; direct runtime tests cover both
string ABIs. No allocation lifetime
histograms, native timings, allocator copying or RSS were measured. It
changes no ordinary emitted C, compiler source, bootstrap or default
allocation/ownership policy.
