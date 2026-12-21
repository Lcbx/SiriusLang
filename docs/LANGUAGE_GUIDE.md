# Sirius language guide

This guide uses the current compiler. See the [implemented subset](LANGUAGE_SUBSET.md) for precise rules and limits.

## Run a program

Build the compiler from the repository root with Python 3.10+ and a C11 toolchain.

```sh
python tools/build_compiler.py
```

Save this as `sum.sirius`. Indent blocks with tabs and omit trailing colons. A `#` starts a comment.

```sirius
def sum_to(limit: i64) -> i64
	var total = 0
	for i in 0..limit
		total += i
	return total

def main() -> i64
	let result = sum_to(5)
	print(f"sum = ${result}")
	return 0
```

`main` returns the process exit status. The range `0..5` visits 0 through 4, so this prints `sum = 10`. `let` creates an immutable binding, `var` permits local updates, and parameters and loop variables are immutable. Use `if`, `elif`, `else` and `while` for branching and loops.

```sh
./sirius sum.sirius sum.c
cc -std=c11 -ffp-contract=off -I runtime sum.c runtime/sirius_rewrite_runtime.c -lm -o sum
./sum
```

With MinGW GCC on Windows, run the following in PowerShell.

```powershell
.\sirius.exe sum.sirius sum.c
gcc -std=c11 -ffp-contract=off -I runtime sum.c runtime/sirius_rewrite_runtime.c -lm -lshell32 -o sum.exe
.\sum.exe
```

For supported programs, `./sirius --interpret sum.sirius` runs verified MIR directly. Use `.\sirius.exe --interpret sum.sirius` on Windows. [Interpreter limits](LANGUAGE_SUBSET.md#reference-mir-interpretation)

## Work with values

Records have named fields. Two record types are compatible when their field names and types match. Constructors take fields in declaration order. Use `{name = value, scores = [10, 20]}` for a structural record literal.

```sirius
rec Player(name: string, scores: Array[i64])

def main() -> i64
	var player = Player("Ada", [10, 20])
	let saved = player
	player.scores[!-1] += 5
	let missing = player.scores[?8] or 0
	print(saved.scores[!-1])  # 20
	print(player.scores[!-1]) # 25
	print(missing)            # 0
	return 0
```

Updates to a mutable binding preserve earlier values, including nested fields and collections. Arrays and dictionaries share storage until an update needs a private copy.

- Use `[!index]` for checked array access, with negative indices counting from the end. `[?index]` returns an optional. For an empty array, use `Array[i64]()` or `let values: Array[i64] = []`. To append, assign the result back, as in `values = values.append(3)`.
- Construct a dictionary with `Dict[string, i64]()`. Use `counts = counts.insert("Ada", 1)` to update it and `counts[?"Ada"] or 0` to read with a default. Iteration visits keys in unspecified order.
- `i64?(42)` and `i64?()` construct present and absent `Optional[i64]` values. `value or fallback` evaluates the fallback only on absence. `value!` traps on absence. Use `let payload = value else return 1` to leave a function early.
- Ordinary numerical arrays support operations such as `values * 2 + 1`. Operands must have the same numeric element type. Scalars and length-one arrays broadcast. [Array shapes and explicit SoA](LANGUAGE_SUBSET.md#arrays-and-dictionaries)

## Model alternatives

Use an `enum` for labels alone, or join record constructors with `|` to give each alternative a payload. Match arms cover every alternative. Positional binders follow the constructor's field order.

```sirius
rec Number(value: i64)
rec Word(text: string)
let Item = Number | Word

def describe(item: Item) -> string
	match item
		Number(n)
			return f"number ${n}"
		Word(text)
			return text

def main() -> i64
	let item: Item = Number(7)
	print(describe(item)) # number 7
	return 0
```

The `Item` annotation gives `Number(7)` its union context. You can also write `Item.Number(Number(7))`. [Enums and patterns](LANGUAGE_SUBSET.md#enums-unions-matching-and-equality)

## Split code into modules

Create these files under a directory called `demo`. `import Util alias U` resolves `demo/Util.sirius`. `export` exposes the declaration to the importer.

`demo/Util.sirius`

```sirius
export def first[T](values: Array[T]) -> T
	return values[!0]
```

`demo/Main.sirius`

```sirius
import Util alias U

def twice(value: i64) -> i64
	return value * 2

def main() -> i64
	let transform: Fn[i64, i64] = twice
	print(transform(U.first([7, 8]))) # 14
	print(U.first[string](["Ada"]))   # Ada
	return 0
```

```sh
./sirius --check-modules demo Main
./sirius --compile-modules demo Main demo.c
```

Pass the module name `Main` and link `demo.c` as shown above. The compiler specializes `first` with `i64` inferred from the array and with `string` supplied explicitly. Generic functions require module compilation, even when they live in one file.

`Fn[i64, i64]` describes a function taking and returning an `i64`. Pass a pure named function by writing its name without parentheses. For sequential `map`, `filter` and `fold`, copy `stdlib/Std/Functional.sirius` to `demo/Std/Functional.sirius` and add `import Std.Functional alias F`. [Library reference](../stdlib/README.md)

## Arguments and I/O

Use `def main(args: Array[string]) -> i64` for command-line arguments. The first user argument is at index 1. `read_text(path)` returns `Optional[string]` and `write_text(path, text)` reports success as a `bool`. Use `print` for stdout and `eprint` for stderr. Strings use byte offsets for indexing and slicing. [I/O reference](LANGUAGE_SUBSET.md#program-arguments-and-file-io)

See the [example programs](../examples/README.md) for complete algorithms.
