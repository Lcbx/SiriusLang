# Sirius — Language Design

## 1. Summary

Sirius is a functional, statically typed, compiled-first language with Python-like syntax and numpy-style array processing built into the core. Programs look imperative (`var`, loops, `xs[!i] = v`), but the semantics are pure: every value is independent, and mutation is a notation for producing a new value that the compiler turns into an in-place update when it can prove sole ownership.

The target is people who want Python-like ergonomics with predictable, compiled performance: simulations, games, signal and image processing, and numeric tools. There is no GPU target.

- **Immutable values:** records and arrays have value semantics, with copy-on-write (CoW) for efficient updates.
- **Local imperatives:** mutable bindings and conventional loops express sequential algorithms and local state.
- **Explicit state changes:** functions cannot mutate caller bindings through parameters. Stateful computations receive state and return updated state; the caller reassigns it.
- **Functional transformations:** pure array operations express independent computations, eligible for fusion, SIMD, and parallelization.
- **Static duck typing:** structural compatibility through compile-time specialization (monomorphization).
- **Acyclic memory:** no mutable shared objects or capturing closures; scope-based drop and reference-counted buffers, with no tracing GC.

## 2. Goals and Non-Goals

**Goals**

- Familiar to Python users, with a small core and a rich standard library.
- Pure value semantics: no aliasing surprises, easy parallelism, and replays and undo that are almost free.
- Array programming as a core feature: fusion, SIMD, and SoA layout provided by the compiler.
- Predictable performance, with tooling that shows where it is lost.
- Deterministic numerics: the same program gives the same results on every machine.
- A compiler small enough to understand and self-host, built on one typed MIR that serves native compilation and interpretation alike.

**Non-goals**

- GPU execution.
- General-purpose pointers or manual memory management. Native pointers appear only at the FFI boundary.
- Dynamic typing or runtime reflection. `Any` and runtime type introspection are therefore not part of the language (see Appendix A).
- Competing with Rust or C++ on systems programming.

## 3. Design Principles

1. **Semantics first, representation second.** Layout (SoA, inline versus boxed) and in-place mutation are optimizations that never change what a program means.
2. **Correct first, fast second.** Every program works without any optimization analysis. Analyses only remove costs.
3. **Lenient by default, strict on request.** A missed optimization is a warning, not an error, and can be promoted to an error where it matters.
4. **Small core.** If something can be written in the language itself, it lives in the standard library.
5. **Make costs visible.** Copies, gathers, and boxing are reported in diagnostics rather than hidden.
6. **Minimize overlapping constructs.** Functional operations transform collections; imperative control flow handles sequencing and local state. Higher-level utilities (`fold`, `scan`, `each`) are ordinary library code over simpler primitives.
7. **Keep state changes explicit.** Caller-visible changes are never hidden inside calls, which preserves clear data flow and room for parallel execution.

The result is one immutable value model, complementary functional and imperative constructs, and compiler optimizations that preserve observable semantics.

## 4. Syntax and Bindings

Lexical rules (settled, because they affect the lexer):

- Indentation-sensitive blocks, using **tabs only**. Spaces only separate tokens.
- **No colons and no block delimiters.** A newline ends a declaration or statement; a deeper indent opens a block.
- Newlines inside brackets are ignored, which gives line continuation for free.
- Comments start with `#`.
- Lambdas use the `fn` keyword: `fn(x) x + 1`.

| Keyword | Meaning |
| --- | --- |
| `let` | Immutable binding |
| `var` | Mutable binding |
| `pub` | Publish a constructor field |
| `export` | Expose a module definition |
| `recur` | Guaranteed tail recursion |

Other keywords used below: `def`, `rec`, `enum`, `match`, `fn`, `import`, `alias`, `if`/`elif`/`else`, `for`/`in`, `while`, `return`, `break`, `continue`, `del`, `and`/`or`/`not`. Provisional additions from Draft 0.1, not yet designed in detail: `with ... as` (arenas, 8.2) and the annotations `@layout`, `@fast`, and `@inplace`.

```sirius
let x = 10
var y = 20

if x > 5
	y += x

for i in 0..10
	y += i

while y > 20
	y -= 1
```

- Bindings have fixed static types.
- Function parameters and loop variables are immutable. To modify a parameter's value, copy it into a `var`; when the original is not used afterwards, the copy is a move (8.3).
- `for` and `while` execute sequentially and support `break`, `continue`, and side effects. `0..n` is half-open.
- `and`, `or`, and `not` short-circuit on scalar booleans.
- Numeric typing is strict, with explicit conversions (6.1).

A provisional example (details such as multi-line lambdas are not final):

```sirius
rec Particle(pos: Vec2[f32], vel: Vec2[f32], life: f32)

def step(ps: Array[Particle], dt: f32) -> Array[Particle]
	var next = ps
	next.pos += next.vel * dt
	next.life -= dt
	return next.filter(fn(p) p.life > 0.0)

var state = initial_state
state = step(state, dt)
```

The last line looks like it copies the whole world. In practice it is a pure function on paper and zero copies at run time, once the compiler proves `state` is not used afterwards.

## 5. Core Semantics

### 5.1 Mutable value semantics

- Every value is independent. There is no observable aliasing and no general reference type.
- `var` bindings, loops, and field or indexed assignment are allowed. They denote functional updates of a value nobody else can see.
- Passing a value to a function is semantically a copy. Whether it is physically a copy, a borrow, or a move is the compiler's choice and invisible to the program.
- Because everything is immutable in meaning, inline versus indirect storage and passing by hidden reference are layout and calling-convention choices.
- **CoW:** storage may be modified in place when exclusively owned and safe to overwrite; otherwise it is copied. Nested values support structural sharing.

```sirius
var point = {x = 10, y = 20}
let original = point

point.x += 5

# point.x == 15
# original.x == 10
```

### 5.2 Records, destructuring, and updates

Records are structural values written `{x = 10, y = 20}`. Field and checked indexed assignments require a mutable root binding.

Record updates use spreading. Operations run top to bottom and later fields override earlier ones:

```sirius
let updated = {
	point.*
	del y
	x = 30
	z = 40
}
```

Indexed assignment follows the same value semantics. Nested paths and compound assignments evaluate indices once and rebuild the modified value from the leaf to the root using CoW:

```sirius
var a = [1, 2, 3]
a[!1] = 10
```

**Destructuring.** A declaration can destructure named fields. The source is evaluated once; `.a` and `.b` select fields of that source, never positions:

```sirius
let {first = .a, second = .b} = value
```

**Proposed multiple assignment** mixes new bindings with reassignment of existing mutable bindings. In the pattern, a bare name reassigns an existing `var`, `let name` declares an immutable binding, and `var name` declares a mutable one. Names select same-named fields; `name = .field` selects a differently named field:

