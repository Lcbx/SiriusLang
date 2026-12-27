# Sirius

Sirius is an experimental, statically typed, functional-first language for array-oriented computing. It combines Python-like syntax with structural types and independent values. The self-hosted compiler builds from a committed C seed and emits C11.

```sirius
def main() -> i64
	var values = [10, 20]
	let snapshot = values
	values[!0] = 30
	print(snapshot[!0]) # 10
	return 0
```

Blocks use tabs without trailing colons. `var` permits local updates. Copy-on-write preserves prior array and dictionary values.

## Quick start

With Python 3.10+ and GCC or Clang, run from the repository root.

```sh
python tools/build_compiler.py
./sirius examples/fibonacci.sirius fibonacci.c
cc -std=c11 -ffp-contract=off -I runtime fibonacci.c runtime/sirius_rewrite_runtime.c -lm -o fibonacci
./fibonacci
```

On Windows use `.\sirius.exe`, MinGW GCC and `-lshell32` when linking. The [language guide](docs/LANGUAGE_GUIDE.md) has the full Windows commands and examples of collections, matching and modules.

The compiler supports rank-one arrays, explicit column-oriented `SoA`, dictionaries, structural records, enums, tagged unions, typed callbacks and static specialization in linked modules. It also provides a partial MIR interpreter. See the [implemented subset](docs/LANGUAGE_SUBSET.md) for precise support and limits.

## Documentation

| Document | Scope |
| --- | --- |
| [Language guide](docs/LANGUAGE_GUIDE.md) | Learn by running small programs |
| [Implemented subset](docs/LANGUAGE_SUBSET.md) | Current language rules and limits |
| [Language design](docs/LANGUAGE_DESIGN.md) | Intended semantics and decisions |
| [Language implementation](docs/LANGUAGE_IMPLEMENTATION.md) | Compiler pipeline, specialization, MIR and ownership |
| [Tooling](docs/TOOLING.md) and [testing](docs/TESTING.md) | Build, audit and regression commands |
| [Examples](examples/README.md) and [standard library](stdlib/README.md) | Programs and library APIs |
| [Runtime](runtime/README.md) and [benchmarks](benchmarks/README.md) | C ABI and reproducible measurements |
| [Priorities](TODO.md) and [project directives](AGENTS.md) | Backlog and contributor rules |

The compiler lives in [src/](src/), the C seed in [bootstrap/](bootstrap/) and regression suites in [tests/](tests/). Build and audit utilities live in [tools/](tools/); measurement runners and protocols live in [benchmarks/](benchmarks/README.md). Run `python tools/test_all.py` from the repository root.
