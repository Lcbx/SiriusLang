# Requested backing-allocation bytes

```sh
python tools/benchmark_rewrite_memory.py --cc clang --json .build/memory.json
python tools/benchmark_rewrite_memory.py --cc gcc --cases compiler scratch array_shared dict_shared --json .build/memory-gcc.json
```

The runner checks the dense fixed point, then compares dense and reused output requests with ordinary and pooled string ABIs. It validates C hashes or checksums, requires repeatable profiles and reconciles event counts with the ownership ledger.

Counters measure requested bytes, excluding allocator metadata, fragmentation, RSS, stack and ARC bookkeeping. Realloc replaces the old request size, while separate rehash allocations can overlap. Reserved, used and slack peaks are sampled independently. `used_at_peak_reserved` is measured at the first reserved maximum. Generic empty placeholders occupy real bytes with zero logical capacity. Dictionary occupancy counts buckets and separate entry allocations. Compare equivalent audit settings and distinguish cumulative allocation volume from simultaneous storage.

## Specialization and inference

```sh
python tools/benchmark_prepared_declarations.py --reference OLD --compiler NEW --ordinary-functions 512 --json .build/results.json
```

Use `--annotated-results` as a no-inference control, `--forwarding` for chains, or `--ordinary-modules 32 --ordinary-functions 64` for namespace lifetimes. Add `--profile-reference` and `--profile-compiler` with matched memory/ownership-profile hosts for backing bytes. Use `--infer-result` without `--ordinary-functions` for blind generic inference.

For retries use `--dependency-fanout 32 --ordinary-functions 16 --body-steps 128` and optionally `--dependencies-first` as a separate fixture. Compare generated C across hosts on the same fixture. Save sources with `--fixture-dir .build/fanout` and run `python tools/profile_result_retries.py --compiler NEW --json .build/retries.json .build/fanout Main`. Supply `--source` for a matching compiler revision. The temporary probe checks emitted C and counts prefix/prepass visits independently of timing. [Specialization implementation](../../docs/LANGUAGE_IMPLEMENTATION.md#specialization-and-result-inference)

## Other runners

- `benchmark_rewrite_array_sites.py` attributes generic payload growth and peak to constructor lineages.
- `benchmark_rewrite_empty_arrays.py` compares lazy generic payload and the i64 sentinel independently.
- `benchmark_rewrite_mir_lifetimes.py`, `profile_rewrite_heap_peak.py`, `profile_rewrite_clone_sites.py` and `profile_rewrite_emission.py` isolate lifetime, clone and emitter costs.
- `benchmark_rewrite_flow_capacity.py` needs historical function and slot coordinates.
