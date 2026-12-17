# Sirius

Sirius is an experimental, statically typed, functional-first programming language with Python-like syntax, structural types and immutable value semantics. Local mutable bindings and loops express sequential algorithms without mutating other values. The longer-term focus is array-oriented numerical computing with predictable ownership and efficient native code.

The compiler is **self-hosted in Sirius** and emits C11. Module-level `inline C` blocks and typed scalar `extern C def` declarations provide [trusted pure native interop](docs/LANGUAGE_SUBSET.md#native-c-interop). It builds from a committed C seed without the original compiler. The current native subset includes strict scalar `f64` arithmetic and is sufficient to build the compiler itself; the full language design, including general MIR interpretation and compile-time execution, is not implemented yet. A partial reference MIR interpreter handles scalars, strings, enums, optionals, tagged unions and recursively nested ordinary arrays, records and dictionaries for differential testing.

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

On Windows with MinGW GCC in `PATH`, the equivalent PowerShell commands are:

```powershell
python tools/build_compiler.py --cc gcc
.\sirius.exe examples/fibonacci.sirius output.c
gcc -std=c11 -I runtime output.c runtime/sirius_rewrite_runtime.c -lm -lshell32 -o program.exe
.\program.exe
```

The prior Windows build and example were checked with MinGW GCC; the new UTF-8 argument handling still needs native Windows regression validation. The runtime reads the Windows wide command line and converts argument values to UTF-8, independently of the active code page. Windows linkage needs `shell32` for command-line parsing; Python build tools add it automatically. Set `--cc clang`, `--cc gcc` or `CC` to select the C toolchain for Python tools.

For source modules, `import Util alias U` resolves `Util.sirius` in the supplied source root. The entry is a module name, not a filename:

```sh
./sirius --check-modules src main
./sirius --compile-modules src main output.c
```

The second command compiles the compiler's own source graph. The single-file CLI does not resolve imports.

For supported single-file programs, the reference MIR interpreter can execute verified unoptimized MIR directly:

```sh
./sirius --interpret examples/fibonacci.sirius
```

This path supports `i64`, `bool`, `f64`, strings, enums, optionals, tagged unions, and recursively nested ordinary arrays, records and dictionaries. It handles checked and optional indexing, collection updates, dictionary iteration, field-path updates, tagged matching and payload extraction, scalar optional formatting, structural equality, copying and snapshots alongside control flow and calls. Function values, FFI and native blocks remain unsupported. It is a partial correctness oracle, **not** yet compile-time evaluation, a general interpreter, or a replacement for the native backend. See [the implementation details](docs/LANGUAGE_IMPLEMENTATION.md#partial-reference-mir-interpreter).

## Current language support

| Area | Implemented today |
| --- | --- |
| Scalars | `i64`, `f64`, `bool`, `string`; wrapping integer and strict binary64 arithmetic (including explicit `fma`), byte-oriented strings and interpolation |
| Values | Structural records, enums, labeled unions, managed `Optional[T]`, structural aggregate equality with restrictions |
| Collections | Rank-one arrays, recursive nesting, dictionaries with `i64`/`string` keys, checked and optional indexing, CoW updates |
| Control flow | Local `let`/`var`, conditionals, loops, guards, exhaustive `match`, grouped patterns |
| Functions and modules | Direct calls, recursion, acyclic source imports, exports and bounded structural/named generic specialization in linked modules |
| Memory | Inline aggregates, reference-counted strings and collection buffers, inferred borrowing and consuming parameters, last-use transfers |
| Execution | Native C11 generation, self-hosting, typed MIR verification and a partial reference MIR interpreter |

Rank-one numerical arrays support scalar and singleton broadcasting, bounded expression fusion and guarded buffer reuse. Explicit `SoA[Record]` has independently counted columns and zero-copy projections; ordinary `Array` remains row-oriented. `Dict` is unordered; `OrderedDict` is not implemented.

Linked modules support named generics and blind structural specialization. Contextually specialized noncapturing `Fn` values enable ordinary generic array transformations in [`Std.Functional`](stdlib/Std/Functional.sirius); `map_intrinsic` remains a broadcasting reference. The library uses an explicit source root.

Important gaps include general MIR interpretation and compile-time execution, multidimensional arrays, unconstrained generic function references, generic records and Unicode semantics. See the [implemented subset](docs/LANGUAGE_SUBSET.md) for syntax and exact limitations.

## Repository map

| Path | Purpose |
| --- | --- |
| [`src/`](src/) | Active compiler written in Sirius; entry point `main.sirius` |
| [`bootstrap/`](bootstrap/) | Committed, independently reproducible C compiler seed |
| [`runtime/`](runtime/) | C11 runtime and ABI shared by the compiler and emitted programs |
| [`tests/`](tests/) | Native execution, invalid-program, ownership and bootstrap regression suites; Sirius drivers in `tests/drivers/` |
| [`tools/`](tools/) | Python build, test, bootstrap and profiling utilities |
| [`benchmarks/`](benchmarks) | Workloads and [benchmark protocols](benchmarks/README.md) |
| [`examples/`](examples/) | Six verified examples plus older programs awaiting porting; see the [example index](examples/README.md) |
| [`stdlib/`](stdlib/) | `Std.Functional` and historical modules awaiting porting |
| [`docs/`](docs/) | Current implementation and tooling references |

Compiler pipeline: `lexer.sirius` → `parser.sirius` → `semantic.sirius` → `lower.sirius` → `mir_pipeline.sirius` → `emit_c.sirius` → C11. A separate `mir_interpret.sirius` executor uses verified unoptimized MIR. `modules.sirius` loads source graphs; specialization, type checking and ownership analysis occur before emission. See [language implementation](docs/LANGUAGE_IMPLEMENTATION.md) for the actual IR and ownership pipeline. Generated programs link the same runtime as the compiler.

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

Auditing checks reference credits and leaks on normal process exit. Optional sampled ownership-graph scans reconcile ARC credits with actual heap edges and owning physical frame roots at function or prepared MIR instruction boundaries. An opt-in `--loan-audit` emission mode additionally checks logical borrowed-reference provenance, physical slot generations, lexical exits and direct-call origin tokens. A separate `--slot-audit` dense reference and static checker verify logical occupancy and ordered operands in ordinary reused C without using the allocator’s intervals. `--escape-report` adds reporting-only backing-allocation exposure and cycle metadata for [escape benchmark protocol](benchmarks/escape/README.md). The experimental `--static-literals` emission mode pools immutable literal strings using a separate opt-in ABI; see [static literals benchmark protocol](benchmarks/static_literals/README.md). For compiler overrides, audit intervals, alternate ownership modes and benchmarks, see [build, test and audit tooling](docs/TOOLING.md) and [runtime contracts](runtime/README.md).

## Documentation

| Document | What to read it for |
| --- | --- |
| [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) | Intended language semantics, goals and open decisions |
| [Implemented language subset](docs/LANGUAGE_SUBSET.md) | Current behavior, examples and implementation limits |
| [Language implementation](docs/LANGUAGE_IMPLEMENTATION.md) | Typed IR, ownership passes, borrowing, verification, physical layouts and implementation proposals |
| [Build, test and audit tooling](docs/TOOLING.md) | CLI, compiler selection, bootstrap, auditing and profiling |
| [Runtime contracts](runtime/README.md) | C ABI, ownership transfers and audit instrumentation |
| [TODO.md](TODO.md) | Active development priorities |
| [AGENTS.md](AGENTS.md) | Contributor and implementation directives |
| [Specialization](docs/generics.md) | Concrete body checking, result inference and module lifetimes |
| [Benchmarks](benchmarks/README.md) | Reproducible measurement procedures |

The design document is authoritative for intended semantics. The implementation and tests establish current behavior. Historical compiler documentation, examples and library sources should be used selectively as porting references, not as evidence of implemented features.