```sirius
var memo = Memo(expensive, Dict[i64, i64]())
{memo, let value} = memo.eval(42)

{let a, var b, c = .other} = result
```

The right-hand side is evaluated once and all fields are read before any target changes, so assignments take effect simultaneously. Targets must be distinct; missing fields, reassignment of immutable bindings, and type changes are compile-time errors. Unlisted fields are ignored. Destructuring is named, never positional, and nested patterns are initially excluded (tuples and positional unpacking are an open question, section 14).

### 5.3 Functions, constructors, and methods

Functions have two mutually exclusive modes.

**Evaluator** (`def`) explicitly returns a value:

```sirius
def add(a, b)
	return a + b
```

**Constructor** (`rec`) automatically publishes its parameters into an immutable structural record. An optional body adds computed fields or overrides parameters:

```sirius
rec Point(x, y)
	pub length = sqrt(x*x + y*y)
```

A parameter-only constructor needs no body: `rec Pair(x: i64, y: i64)`. `def` is reserved for evaluators; constructors must use `rec`.

- Fields must be initialized unconditionally. Branches may override existing fields, not introduce new ones.
- Constructors cannot return early or mix `pub` with `return expr`.
- `pub x` publishes a binding and freezes ordinary assignment; `pub x = expr` creates or overrides a published field (including an implicit `rec` field); `pub value.x` abbreviates `pub x = value.x`.
- Constructors do not capture enclosing local bindings, and unknown free names are rejected.
- Computed fields are stored like any other field, including as SoA columns (7.2).

**Methods** are ordinary functions whose first parameter is named `this`, invoked with dot syntax. `p.move(dx, dy)` statically resolves to `move(p, dx, dy)`, without virtual dispatch or receiver capture. Function-valued fields take precedence over extension methods.

```sirius
def move(this, dx, dy)
	return {
		this.*
		x = this.x + dx
		y = this.y + dy
	}

var p = Point(3.0, 4.0)
p = p.move(1.0, 2.0)
```

### 5.4 Control flow: guards, loops, and recursion

Conventional loops are the primary mechanism for sequential algorithms, aggregation, and effects:

```sirius
var total = 0
for x in values
	total += x
```

**Guards.** An expression guard requires a scalar `bool`. Execution continues when it is `true`; otherwise the `else` branch terminates the current path with `return`, `break`, or `continue`. The condition is evaluated once. A guard is a statement, not a boolean-valued expression; optional extraction (`let value = optional else return fallback`) is a separate, value-binding form.

```sirius
value >= 0 else return -1
found else continue
ready else break
```

**Recursion.** Ordinary recursion is supported. Direct self-tail recursion uses `recur`, guaranteed to lower to a loop:

```sirius
def factorial(n, acc = 1)
	if n <= 1
		return acc
	recur factorial(n - 1, acc * n)
```

`match` on unions is covered in 6.3.

### 5.5 Evaluation, lambdas, and callbacks

- Evaluation is strict (eager).
- Higher-order functions (`map`, `reduce`, `filter`, and similar) are compile-time constructs that inline. Passing a lambda never allocates a closure.
- Functions and lambdas are first-class values with concrete function types `Fn[parameters..., return]`, determined by parameter types, return type, and effect guarantees, not by implementation identity. Lambda parameter types are specialized from a contextual `Fn` type where one exists; otherwise annotate them.
- **Lambdas are noncapturing.** They cannot access surrounding local bindings, and `Fn` values are unowned function references, not closures. Module constants may be referenced; bound receivers are not implicit. Stateful transformations pass explicit context:

```sirius
import Std.Functional alias F

def main() -> i64
	let values = [1, 2]
	let ctx = {scale = 3, offset = 2}
	let result = F.map_with_context(values, ctx, fn(x, env) x * env.scale + env.offset)
	# result is [5, 8]
	return result[!0] + result[!1]
```

- **Escaping closures** (stored in a value or returned) are not part of v1. If added, they will be a separate, explicitly costed feature (section 14).

**Callback purity.** Callbacks to `map`, `filter`, `generate`, and similar may run in any order: sequentially, vectorized, fused, or in parallel. They must therefore be pure. Local variables and local mutation are permitted; inputs and explicit context are immutable; I/O and externally observable mutation are forbidden. Purity is to be checked transitively, including calls through function values. Panics are permitted; see 5.6 and 7.6 for how a failing element is reported.

### 5.6 Errors and fatal failures

- **Recoverable errors are ordinary returned values**, normally constructor-based `Result` unions (6.3). `match` must cover every alternative. There is no exception-unwinding mechanism.
- **`Optional[T]`** remains the form for simple absence. Status values or documented numeric sentinels avoid mandatory wrapping of routine operations.
- **IEEE-754 results are in-band:** `0.0 / 0.0` and negative `sqrt` give `NaN`; a nonzero finite value divided by zero gives infinity. No runtime error occurs.
- **Fatal traps** terminate the process instead of returning an error. Integer division or remainder by zero, the `i64` minimum divided by `-1`, failed `a[!i]` checks, invalid MIR, out-of-memory, and fatal assertions follow this policy. Process exit may discard live frames, so no cleanup is promised after a trap. Integer `+`, `-`, `*`, and negation wrap instead of trapping (6.1).

## 6. Type System

### 6.1 Scalar types

