# Requested backing-allocation bytes

Run from the repository root:

```sh
python tools/benchmark_rewrite_memory.py --cc clang --json .build/memory.json
python tools/benchmark_rewrite_memory.py --cc gcc --cases compiler scratch array_shared dict_shared --json .build/memory-gcc.json
```

The runner builds the committed seed, checks the dense fixed point, and
compares both dense and reused output requests from dense compiler hosts
with the ordinary and pooled string ABIs. The eight smaller workloads use
ordinary ownership policy, at 1,024 and 16,384 iterations. It runs each
profile twice, checks the expected C hash or arithmetic checksum, requires
identical reports, checks conservation of bytes, and reconciles event counts
with the existing ownership profile. It does not time the instrumented code.


The counters measure requested backing sizes at runtime allocation hooks,
not allocator rounding, fragmentation, malloc metadata, process RSS or
stack usage. For realloc, the old requested size is replaced by the new
requested size; possible allocator-internal overlap or copying is not
measured. Fresh rehash allocations do include simultaneous old/new tables.
Peak reserved, peak used, and peak slack are independently sampled; only
`used_at_peak_reserved` corresponds to the first occurrence of the maximum
reserved size. Empty generic array placeholders occupy real requested bytes
but have zero logical capacity. Dictionary slot occupancy includes the whole
bucket, not just its key/value payload; separately allocated aligned entries
are counted in `dict_entry`.

Cumulative volume versus peak distinguishes churn from simultaneous storage
pressure, not the lifetime of individual allocations. No per-object age
histogram, region reservation, new RSS, or uninstrumented timing measurements
are part of this report. Windows filesystem scratch, libc and ARC ledger
allocations are not backing allocations and are excluded. Audit builds may
have larger managed headers, so compare like with like. All accounting is
single-threaded like the existing diagnostic counters.


## Additional investigations

- `benchmark_rewrite_array_sites.py`: attribute generic array payload growth and peak to constructor lineages.
- `benchmark_rewrite_empty_arrays.py`: compare lazy generic payload and i64 sentinel independently.
- `benchmark_rewrite_mir_lifetimes.py`, `profile_rewrite_heap_peak.py`, `profile_rewrite_clone_sites.py`, `profile_rewrite_emission.py`: isolate compiler lifetime, cloning and emission costs.
- `benchmark_prepared_declarations.py`: compare semantic inference, specialization and source-graph lifetimes on matched compiler hosts. For the latter, use `--ordinary-modules 32 --ordinary-functions 64` with both profiled hosts (`--profile-reference` and `--profile-compiler`), built with `SIRIUS_MEMORY_PROFILE` and `SIRIUS_OWNERSHIP_PROFILE`. Check generated C and native results; report peak requested bytes separately from RSS. See [specialization](../../docs/generics.md).
- `profile_result_retries.py`: temporary worklist probe for repeated prefix/prepass visits and resumption. Run on a preserved fixture using the matching host/source revision, separately from timing or allocation profiling.
- `benchmark_rewrite_flow_capacity.py`: historical generated-C experiment; requires revision-specific function and slot coordinates.

Scratch churn and retained peak are distinct; shared accumulation is dominated by CoW copies. Reopen allocation experiments only when new attribution shows a substantial cost.
