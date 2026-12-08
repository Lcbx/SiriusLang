# Sirius

Sirius is an experimental, statically typed, functional-first programming language with Python-like syntax, structural types and immutable value semantics. Local mutable bindings and loops express sequential algorithms without mutating other values. The longer-term focus is array-oriented numerical computing with predictable ownership and efficient native code.

The compiler is **self-hosted in Sirius** and emits C11. Module-level `inline C` blocks and typed scalar `extern C def` declarations provide [trusted pure native interop](docs/LANGUAGE_SUBSET.md#native-c-interop). It builds from a committed C seed without the original compiler. The current native subset includes strict scalar `f64` arithmetic and is sufficient to build the compiler itself; the full language design, including numerical transformations and MIR interpretation, is not implemented yet.

## A small example

```sirius
rec State(values: Array[i64])

def main() -> i64
	var state = State([10, 20])
	let snapshot = state
	state.values[!0] = 30
	print(snapshot.values[!0]) # 10
	print(state.values[!0])    # 30
	return 0
```

Blocks use tabs and no trailing colon. `let` prevents reassignment; `var` permits local updates. Arrays and dictionaries use copy-on-write storage, so updating `state` preserves `snapshot`. Records are inline values, not reference-counted objects.

## Build and run

Requirements: Python 3.10 or newer and a C11 compiler (Clang or GCC). Python is used for build and test orchestration, not compiler implementation.

From the repository root, on a POSIX shell:

```sh
python tools/build_compiler.py
./sirius examples/fibonacci.sirius output.c
cc -std=c11 -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -o program
./program
```

The Sirius executable is `sirius.exe` on Windows; use the corresponding executable names and shell syntax. Current Windows validation is outstanding. Set `--cc clang`, `--cc gcc` or `CC` to select the C toolchain for Python tools.

For source modules, `import Util alias U` resolves `Util.sirius` in the supplied source root. The entry is a module name, not a filename:

```sh
./sirius --check-modules src main
./sirius --compile-modules src main output.c
```

The second command compiles the compiler's own source graph. The single-file CLI does not resolve imports.

## Current language support

| Area | Implemented today |
| --- | --- |
| Scalars | `i64`, `f64`, `bool`, `string`; wrapping integer and strict binary64 arithmetic (including explicit `fma`), byte-oriented strings and interpolation |
| Values | Structural records, enums, labeled unions, managed `Optional[T]`, structural aggregate equality with restrictions |
| Collections | Rank-one arrays, recursive nesting, dictionaries with `i64`/`string` keys, checked and optional indexing, CoW updates |
| Control flow | Local `let`/`var`, conditionals, loops, guards, exhaustive `match`, grouped patterns |
| Functions and modules | Direct calls, recursion, acyclic source imports, exports and bounded structural/named generic specialization in linked modules |
| Memory | Inline aggregates, reference-counted strings and collection buffers, inferred borrowing and consuming parameters, last-use transfers |
| Execution | Native C11 generation, self-hosting and typed MIR verification |

Rank-one `Array[i64]` arithmetic supports `+`, `-`, `*`, `/`, `%`, unary `-`, scalar and singleton broadcasting. Rank-one `Array[f64]` supports the same broadcasting with `+`, `-`, `*`, `/` and unary `-` (no `%`), with strict binary64 semantics. `fma(a, b, c)` is explicitly single-rounding, including array/scalar broadcasting. Named scalar `map_intrinsic(f, a, ...)` also supports mixed numeric/boolean signatures and scalar C externals with the same rank-one broadcasting; it currently produces a fresh result. SoA column projections use the same operations. Bounded straight-line integer and floating-array expressions can fuse into one result loop, including eligible single-basic-block regions in larger functions. When an owned, unique, full-length input is nonaliased, fused execution can reuse its backing buffer instead of allocating a result; eligible integer self-transformations of SoA columns also support consuming writeback.

Noncapturing named functions are first-class values for concrete scalar signatures (`Fn[i64, i64]`, for example). Known callback identities specialize to direct calls, with runtime dispatch as a fallback. The provisional ordinary Sirius module [`Std.FunctionalCore`](stdlib/Std/FunctionalCore.sirius) provides ordinary generic `map(values, callback)`, `map_same` and `map_append`. `map[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]` constructs its own typed result, including for empty inputs. Named parameters are inferred from argument types; unannotated structural specialization remains available. Ordinary and generic functions with omitted results now infer from the same concrete body checker, with signature caching and recursive-cycle diagnostics. The former built-in `map` is renamed `map_intrinsic` as a broadcasting/performance reference; `map` is no longer reserved. Checked reads and unique-buffer writes of ordinary trivial cells now use general inline helpers, substantially reducing per-cell overhead without dropping checks. `Array[T].with_capacity(n)` reserves storage for an empty typed ordinary array, including managed elements, without exposing uninitialized cells. Appending a trivial cell into a unique ordinary buffer with spare capacity now uses a checked inline path; growth and CoW keep their original runtime path.

Important gaps: defined floating reduction order, fusion and reuse across mapped callbacks, C strings and aggregate FFI, floating division fusion, consuming floating SoA column wrappers, managed callback signatures, generic function references and general generics, multidimensional broadcasting and general cross-block kernel planning, complete Unicode semantics, library-based dictionaries, and the MIR interpreter. `Dict` is an unordered mapping with content equality; iteration currently follows hash slots and has no ordering guarantee. A distinct `OrderedDict` is deferred and not implemented. Explicit `SoA[Record]` supports independently counted ordinary columns, including managed and composite field types, with `rows.field[!i]` for cell reads and writes on mutable roots, and visible row gather/scatter operations. Standalone `rows.field` returns a zero-copy ordinary array value with independent CoW. Whole-column assignment shares or transfers a matching array after checking equal lengths. Shared column writes detach only the selected column; row operations still touch all columns. Record-valued columns remain ordinary arrays; nested SoA must be explicit. Explicit SoA uses inline ordinary array columns and needs no special runtime flag; ordinary `Array` remains row-oriented. The historical automatic-layout experiment still requires `-DSIRIUS_EXPERIMENTAL_SOA`. See [runtime details](runtime/README.md#experimental-soa). See [implemented language subset](docs/LANGUAGE_SUBSET.md) for syntax, precise restrictions and divergences from the design.

## Repository map

| Path | Purpose |
| --- | --- |
| [`src/`](src/) | Active compiler written in Sirius; entry point `main.sirius` |
| [`bootstrap/`](bootstrap/) | Committed, independently reproducible C compiler seed |
| [`runtime/`](runtime/) | C11 runtime and ABI shared by the compiler and emitted programs |
| [`tests/`](tests/) | Native execution, invalid-program, ownership and bootstrap regression suites; Sirius drivers in `tests/drivers/` |
| [`tools/`](tools/) | Python build, test, bootstrap and profiling utilities |
| [`benchmarks/`](benchmarks/) | Lexer, frame-size and ownership workloads and measurements |
| [`examples/`](examples/) | Six verified examples plus older programs awaiting porting; see the [example index](examples/README.md) |
| [`stdlib/`](stdlib/) | Historical `Std` modules awaiting porting; **not a supported library** |
| [`docs/`](docs/) | Implementation references and historical documentation |

Compiler pipeline: `lexer.sirius` → `parser.sirius` → `semantic.sirius` → `lower.sirius` / `ir.sirius` → `emit_c.sirius` → C11. `modules.sirius` loads source graphs; specialization, type checking and ownership analysis occur before emission. See [compiler internals](docs/COMPILER_INTERNALS.md) for the actual IR and ownership pipeline. Generated programs link the same runtime as the compiler.

## Development and verification

```sh
python tools/test_all.py                       # All regression scripts
python tools/test_all.py --match '*ownership*' # Selected scripts
python tools/generate_bootstrap.py --check      # Independent fixed point
python tools/generate_bootstrap.py              # Regenerate after source changes
```

For compiler-process ARC auditing:

```sh
python tools/test_all.py --audit-compiler
python tools/generate_bootstrap.py --audit-compiler --check
```

Auditing checks reference credits and leaks on normal process exit. Optional sampled ownership-graph scans reconcile ARC credits with actual heap edges and owning physical frame roots at function or prepared MIR instruction boundaries. An opt-in `--loan-audit` emission mode additionally checks logical borrowed-reference provenance, physical slot generations, lexical exits and direct-call origin tokens. A separate `--slot-audit` dense reference and static checker verify logical occupancy and ordered operands in ordinary reused C without using the allocator’s intervals. `--escape-report` adds reporting-only backing-allocation exposure and cycle metadata for [site measurements](benchmarks/escape/README.md). The experimental `--static-literals` emission mode pools immutable literal strings using a separate opt-in ABI; see [allocation and timing measurements](benchmarks/static_literals/README.md). For compiler overrides, audit intervals, alternate ownership modes and benchmarks, see [build, test and audit tooling](docs/TOOLING.md) and [runtime contracts](runtime/README.md).

## Documentation

| Document | What to read it for |
| --- | --- |
| [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) | Intended language semantics, goals and open decisions |
| [Implemented language subset](docs/LANGUAGE_SUBSET.md) | Current behavior, examples and implementation limits |
| [Language implementation](docs/LANGUAGE_IMPLEMENTATION.md) | Typed IR, ownership passes, borrowing, verification, physical layouts and implementation proposals |
| [Build, test and audit tooling](docs/TOOLING.md) | CLI, compiler selection, bootstrap, auditing and profiling |
| [Runtime contracts](runtime/README.md) | C ABI, ownership transfers and audit instrumentation |
| [TODO.md](TODO.md) | Development priorities and evidence for remaining work |
| [AGENTS.md](AGENTS.md) | Contributor and implementation directives |
| Historical documentation (pre-removal revisions) | Original compiler feature inventory and reuse notes; not current specifications |

The design document is authoritative for intended semantics. The implementation and tests establish current behavior. Historical compiler documentation, examples and library sources should be used selectively as porting references, not as evidence of implemented features.
