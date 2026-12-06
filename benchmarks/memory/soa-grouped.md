# Experimental grouped primitive-column SoA

The new compiler option `--experimental-soa` selects flat nonempty record
arrays of `i64`, `bool`, and enum fields. Ordinary AoS remains the default.
The C emitter supplies a static layout descriptor derived from `offsetof`
and `sizeof`. The runtime flag `SIRIUS_EXPERIMENTAL_SOA` adds a layout pointer
to the opaque generic array header; NULL selects the unchanged generic AoS
operations. Eligible arrays contain no managed row children. The grouped
representation retains a single ARC credit per array handle; it is not the
independently counted column representation proposed in the design. This
choice confines the first experiment to the existing call ABI, physical
slots and root scanners. Columns use byte-addressed memcpy and have no
addressable row; checked/optional reads, equality and rewraps gather values.
The ordinary runtime has no new header field or branch when the flag is off.
The experimental runtime's growth repacks columns from last to first after
reallocating, while CoW copies each column to a new group at exact length.

## Matched workload

Linux x86-64, Clang 17 `-O2`. Each case builds 262,144 records, keeps a
snapshot, updates one record, and scans one field eight times in each of
the two arrays. All outputs match the arithmetic checksum. Both variants
perform one CoW clone of 262,144 elements. Profiles reconcile allocation
counts and requested bytes with zero live backing bytes at exit. Raw counters
and seven alternating timing repeats of uninstrumented executables are in
`soa-grouped-clang17-O2.json`.

| Record fields | AoS peak bytes | SoA peak bytes | AoS median ms | SoA median ms |
|---|---:|---:|---:|---:|
| bool, i64, bool | 12,583,024 | 5,243,008 | 20.05 | 68.54 |
| i64, i64, i64 | 12,583,024 | 12,583,040 | 20.59 | 66.11 |

The padded row has a 24-byte C stride and a 10-byte packed column footprint
on this target. Its peak requested heap falls by 58.3%; the word-only row
has the same 24-byte footprint in both layouts and the group header adds
8 bytes per live array. This is padding removal, not fewer logical copies.
The generic gather/scatter loops and column repacking make the tested SoA
workloads about 3.4x and 3.2x slower, respectively. Timing includes process
startup and combines construction, mutation, and scans; it is not isolated
kernel throughput. No performance-policy promotion is justified. The
prototype remains an explicitly requested differential representation so
future field-level lowering has a correct baseline; optimize direct
single-field access before reconsidering the runtime cost. Independently
counted columns and aligned typed views require additional design work.

The ordinary generated C is byte-identical across all six ownership policies
on the unchanged preceding source graph. The default compiler's peak
requested bytes are effectively unchanged (dense 21,996,183 -> 21,996,182;
all policies differ by one byte). See `soa-default-clang17-O2.json`. The
experimental compiler itself contains 20 `s_array_make_soa` sites and, linked
with ARC audit, reproduces both its experimental C and the committed ordinary
bootstrap byte-for-byte. The committed ordinary bootstrap reaches generation
2 and is independently checked by the existing bootstrap regression.

## Validation and reproduction

18 selected existing regression scripts passed, plus the new differential
SoA suite (six modes, padded fields, enums, repeated growth, empty snapshots,
negative indexing/misses, nested arrays, dictionaries, managed fallback,
union rewraps, equality and three bounds traps). Independent occupancy and
loan instrumentation checks pass for dense/reuse and combined/reuse, with
MIR ARC reconciliation at each instruction. A direct runtime probe tests
shared and unique consuming reads, missing reads, consuming replacement,
release_moved and explicit row-pointer rejection with and without lazy empty
payloads. The new primary fixture also passes combined-reuse with Clang AddressSanitizer
and UndefinedBehaviorSanitizer together with ARC audit. No full-suite, GCC
bootstrap, Windows, MSan, SIMD, column projection,
managed column or separate-column ARC implementation is claimed.

```sh
python tools/generate_bootstrap.py --cc clang --check
CC=clang python tests/test_rewrite_soa.py
python tools/benchmark_rewrite_soa.py --cc clang --repeats 7 --json .build/soa.json
python tools/benchmark_rewrite_mir_lifetimes.py --cc clang --before ../before/bootstrap/compiler.c --after bootstrap/compiler.c --source ../before/src --policy dense --policy reuse --policy conservative --policy scope --policy combined --policy combined-reuse --repeats 0 --json .build/soa-default.json
```

For experimental self-hosting, use an ordinary compiler to emit
`--experimental-soa --compile-modules src main .build/soa-compiler.c`, link it
with the runtime using `-DSIRIUS_EXPERIMENTAL_SOA -DSIRIUS_ARC_AUDIT`, then
emit the same graph with and without the experimental flag and compare C.