- Statically typed with local inference. Unannotated parameters make a function generic (6.4); annotations are expected at module boundaries for concrete functions.
- Primitives: `i8`..`i64`, `u8`..`u64`, `f32`, `f64`, `bool`, and `string` (section 9). Unconstrained integer literals default to `i64` and floating literals to `f64`.
- **Strict numeric typing:** no implicit promotion between numeric types. Literals may adopt a contextual type. Conversions are explicit: `f64(i64)` rounds to nearest, ties to even; `i64(f64)` truncates toward zero and traps on NaN, infinity, or values outside `[-2^63, 2^63)`.
- **Integer overflow wraps** (defined behavior, two's complement). This vectorizes cleanly and keeps results deterministic. `i64` `+`, `-`, `*`, and unary `-` wrap modulo 2^64.
- Signed `/` truncates toward zero and `%` has the dividend's sign. Both trap on a zero divisor or on the minimum value divided by `-1`. (Draft 0.1 specified `/` as float division; see section 14.)
- Bitwise `&`, `|`, `<<`, and `>>` operate on `i64`. They are distinct from `|` in type-union expressions and from elementwise `&`, `|`, `~` on boolean arrays.
- Floating-point arithmetic follows IEEE-754. FMA contraction is explicit, not automatic (7.6). Decimal-literal parsing in MIR does not yet guarantee correctly rounded, bit-identical values across native and interpreted execution; closing this gap is required for the determinism goal.
- `Vec2`, `Vec3`, `Vec4`, `Mat4`, and similar small vector types are ordinary records, not special SIMD registers (7.3).

### 6.2 Structural records

- Records are structural. A constructor's name does not affect the record's type: two records with identical field names and types are interchangeable. (Inside unions an alternative's name is kept; see 6.3.)
- Structurally identical records share a canonical type and deterministic layout, with fields **sorted lexicographically by name**, independent of source order. Record schemas are statically resolved.
- Generic type application on records (`Vec2[f32]`) is Draft 0.1 spelling; the current compiler expresses generic records through unannotated constructor parameters.

### 6.3 Unions, enums, and match

Sum types are unions of constructor result types. `let Result = Success | Failure` is a compile-time union alias, and `match` tests the runtime tag and binds the published fields:

```sirius
rec Success(value: i64)
rec Failure(code: i64)

let Result = Success | Failure

def unwrap(result: Result) -> i64
	match result
		Success(value)
			return value
		Failure(code)
			return -code
```

Patterns bind constructor parameters first, in declaration order; optional extra binders then select the remaining published fields in canonical (lexicographic) name order. A pattern may omit the extra binders but must name every constructor parameter. Tag-only patterns ignore the payload. `|` shares one body across alternatives, even with different payload shapes (`Error1 | Error2`). A parenthesized group applies one shared binding list, as in `(Error1 | Error2)(msg)`; its bindings must satisfy each constructor's arity and have identical static types, and each alternative extracts its fields before entering the shared body. Duplicates and exhaustiveness are checked across all tags in all branches, and a missing case is a compile-time error.

**Labeled alternatives.** In a union, the *name of an alternative* is kept alongside its structural payload type. `Meters(value: f64)` and `Feet(value: f64)` are the same record type outside a union, but `Meters | Feet` has two distinct alternatives. A union's identity is the **ordered sequence** of `(label, payload shape)` pairs: duplicate labels are invalid, and reordering defines a different union and renumbers its tags.

**Enums** are shorthand for unions of empty-record constructors, with tags assigned in declaration order (`Red = 0`, `Green = 1`, `Blue = 2`). No implicit integer conversion or ordering is defined:

```sirius
enum Color
	Red
	Green
	Blue
```

`UnionType.index(value_or_label) -> i64` returns the zero-based declaration-order index from a union value, a direct constructor call, or a label name (`Color.index(Green)`). Indices are discriminants, not permanent wire identifiers: inserting or reordering alternatives renumbers them. There is no separate `variant` declaration.

**Construction and injection**

- A record is implicitly injected when exactly one alternative has its structural type; with several same-shaped alternatives the label must be explicit.
- A direct constructor call keeps its label in a contextually typed `let`, `return`, typed array literal, typed function argument, or `append`/`insert` into `Array[Union]` or `Dict[Key, Union]`. Qualified constructors (`C.Red()`) use the defining constructor's label across re-exports; module qualification never changes type identity.
- Storing a record first erases its constructor name, so no label can be inferred from it later.
- `Length.Meters(data)` accepts any structurally compatible record and builds a new tagged value. It does not relabel an existing tagged union: destructure first.
- Implicit union coercions traverse records, homogeneous arrays, `Optional` payloads, and dictionary values (identical key types). Dictionary-key conversion and unrelated record layouts are unsupported.

In SoA arrays a union becomes a tag column plus per-variant columns (7.2). Nominal `newtype` wrappers, generic or recursive unions, nested patterns, and refutable bindings need separate design (section 14).

### 6.4 Generics and constraints

Types are inferred, and generic functions specialize for concrete argument types (monomorphization):

```sirius
def norm(p)
	return sqrt(p.x*p.x + p.y*p.y)
```

`norm` works with any compatible record containing `x` and `y`.

- Structural compatibility is checked at compile time. Specializations are cached by concrete type signature, and different record layouts receive separate specializations.
- Monomorphization keeps layouts transparent and enables SoA, at the cost of code size.
- Constraints are named capabilities such as `Eq`, `Hash`, `Ord`, `Num`, and `Format`. They give early, readable errors and are satisfied **structurally**, by the existence of the required operations, with no `impl` declarations (provisional; section 14). `Format` means a type has `str` (section 9).
- Optional annotations support recursion, interfaces, and numeric precision.
- There is no general row-polymorphic solver and no runtime structural lookup for static values.
- Not supported in v1: polymorphic recursion, existentials without boxing, and generic or recursive unions.
- Open: whether constraints can abstract over uniqueness or ownership (section 14).

### 6.5 Operators, equality, and hashing

Operators resolve statically to functions, including generic implementations:

```sirius
def __add__(a: {x: f32, y: f32}, b: {x: f32, y: f32})
	return {x = a.x + b.x, y = a.y + b.y}
```

- Arithmetic, comparison, indexing, and iteration support overloading. Ambiguous matches are compile-time errors. Imported overloads must be explicitly visible.
- Compiler-recognized primitives support optimized numerical lowering.
- **Equality:** `==` and `!=` compare values of the same static type. Scalars use their usual comparisons (`f64` follows IEEE-754: NaN is unequal to itself, and signed zeros are equal). Records compare fields recursively, optionals compare presence then payload, and tagged unions compare the active label then payload. Nested arrays in records or optionals compare by length and elements. Comparison has no ownership or identity effect.
- **Array equality:** `Array[T] == Array[T]` is deliberately rejected until elementwise semantics exist; `==` is not repurposed as a scalar-bool array comparison. Function values and dictionaries have no equality.
- **Dictionary keys:** `i64`, `bool`, `string`, `f64`, and records, optionals, and tagged unions whose payloads are recursively such keys. Arrays, dictionaries, and functions are not keys. Hashes depend on values and union tags, never identities, and are implementation details, not stable serialized values. Key equivalence differs deliberately from IEEE `==`: all NaNs are one key, and `-0.0` and `+0.0` are the same key, including inside composite keys.

### 6.6 Layout

- Fields are **stored inline by default**.
- A type that contains itself (a list, tree, or AST) has its back-edge **auto-boxed** by a deterministic rule. A diagnostic shows where boxing happened, and an annotation can override it.
- There is no user-facing `ref` or pointer. Sharing and identity use handles (6.7) and `Shared[T]` (8.5).
- Layout is an annotation separate from the type. The canonical lexicographic field order (6.2) defines type identity and the default layout; `@layout(aos)` fixes a C-compatible physical field order for FFI and I/O, and AoSoA chunks sized to the SIMD width are optional.

### 6.7 Handles instead of pointers

- Graphs, entity references, and other linked structures use **typed handles** (generational indices) into arrays or arenas, such as `Handle[Enemy]`.
- Handles compose with SoA and give stable identity under mutation and reordering. A stale handle (its slot was freed and reused) is detected by its generation counter.
- Opaque handles for external resources (files, native objects) are a separate, FFI-level mechanism.

### 6.8 Type descriptors (compiler-internal)

Every type has a canonical descriptor holding its kind, size, alignment, and identity; record field names, types, and offsets; array element type and rank; and type-specific memory-management operations. Structural type identity is semantic across modules and execution modes, never based on process-local descriptor addresses, and portable library interfaces preserve exported type information (`docs/MIR_MODULES_AND_FFI.md`). Descriptors are compiler and runtime data: ordinary values carry no runtime type ID, and no user-facing reflection or dynamic typing is exposed.

## 7. Arrays and Numerics

### 7.1 Arrays and indexing

- `Array[T]` is the core array type. It lives in the core rather than the library because layout, fusion, and SIMD need compiler cooperation. Numerical *operations* stay library-first: standard-library functions over arrays, with compiler intrinsics added only where profiling shows a kernel needs one.
- **Rank is part of the type; sizes are dynamic.** `Array[f32, 2]` is a 2-D array of any shape, and `Array[T]` is shorthand for rank 1. This catches most broadcasting errors at compile time. Static sizes for small fixed shapes are open (section 14).
- Arrays are reference-counted CoW buffers. Rank-1 arrays grow through `append` and `insert` on unique values.
- `xs[i]` is a projection that the compiler fuses with surrounding code.

```sirius
a[i]       # Statically proven in bounds
a[?i]      # Optional[T]; None if out of bounds
a[!i]      # Runtime-checked; panics if out of bounds
optional!  # Unbox Optional[T]; panics if absent
```

For `a[?i]` and `a[!i]`, negative indices count backward: `-1` is the final element, `-len(a)` the first, and anything smaller is out of bounds. Empty arrays have no valid indices. The same rule applies to checked CoW writes (`a[!i] = value`), including nested updates, and index arithmetic never overflows `i64`. Only straightforward static bounds checks are required.

```sirius
let value = a[?i] or 0
let value = a[?i] else return false
```

`or` on an `Optional` selects the fallback on absence, independent of truthiness. The fallback is checked against the expected type `T` and runs only when the optional is absent. Direct constructor calls keep their union label there, so `results.get(key) or Failure(404)` needs no explicit wrapper. Prefix `?` and `!` only modify indexing; postfix `!` unboxes any `Optional`.

Multi-index `a[i, j]` and partial indexing remain possible library extensions through overloading. Slice syntax is undecided (section 14).

### 7.2 SoA representation

- An array of records is stored as a **structure of arrays** by default. Each leaf field becomes a contiguous column.
- SoA is a representation, not a semantic. A gather into a real record happens only when an element escapes (stored, returned, or passed to a non-inlined function).
- **Column projection is first-class:** given `ps: Array[Particle]`, `ps.pos` is an `Array[Vec2[f32]]` and is a free view. This gives pandas-style ergonomics at no cost.
- Unions in arrays become a tag column plus per-variant columns, with an AoS fallback. Unions whose alternatives are all empty records (enums) reduce to a bare integer tag column.
- Arrays nested inside records need segment descriptors (NESL-style flattening), a known implementation cost.
- A slice becomes a tuple of views. Mutable slices need a uniqueness-aware `split` so they do not break in-place updates.
- Inserting or removing in the middle costs one move per column, with the same total bytes moved as AoS.

### 7.3 Two kinds of SIMD

- **Across elements** comes from SoA plus fused array operations. This is where most of the speedup comes from.
- **Within a value** applies to single `Vec4` or `Mat4` operations such as camera and transform math.
- A `Vec3` is not widened to a 4-lane register. Small vectors are plain records, and the array layer does the vectorizing.

### 7.4 Functional transformations and fusion

The minimal collection API is:

- `map`: pure elementwise transformation, preserving array shape.
- `filter`: pure selection, initially 1D, preserving relative element order.
- `generate`: pure construction from indices and a shape.

```sirius
# Illustrative; multidimensional generate is not implemented.
let doubled = map(values, fn(x) x * 2)
let positive = filter(values, fn(x) x > 0)
let grid = generate((100, 100), fn(i, j) i*i + j*j)
```

Callbacks follow the purity rules of 5.5. Results preserve the specified shape and ordering semantics regardless of execution order.

- Elementwise expressions such as `a * b + c` compile to a single loop with no temporaries. This is the main win over numpy.
- A per-element `if` inside a callback lowers to a masked `select`.
- `map`, `filter`, `reduce`, and comprehensions (if adopted, section 14) fuse across call boundaries when inlined. `where` evaluates its arguments eagerly.
- Fusion, scheduling, buffer reuse, and parallel execution are optimizations, not observable semantics.

### 7.5 Broadcasting and numerical operations

- Dimensions align from the right and must match or have size 1; scalars broadcast to compatible arrays.
- Rank mismatches are compile-time errors where rank is static. Remaining shape mismatches are reported explicitly: `Std.Numeric` returns `ShapeError` today, and whether a higher-level API uses checked results or panics is undecided.
- Matrix multiplication is a separate operation. Conditions require scalar booleans. `&`, `|`, and `~` operate elementwise on boolean arrays.
- Arithmetic operators on arrays are elementwise with broadcasting. Comparisons use named functions (`greater` and so on) until the array operator decision is made (6.5).
- `reshape` may share storage; transpose initially copies. Arbitrary strided views and advanced indexing are deferred.

| Category | Functions |
| --- | --- |
| Elementwise | `abs`, `sqrt`, `exp`, `log`, `sin`, `cos` |
| Selection | `where`, `minimum`, `maximum` |
| Reductions | `sum`, `mean`, `min`, `max`, `any`, `all` |
| Shape | `shape`, `reshape`, `transpose` |
| Construction | `zeros`, `ones`, `full`, `arange`, `generate` |

Functions accept compatible scalars or arrays. Reductions initially operate over all elements; axis-specific reductions come later. Their evaluation order is the fixed tree of 7.6.

### 7.6 Determinism

- Reductions (`sum`, `dot`, and similar) are defined as a **fixed-shape tree over a virtual lane width**, independent of hardware. The same program gives the same bits on SSE2, AVX2, and NEON. The same tree defines the semantics of parallel reductions, replacing a sequential left-to-right order.
- FMA contraction is explicit, not automatic.
- `@fast` opts a function or loop out of these guarantees.
- Hash tables use a fixed seed and iterate in insertion order.
- Decimal literals must parse to correctly rounded values in every execution mode (6.1).
- When several elements of a vectorized or parallel operation trap, which failure is reported is currently unspecified; a deterministic choice is an open decision (section 14).
- Result: lockstep netcode, replays, and reproducible tests are possible.

### 7.7 CPU targeting

Compile for a baseline ISA (SSE2 or NEON) and emit multi-versioned hot loops (for example an AVX2 variant) with runtime dispatch. SIMD uses GCC/Clang vector extensions, with intrinsics only where needed.

## 8. Memory Model

### 8.1 Strategy: lenient, with optional strictness

Array buffers are reference-counted with copy-on-write. Reference counts are non-atomic, and execution is initially single-threaded. Uniqueness analysis removes the count and the check wherever it can prove sole ownership. The count lives on whole buffers, not elements, so the runtime cost is low even when the analysis fails. Compiler-managed buffer reuse and private mutable buffers for building immutable values (such as string builders) use the same machinery.

### 8.2 Ownership of everything else

- Owned values use **scope-based deterministic drop**. There is no tracing GC. Cycles cannot form, because there are no mutable shared objects and no capturing closures.
- Frame and scratch **arenas** handle bulk lifetimes.
- Arena escape is prevented by rank-2 scoping: `with frame_arena as a` introduces a region that values cannot leave. No lifetime syntax is needed. (Syntax and escape rules are provisional, section 14.)
- The current compiler reference-counts all managed values, including records and union payloads (Appendix B); inline layout and drop are the target.

### 8.3 Parameter conventions

- Each function parameter is inferred to be **borrowed** (read only) or **consumed** (the callee may reuse its storage in place, so the caller gives it up). Parameters stay immutable in source (section 4); consumption is what lets `var local = param` be a move.
- The convention is stored in the module interface so separate compilation works (section 11).
- If escaping closures are ever added, closures that capture consumed values are call-once.

### 8.4 In-place diagnostics

Each mutation site falls into one of three classes:

| Class | Meaning | Default behavior |
| --- | --- | --- |
| Proven unique | Compiler proved sole ownership | Silent |
| Unproven | Runtime check retained: `if rc > 1 then copy` | Silent; shown under a verbose flag |
| Certain copy | The old value is used after the mutation | **Warning**, for types that can be large |

A certain-copy message names the cause and the cost, for example: *this copies 4 MB because `a` is used again on line 14*. Warnings are attributed to the **call site** so the user can fix them (drop the later use, or write `.copy()` on purpose).

Controls:

- A compiler flag sets the level to `allow`, `warn`, or `error`. The default is `warn`.
- The flag applies **per package**, like Rust lint caps. Dependencies are not forced to comply. The standard library is held to strict internally.
- `@inplace` on a function or loop overrides locally: any implicit copy inside it is a compile error.
- A debug-build **copy tracer** reports implicit copies above a size threshold, with counts and locations.

### 8.5 Shared data

- `Shared[T]` is the single opt-in form of shared ownership. It holds frozen, immutable data (assets, level geometry, lookup tables).
- It is reference-counted and readable from any thread, so its count is the one place atomic reference counting is needed.
- It is the only place reference counting is visible in the language. Cycles through it are impossible because the contents are frozen.

## 9. Strings

Strings are immutable, validated UTF-8 values with CoW storage; the type is `string`. Invalid data cannot exist as a `string`; raw bytes are a different type.

- **No `s[i]` returning a character.** The error message points users to `.chars()`.
- Slicing and `find` use byte offsets, checked at code point boundaries.
- `byte_at(i)` returns `Optional[i64]` holding the unsigned UTF-8 byte at zero-based index `i` (`None` when out of bounds). Byte-oriented operations are distinct from Unicode-aware ones.
- `.bytes()`, `.chars()`, and `.graphemes()` are iterators.
- Unicode tables (case folding, normalization, grapheme segmentation) live in separate modules, linked only when used. The compiler knows only about literals and interpolation.
- The library provides concatenation, comparison, searching, slicing, splitting, joining, replacement, and explicit formatting. A string builder is a unique array with append, backed by private mutable storage.

### String interpolation

`f"..."` and `f'...'` interpolate `${expr}`; ordinary strings stay literal. Expressions are arbitrary Sirius expressions, evaluated once from left to right. String results are inserted unchanged and all other results are converted with `str()`, so interpolation desugars to `str` calls. The result is an ordinary immutable string.

```sirius
let name = "Alice"
let numbers = [1, 2, 3]
let message = f"Hello ${name}; numbers: ${numbers}"
let literal = f"Braces: {x}; marker: \${name}"
```

`str()` is defined for every type, including scalars, records, arrays, dictionaries, optionals, and tagged unions. Composite values format recursively, with embedded strings quoted and escaped, whereas `str(string)` returns the string unchanged. Custom representations use ordinary functions returning strings, not inline format specifiers. Only `${` begins an interpolation; other braces and dollar signs are literal, and `\${` produces a literal `${`.

## 10. Standard Library

**Test for a small core:** `Dict` and `Set` must be writable in the language itself. That requires generics with monomorphization, constraints for `Hash` and `Eq`, a raw buffer intrinsic that the library wraps safely, and in-place mutation of unique values.

**Planned contents**

- Collections built on arrays: `Dict`, `Set`, `Deque`, `Heap`. Rank-1 `Array[T]` plays the role of Python's list. A `Dict` is a key column, a value column, and a `u32` index table, which is itself SoA. Iteration is insertion-ordered with a fixed hash seed; key rules are in 6.5.
- `Std.Functional`: `fold` and friends (`count_if`, `any`, `all`, `find_index`, `partition`, `enumerate`, `map_with_context`), written as ordinary functions over loops.
- `Std.Numeric` and math: matrices and vectors, quaternions, explicitly seeded deterministic random number generators, FFT, and linear algebra.
- `Std.Filesystem`, I/O, time, and threading. Filesystem failures are returned as `Result`-style unions (Appendix B).
- Handles and arenas (`Pool[T]`, `Handle[T]`).
- Optional string-related modules, linked only when used.

What is in the prelude (available without an import) is undecided.

## 11. Modules

```sirius
import Math.Stats alias Stats

export let DEFAULT_LIMIT = 100

export def process(data)
	return Stats.mean(data)
```

**Target module semantics (not yet fully implemented):**

- One module per source file, named from its path relative to a source root (`Math/Stats.sirius` is `Math.Stats`). Case-sensitive names must resolve unambiguously; optional `namespace` declarations are deferred.
- `import Math.Stats alias Stats` provides qualified access. Declarations are private by default; `export` makes them public, and `export Alias.member alias Name` re-exports a public member under a chosen name (omitting `alias Name` keeps the original name). Namespace-wide re-exports are deferred. There are no wildcard imports and no runtime module objects.
- Imports are initially acyclic and resolved independently of statement order. Structural records stay compatible across modules; generic specialization uses the defining declaration and canonical concrete types.
- Module-level `let` bindings are evaluated at **compile time**, potentially with side effects, and cause no runtime module initialization.

**Separate compilation.** The module interface must carry everything downstream code needs to compile against it: exported type and signature identities, **parameter conventions** (8.3), **layouts** (6.6), and, for generics, the bodies needed for specialization. Source imports and source-free portable `.smirg` HIR packages transport this information, with dependencies included in interface fingerprints. See `docs/MIR_MODULES_AND_FFI.md` for the complete module, library, specialization, and interoperability design, and `README.md` for what the compiler supports today.

## 12. Python Familiarity

What Python users will expect, and what Sirius provides:

- Lists (rank-1 `Array[T]`), dicts, sets, and strings as value types.
- f-strings, `for x in xs`, and named record destructuring. Comprehensions and tuple unpacking are promised by Draft 0.1 but have no Sirius syntax yet (section 14).
- A REPL and a fast debug backend. This matters more for adoption than any type system feature. The MIR interpreter (13.3) is the natural basis.
- Hot reload for game development, as a design constraint on the debug backend.

**Deliberate differences:** static types; `let`/`var` bindings and immutable parameters; tab-only indentation with no colons; `${expr}` interpolation instead of `{expr}`; `rec` constructors and structural records instead of classes; noncapturing lambdas; wrapping integers instead of bignums; no `s[i]` on strings; no aliasing.

## 13. Compiler and Implementation Plan

### 13.1 Pipeline

1. Lexer with INDENT and DEDENT tokens (tabs only).
2. Recursive-descent parser to an AST.
3. Name resolution and type checking (HIR), including constraint resolution.
4. Monomorphization, with specializations cached by concrete type signature.
5. Lowering to a **typed middle IR (MIR)** with explicit `dup` and `drop` operations.
6. MIR passes: SoA lowering, fusion, uniqueness analysis, auto-boxing.
7. C11 emitter, kept deliberately simple.

The middle IR is the key structural decision. Parsing is a small fraction of the work, and the hard parts all run on the IR.

### 13.2 Reference interpreter (oracle)

- The oracle is the simplest possible executor of the language. Value semantics makes the spec trivial: copy everything.
- Every optimization (in-place mutation, fusion, SoA) is differential-tested against it.
- The MIR interpreter running unoptimized MIR fills this role; a separate tree-walking interpreter is needed only if lowering itself needs independent checking. The interpreter doubles as the REPL.

### 13.3 MIR execution modes (design target)

Typed MIR shares Sirius value semantics across native C11 output, unrestricted compile-time interpretation, saved-MIR runtime interpretation, and eventual mixed native and interpreted calls. Compile-time effects (including I/O and FFI where the host supports them) are permitted, with no mandatory purity sandbox or execution budget; effectful compile-time code can make builds non-deterministic. The syntax and staging of explicit compile-time execution are unresolved.

Portable library metadata must expose exported type and signature identities and generic MIR for downstream specialization; compiled specializations may be registered through a native hook. Sirius native/interpreter ABI compatibility does **not** imply C FFI layout compatibility. See `docs/MIR_MODULES_AND_FFI.md` for artifacts, call adapters, host and target distinctions, and staging.

### 13.4 C backend requirements

| Concern | Setting |
| --- | --- |
| Signed overflow | `-fwrapv`, or emit unsigned arithmetic |
| Floating point | `-ffp-contract=off`, never `-ffast-math` |
| SIMD | GCC/Clang vector extensions, intrinsics only where needed |
| Diagnostics | Emit `#line` directives so C errors map back to source |
| Windows users | Bundle `zig cc` or clang (Zig's C toolchain is optional elsewhere) |

Later, consider Cranelift or an interpreter as a fast iteration backend, and LLVM for release builds.

### 13.5 Bootstrap and self-hosting

The compiler is self-hosted and targets C11. It was bootstrapped in Python and is now maintained from committed generated C:

1. Define a minimal language subset sufficient to implement a compiler.
2. Implement a small Python compiler for this subset.
3. Implement a Sirius compiler in that subset; compile it using Python and establish self-hosting.
4. Commit the generated C bootstrap sources and the minimal native runtime, so building does not require Python.
5. Extend the self-hosted compiler iteratively, regenerating bootstrap C as needed. The Python bootstrap is then frozen.

A fixed-point test guards each regeneration: the output of stage 2 must equal the output of stage 3.

The compiler-authoring subset covers scalars, strings, records, tagged unions, `Optional`, and basic generics; `let`, `var`, conditionals, loops, recursion, and basic `match`; named functions and noncapturing function values; dynamic 1D arrays and `Dict`; reference counting with basic CoW; and file I/O and diagnostics. It needs generic 1D arrays and dictionaries, practical string and byte APIs, and command-line and file I/O before Sirius can conveniently host its own lexer, parser, and symbol tables. These are bootstrap improvements, not a requirement to implement the full language first.

The risk of self-hosting is adding features the compiler wants but users do not. A compiler is a worst-case workload (large ASTs, symbol tables, interning) and would be written in a handle and arena style.

### 13.6 Milestones

1. **M0:** Lexer, parser, interpreter. The language is usable in a REPL.
2. **M1:** Type checker, monomorphization, C emitter with refcounted CoW everywhere (no analysis).
3. **M2:** Arrays, SoA layout, elementwise fusion, `-fwrapv` and determinism settings.
4. **M3:** Uniqueness analysis, parameter conventions, the copy flag, `@inplace`, copy tracer.
5. **M4:** Standard library (`Dict`, `Set`, `string`), handles, arenas.
6. **M5:** Benchmarks and dogfooding: n-body, a particle simulation, a small raycaster.
7. **M6:** Self-hosting, with the generated C committed as the seed and the fixed-point check in place.

**Relationship to the current compiler.** `LANGUAGE_DESIGN.md` records a compiler that is already self-hosted, with committed bootstrap C and a typed MIR with interpreter and C emission. M0, M1, and the self-hosting part of M6 are therefore largely behind it, while rank-in-type arrays, SoA, and fusion (M2) and the ownership diagnostics of M3 are ahead. Treat the milestones as the roadmap for the target semantics rather than a from-scratch build order, and confirm per-milestone status against `README.md` and `ROADMAP.md`.

## 14. Open Decisions

These remain **unresolved**, not implied guarantees. IDs (D1 to D33) are stable references. Items from Draft 0.1 that the merge closed are listed in Appendix A.2.

**Language semantics**

- **D1 Slices.** Neither source defines slice syntax. What is the form of the uniqueness-aware `split`, and are mutable slices in v1?
- **D2 Closures.** Escaping closures are out of v1; what would their cost model be, and how do they interact with consumed captures? Separately: may a lambda passed directly to an inlined higher-order function capture locals (free under inlining) while stored `Fn` values stay noncapturing?
- **D3 Uniqueness polymorphism.** Must generic functions be generic over borrowed versus consumed, or is inference enough?
- **D4 Error propagation.** Result unions and traps are settled (5.6). Is there propagation sugar for `Result` beyond `else return`, and which failure is reported when several elements of a parallel operation trap?
- **D5 Concurrency.** Explicit threads and tasks, structured concurrency (`spawn`, `sync`, channels, cancellation), atomic RC for `Shared[T]`, and an M:N scheduler.
- **D6 Comprehensions and tuples.** Draft 0.1 promises both; Sirius has neither, in line with the minimal-constructs principle. Options: comprehension sugar over `map`, `filter`, and `generate`; positional destructuring versus named-record destructuring only.
- **D7 Integer division.** Draft 0.1 says `/` is float division; Sirius implements truncating `/` on `i64` with strict typing. The Sirius behavior stands until decided (6.1). Decide how float and truncating division are spelled.
- **D8 Multiple assignment.** Proposed in 5.2, not yet accepted.

**Types and layout**

- **D9 Auto-boxing rule.** Exactly which edge of a recursive type is boxed, and how is it overridden?
- **D10 Constraints.** Structural satisfaction is provisional (6.4). Associated types? How much inference? Can users override `str` and hashing?
- **D11 Static array shapes.** Are sizes ever part of the type beyond small fixed shapes? Rank as a value parameter (`Array[T, N]`) needs value-parameter support that does not exist yet.
- **D12 Sum types in SoA.** Tag plus per-variant columns, or AoS fallback, and what is the threshold?
- **D13 Nested arrays in records.** Is segment-descriptor flattening in v1, or do those fields fall back to AoS?
- **D14 Unions and patterns.** Nominal `newtype` wrappers (construction, conversion, export visibility), generic or recursive unions, nested patterns, refutable bindings, and unifying `Optional[T]` with unions.
- **D15 Array equality.** Elementwise `Array[bool]` versus a separately named aggregate operation (6.5).

**Numerics**

- **D16 Virtual lane width** for reduction trees (8 or 16 likely): performance on narrow CPUs versus determinism.
- **D17 `@fast` scope.** Per function, per loop, or per package? Which guarantees does it drop?
- **D18 Numeric edge cases.** Checked and saturating integer variants (operators or methods), and floating-point edge behavior.

**Memory and diagnostics**

- **D19 Default of `warn`.** Does a certain copy of any array warn, or only above a size threshold, and how is the threshold set?
- **D20 Handles.** Generation counter width, and behavior on a stale handle (error, panic, or option).
- **D21 Arena API.** Syntax of `with ... as a` and the exact escape rules.

**Strings and library**

- **D22 Strings.** Confirm validated UTF-8, byte-offset slicing, which Unicode modules ship, and the `byte_at` return type now that `u8` exists.
- **D23 Dict hashing.** Choice of hash function and the fixed-seed policy for any user-defined hashing.
- **D24 Prelude contents.** What is available without an import?

**Syntax**

- **D25 Multi-line lambda bodies.** (`fn(x) x + 1` itself is settled.)
- **D26 Generic syntax.** `Name[Args]` appears in expression position (`Dict[i64, i64]()`) and collides with indexing: parse as indexing and reinterpret during name resolution, or choose different syntax. Also the spelling of generic record types and value parameters.
- **D27 Tab handling edge cases.** Mixed indentation, blank lines, comments, and continuation beyond brackets.
- **D28 Compile-time execution.** Syntax and staging, and visibility of imported operator overloads.

**Implementation and tooling**

- **D29 MIR design.** How SoA columns and `dup`/`drop` are represented; portable MIR formats and registration and dispatch ABIs (`docs/MIR_MODULES_AND_FFI.md`).
- **D30 Backends.** When and whether to add a second backend (Cranelift, LLVM) beyond C.
- **D31 Separate compilation.** Exact interface format for carrying parameter conventions and layouts.
- **D32 Packages and build tooling.** Build system, dependency format, and how per-package lint settings are declared.
- **D33 FFI.** C interop and the `@layout(aos)` rules for passing records across the boundary.

## 15. Future Improvements

Long-term possibilities, **not an implementation priority order**. Active priorities are tracked in `ROADMAP.md`.

**High priority**

- Parallel transformations, and fusion and SIMD lowering beyond the core plan (M2).
- Advanced functional-but-in-place (FBIP) reuse, and ARC and ownership optimization.
- More precise purity and effect analysis.
- Structured concurrency, atomic RC for shared allocations, and an M:N scheduler (D5).
- Advanced pattern matching and richer algebraic data types beyond labeled variants.

**Medium priority**

- Strided views, advanced indexing, axis-specific reductions, and richer linear algebra.
- Serialization and metadata built on compiler descriptors (runtime reflection stays a non-goal).
- Advanced Unicode operations and advanced static bounds analysis.
- Mutual tail recursion and code deduplication.
- Direct LLVM backend if beneficial.

**Low priority / potentially unnecessary**

- Full row-polymorphic constraint solver.
- Conditional constructor fields.
- General automatic tail-call optimization.
- Runtime native code generation or JIT (runtime MIR specialization and interpretation are part of the execution design).
- Mutable shared objects and general exception unwinding.
- Generalized NumPy ufunc dispatch and user-level SIMD intrinsics.
- Generalized unions beyond constructor-labeled record alternatives.
- Escaping closures (D2).

**Language influences:** Python (syntax), NumPy (arrays), Codon (compiled numerics), Roc (immutable values and CoW), Koka (FBIP and ARC), Futhark (functional arrays), NESL (segmented array flattening), Rust (per-package lint levels), Zig (compiler implementation and C toolchain). GPU kernel compilation is a non-goal.

## Appendix A: Merge Log

**Rules used.** Syntax and surface forms come from `LANGUAGE_DESIGN.md`. Semantics, the memory model, and the implementation plan come from Draft 0.1. Where the Draft left a question open, the Sirius decision fills it. Where the two sources conflicted on substance, the Draft wins unless noted below. Remove this appendix once the merged design is accepted.

### A.1 Conflicts and resolutions

| Topic | Draft 0.1 | LANGUAGE\_DESIGN.md | Merged result |
| --- | --- | --- | --- |
| Product types | `struct` | `rec` constructors, structural records | `rec`; structural identity (6.2) |
| Sum types | `enum` with payloads | Tagged union aliases, `enum`, `match` | Sirius forms; Draft semantics (tag columns in SoA) |
| String type | `Str`, `Format` trait | `string`, `str()` | `string`; interpolation desugars to `str()`; `Format` means has `str` |
| List type | `List` built on arrays | Growable rank-1 `Array[T]` | No `List`; `Array[T]` plays that role |
| Parameters | Mutable local copies (leaning) | Immutable | Immutable; copy into `var` (4, 8.3) |
| `let` / `var` | Open: maybe one kind | Both | Both |
| Function annotations | Required at boundaries | Optional; unannotated means generic | Unannotated means generic; concrete module-boundary functions are annotated (6.1) |
| Integer `/` | Float division | Truncating, strict typing | Sirius behavior kept provisionally (D7) |
| Numeric promotion | Open (mixed precision) | None; explicit conversions | None; explicit conversions |
| Arrays | Core type, rank in type | Library-first rank 1, `NDArray` later | Type in core with rank (Draft); operations library-first (Sirius); `Std.Numeric.Matrix` is the staging path |
| Reduction order | Fixed tree over virtual lanes | Sequential order preserved | Fixed tree (7.6); sequential reductions change when it lands |
| Reflection | Non-goal | `Any`, `dtype`, universal descriptors | `Any` and `dtype` dropped; descriptors compiler-internal (6.8) |
| Closures | Escaping closures a costed feature | Never; noncapturing lambdas | Noncapturing in v1; escaping closures deferred (D2) |
| Errors | Open (results or exceptions) | Result unions, traps, no exceptions | Sirius policy (5.6) |
| Memory | Scope-based drop; RC on buffers | ARC on all managed values | Draft is the target; current ARC in Appendix B |
| Pointers | Non-goal | FFI pointer access | Pointers only at the FFI boundary |
| Milestones | Build from scratch; self-hosting last | Already self-hosted | Kept as roadmap with a status note (13.6) |
| Name | TBD | Sirius | Sirius |

### A.2 Draft 0.1 open decisions closed by this merge

- Parameter mutability, `let` versus `var`, error handling, mixed precision, lambda form (`fn(x) x + 1`), pattern matching for unions and records, and the name.
- Module system: Sirius module semantics adopted, with the requirement that the interface carries conventions and layouts (11).
- Partly closed: integer semantics (wrapping and traps specified; D18 remains), strings (D22), Dict hashing (D23), and generic syntax (D26).

## Appendix B: Current Compiler Notes

Implementation status carried over from `LANGUAGE_DESIGN.md`. These describe the current compiler, not the language target, and will change; `README.md` is authoritative.

**Constructors and modules**

- Unconditional `pub` statements evaluate in source order, so later publications can refer to and override earlier fields. A final `if`/`elif`/`else` may override existing fields with the same type; branches cannot introduce fields or contain other statements.
- Exported constructors with annotated parameters may publish computed fields and conditionally override existing ones; their final record shape is part of the module interface.
- Source imports and source-free `.smirg` packages transport constructor bodies for HIR-checked inline construction, including re-exports. The portable subset resolves defining-module constants and direct or transitive local helper calls hygienically, copying them into private, owner-qualified bindings before HIR analysis; the same dependencies enter interface fingerprints.
- Supported today: typed concrete function imports, structural record signatures, exported constructor bodies and compile-time constants, source-available cross-module generic specialization with explicit concrete return annotations, and source-independent generic specialization from `.smirg` HIR packages (not generic executable MIR libraries). Concrete non-generic functions still require compiled libraries or source.

**Operators**

- Implemented overload subset: same-name `def` overloads with fully annotated, distinct parameter signatures. Direct calls resolve exact matches; first-class overloads need a contextual `Fn` type; concrete module exports use stable `_O` type-signature mangling. Generic, `extern`, and constructor overloads are unsupported.

**Unions**

- Source-level aliases, constructor-to-union injection in annotated bindings, call arguments, and returns, and exhaustive `match` run through both C and MIR interpretation. A managed wrapper stores the stable alternative tag and an owned record payload, with ordinary ARC copies and returns; direct extraction checks the tag before borrowing.
- Unions whose alternatives are all empty records use an unowned `i64` tag, stored in the ordinary 8-byte field slots of arrays and dictionaries on 64-bit targets. Other unions keep the managed wrapper, so arrays can mix payload sizes with each payload allocated separately. Constructing an enum alternative still allocates a temporary empty record.
- MIR uses explicit declaration-order tags for labeled construction and checked extraction; the verifier, interpreter, and C emitter preserve them. Unlabeled MIR union descriptors remain for internal and serialized uses.
- `export let Result = Success | Failure` publishes an alias in the typed interface; importers use `Types.Result` in annotations and `Types.Success(value)` in `match`. Named re-exports preserve identity. `.smirg` packages expose constructors, aliases, and constants alongside generic functions.
- Contextually typed array literals accept mixed variants; otherwise literals stay homogeneous. Typed `.append` and `.insert` inject compatible values. Contextual injection in every nested expression form is incomplete.

**Filesystem**

- `Std.Filesystem` provides `ReadResult`, `WriteResult`, `ListResult`, `WalkResult`, and `PathKindResult` wrappers over `FilesystemFailure(operation, path, kind, code)`. Builtins keep a thread-local error snapshot: `kind` distinguishes not found, permission denied, not a directory, is a directory, invalid path, and other I/O failure, and `code` keeps the native errno or Win32 value. Success clears both. `filesystem_error_kind()` and `filesystem_error_code()` must be read before the next filesystem call.
- `path_kind(path)` returns `1` regular, `2` directory, `3` other (including symbolic links), or `0` metadata error. `walk_files_result` reports enumeration and per-entry metadata failures and does not follow symlinks; it is not an atomic snapshot of a changing filesystem. The older `Optional` and `bool` forms remain.

**Numerics**

- `Std.Numeric` offers `Matrix(rows, cols, data)` over a flat row-major `Array[f64]`, with shape-checked `make`, `reshape`, `transpose`, `matmul`, and singleton-axis broadcasting `add`, all returning tagged results. `reshape` reuses CoW storage; arithmetic and transpose allocate; zero-sized axes work. Generic element types, static rank, and compiler-recognized kernels are future work.
- `i64` bitwise `&`, `|`, `<<`, and `>>` are supported.

**Functions and callback inference**

- `Fn[parameters..., return]` values support indirect calls, named functions, and expression-bodied noncapturing lambdas. Qualified imports, named re-exports, and `.smirg` generic declarations support contextual specialization, though some cross-module lambda arguments still need annotations. No captures and no transitive purity checking exist yet.
- `Std.Functional` has a generic `fold` that infers the accumulator type; `count_if`, `any`, `all`, and `find_index` specialize on input types; `map`, `filter`, and `generate` return generically typed arrays (including empty ones, via `empty_array_like`); `partition` makes stable matched and unmatched groups with one predicate call per element; `enumerate` returns generic indexed records through `map_indexed`.
- Callback inference is conservative. Unannotated lambdas and named generic callbacks get parameter types from concrete arguments and from how the callee uses them (elements, indices, accumulators), in bounded multi-stage chains seeded by an independently typed argument. Inference follows callbacks through local generic forwarding, local aliases, nested record-field paths, straight-line assignments, branch and loop joins, and exhaustive `match` arms, and invalidates overwritten aliases. A record literal passed to a generic can supply callback fields. Callback requirements found in separate branches must agree.
- When no unique signature can be found, an explicit `Fn` binding is required. Diagnostics distinguish conflicting signatures (first mismatching parameter type or arity, with defining-body call lines), recursive forwarding without a type seed, and underdetermined callbacks; imported generics name the defining module. These traces are not a full source-aware constraint explanation.
