# Experimental grouped SoA: single-field reads

The prior grouped prototype reconstructed every record on a checked read,
including a scalar projection `a[!i].field`. Keep the logical type, the
verified MIR and the grouped array handle ABI unchanged. The new
`IR.single_field_array_reads` plan recognizes adjacent ArrayRead/ReadField
pairs within a basic block. The row must have exactly one defining
instruction, must not be a parameter, and must have exactly one observable
operand occurrence in the function (including implicit loan dependencies;
trivial record destruction does not observe contents). Multi-use, escaping,
nonadjacent, multiply defined and CFG-boundary cases conservatively gather.
The plan is computed only for experimental SoA emission; eligible layouts
remain flat nonempty records with primitive i64/bool/enum fields.

The emitter supplies a target-C `sizeof` sum giving the column's packed
prefix and its field width to `s_array_read_soa_column`. The runtime uses
one memcpy at the original bounds-check position; it exposes no pointer.
The C helper returns a zero-filled temporary record with the requested field
populated, so MIR coordinates, physical slot occupancy and cleanup remain
unchanged. No whole-row value can observe the omitted fields by the proof.
This does not eliminate the logical row slot, optimize optional reads or
multi-field reads, expose a first-class column projection, or enable typed
column SIMD. The API is internal: the compiler must provide the actual
layout's packed field prefix and width, not an arbitrary row offset.

## Matched timings

Linux x86-64, Clang 17 `-O2`, 262,144 rows, snapshot and one replacement,
nine alternating repetitions, previous and current emitter output linked
to the same current runtime. The ordinary AoS C matches byte-for-byte on the
same source. All profile outputs match the arithmetic checksum. Peak
requested heap, one CoW clone of 262,144 cells, and array allocation/growth
counts remain unchanged between the two SoA variants.

| Record fields | AoS (ms) | Prior SoA (ms) | Single-field SoA (ms) |
| --- | ---: | ---: | ---: |
| bool, i64, bool; eight scans | 20.203 | 66.878 | 34.388 |
| i64, i64, i64; eight scans | 24.367 | 70.192 | 37.369 |
| bool, i64, bool; zero scans | 8.588 | 7.221 | 7.102 |
| i64, i64, i64; zero scans | 8.323 | 9.179 | 9.713 |

Each scan pass visits both arrays. The zero-pass control still builds the
array, retains a snapshot, and updates one row (profile confirms the clone).
Timings include process startup. This control is not direct isolated kernel
measurement, and differences of medians are not paired kernel samples.
End-to-end SoA time is 48.6% / 46.8% lower than the prior gather path; it is
still 1.70x / 1.53x slower than AoS in these scan cases. The no-scan control
shows that the reduction is primarily due to the read path. Padded SoA peak
remains 5,243,008 bytes against AoS 12,583,024 (58.3% lower); all-word SoA
peak remains 12,583,040. No memory saving beyond padding removal or policy
promotion is claimed. Raw counters and timing samples:
`soa-column-build-clang17-O2.json`, `soa-column-scan-clang17-O2.json`.

## Reproduction

Build the preceding revision's compiler (`python tools/build_compiler.py`,
or use the cached compiler from `BuildCache.rewrite_compiler()`); then from
this revision run with its executable path:

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_soa.py
python tools/benchmark_rewrite_soa.py --cc clang --before-compiler /path/to/previous/compiler --scan-passes 0 --repeats 9 --json .build/soa-build.json
python tools/benchmark_rewrite_soa.py --cc clang --before-compiler /path/to/previous/compiler --scan-passes 8 --repeats 9 --json .build/soa-scan.json
```

The next investigation should target direct column writes and typed scalar
access overhead. Independent column ownership remains a separate ABI design
problem: grouped CoW still copies every column on a shared update.

## Validation and ordinary compiler impact

All 12 selected existing regression scripts passed, plus the extended SoA
suite (all six ownership policies, primitive fields including bool and enum,
negative indices, whole-row escape, multi-use, branch and mutation cases).
The new verified typed MIR driver rejects multiple definitions, multiple
observations, other-record projections, nonadjacent pairs and CFG barriers.
The SoA suite also exercises independent occupancy/loan checks and ARC
reconciliation, plus runtime column-copy misses and shared/unique consuming
reads. The field-specific fixture passes AddressSanitizer and
UndefinedBehaviorSanitizer together with ARC audit under combined reuse.
Ordinary bootstrap generation 2 reproduces the committed C. The
experimental ARC-audited compiler reproduces both its experimental C and
the ordinary bootstrap byte-for-byte.

Ordinary C is byte-identical under all six policies on the preceding
compiler source graph. The matched default-runtime Clang 17 `-O2` profiles
(`soa-column-default-clang17-O2.json`) give dense peak requested heap
22,089,264 -> 22,089,263 bytes and combined 24,299,589 -> 24,299,588 bytes.
The emitter adds 301 empty i64-array allocations and 947 string allocations
in each policy (1,248 fresh allocations in total; about 0.03% of dense
allocation calls); CoW and all growth counters are unchanged. Ordinary
compiler timing was not measured. No full-suite, GCC bootstrap, Windows,
MemorySanitizer or default-policy promotion is claimed.
