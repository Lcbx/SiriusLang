# Sirius

Sirius is an experimental, statically typed, compiled-first, functional-first
language with Python-like syntax and numerical arrays in the core. It combines
independent values, structural types and compile-time specialization with
ordinary imperative loops and explicit local state changes.

**The compiler is undergoing a rewrite.** The authoritative language design is
[rewrite/LANGUAGE_DESIGN.md](rewrite/LANGUAGE_DESIGN.md). The original compiler
remains the working bootstrap for the new compiler; its features and design
choices are not automatically requirements for the rewrite.

## Language direction

- Immutable value semantics: `var` permits local reassignment and nested updates,
  not shared mutation. Functions receive values and return updated state explicitly.
- Structural records, constructor-labeled unions, exhaustive matching, generics
  and noncapturing functions. Type descriptors are compiler-internal; no dynamic
  `Any` or user-facing runtime reflection.
- Core arrays with static rank and dynamic shape, default structure-of-arrays
  (SoA) for records, pure transformations, fusion, SIMD and eventual parallelism.
  Numerical operations are library-first; deterministic results are the default.
- Inline values and scope-based drop, reference-counted CoW buffers, inferred
  borrowed/consumed conventions, and diagnostics for implicit copies. No tracing GC,
  general-purpose pointers, mutable shared objects or GPU target.

These are **design targets**, not a claim that the rewrite implements all of them.
See the [open decisions](rewrite/LANGUAGE_DESIGN.md#14-open-decisions) for
provisional features and unresolved syntax.

## A small program

This example uses the existing rewrite subset. Indentation is tabs, and block
headers have no trailing colons.

```sirius
rec Point(x: i64, y: i64)

def move(p: Point, dx: i64) -> Point
	var next = p
	next.x += dx
	return next

def main() -> i64
	let original = [Point(1, 2), Point(3, 4)]
	var changed = original
	changed[!0] = move(changed[!0], 10)
	print(original[!0].x)  # 1
	print(changed[!0].x)   # 11
	return 0
```

The array update preserves the earlier snapshot. The compiler may reuse storage
only when ownership permits it; this does not change the result of the program.

## Compiler status

The active compiler in `rewrite/src/` is written in Sirius. It currently uses a
flat typed IR and emits native C11 using its own runtime in `rewrite/runtime/`. The implemented
subset includes `i64`, `bool`, strings, structural records, rank-1 arrays (including
nested arrays), dictionaries, managed optionals, labeled unions, enums, exhaustive
matching, local control flow, direct function calls, source imports and bounded
generic specialization through the module linker.

The rewrite now emits a byte-identical C fixed point for its full source graph
at the default Linux 8 MiB stack limit. The immediate goal remains an
independent committed C bootstrap, including full regression, cross-platform
stack and audited compiler validation. Ranked arrays, SoA, numerical fusion, deterministic numerical
reductions, inferred consumption, copy diagnostics and a MIR interpreter are
longer-term work. The rewrite is not yet a replacement for the original compiler.
See the [rewrite README](rewrite/README.md) for precise limitations and the
[self-compilation plan](rewrite/TODO.md) for current priorities.

The intended pipeline is AST → typed HIR → specialization → typed MIR → C11,
with MIR also supporting reference interpretation, compile-time execution and
saved-MIR execution. The original compiler already has a MIR interpreter;
the rewrite does not. No compatibility with old serialized artifacts is promised.

## Develop the rewrite

Requires Python 3.10+ for build/test orchestration and a C11 compiler (Clang or
GCC). Compiler logic is Sirius, not Python. From the repository root:

```sh
python tools/test_all.py --group rewrite
python rewrite/tests/test_rewrite_compiler.py
```

The test harness builds the rewrite using the original compiler and runs native
programs emitted by it. Seed-built drivers link the original runtime; rewrite-emitted
C links only the rewrite runtime. To build just the rewrite executable with the same
content-addressed helper, run from the repository root:

```sh
python -c "import sys; sys.path.insert(0, 'tools'); from build_support import BuildCache, require_cc; from rewrite_paths import ENTRY, MODULES; print(BuildCache(require_cc()).native_driver('restart-compiler', ENTRY, extra_modules=MODULES))"
```

Use the printed executable path in place of `rewrite` in these examples:

```sh
rewrite input.sirius output.c
rewrite --check-modules source-root Entry
rewrite --compile-modules source-root Entry output.c
cc -std=c11 -I rewrite/runtime output.c rewrite/runtime/sirius_rewrite_runtime.c -lm -o program
```

On Windows use the appropriate executable names and linker flags; the Python
build helpers handle platform-specific flags. `--check-modules` loads and parses
the module graph; it is not a full semantic compilation check.

## Original compiler (bootstrap and reference)

The original self-hosted compiler lives in `src/`, with its committed generated
C seed at `bootstrap/compiler.c`. It remains usable independently of the rewrite:

```sh
python tools/build_compiler.py
./sirius examples/game_of_life.sirius game_of_life.c
cc -std=c11 -I runtime game_of_life.c runtime/sirius_runtime.c -lm -o game_of_life
./game_of_life
```

The seed can also be compiled directly with a C11 compiler. The original MIR
runner is built with `python tools/build_mir_runner.py`. Its regression and seed
checks include `python tools/test_all.py --group smoke`,
`python tools/test_all.py --group modules`, and
`python tools/generate_bootstrap.py --check`.

Do not regenerate the original bootstrap for documentation or rewrite-only
changes. Existing `.smir`, `.smirl` and `.smirg` formats are experimental and
not stable cross-version ABIs.

## Documentation

| Active rewrite documents | Purpose |
| --- | --- |
| [Language design](rewrite/LANGUAGE_DESIGN.md) | Authoritative intended semantics and open decisions |
| [Rewrite README](rewrite/README.md) | Implemented subset, CLI and regression coverage |
| [TODO](rewrite/TODO.md) | Self-compilation milestones and subsequent design work |
| [Reusable code](rewrite/reusable.md) | Selective reuse from the original compiler |
| [AGENTS.md](AGENTS.md) | Development directives |

| Original compiler references | Purpose |
| --- | --- |
| [Feature inventory](rewrite/FEATURES.md) | Original compiler capabilities |
| [Original language design](LANGUAGE_DESIGN.md) | Historical design, superseded by the rewrite specification |
| [Original roadmap](ROADMAP.md) | Historical compiler priorities, not the active rewrite backlog |
| [Usage](docs/USAGE.md), [modules](docs/MODULES.md) | Original CLI, libraries and artifacts |
| [Examples](examples/README.md) | Programs for the original compiler; not all compile with the rewrite |
| [Development](docs/DEVELOPMENT.md), [tests](tests/README.md) | Original build, tests and bootstrap tooling |
| [Technical documentation](docs/README.md) | Original IR, ownership, runtime and interpreter references |
