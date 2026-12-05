# Sirius — Language Design

## 1. Summary

Sirius is a functional, statically typed, compiled-first language with Python-like syntax and numpy-style array processing built into the core. Programs look imperative (`var`, loops, `xs[!i] = v`), but the semantics are pure: every value is independent, and mutation is a notation for producing a new value that the compiler turns into an in-place update when it can prove sole ownership.

The target is people who want Python-like ergonomics with predictable, compiled performance: simulations, games, signal and image processing, and numeric tools. There is no GPU target.

- **Immutable values:** records and arrays have value semantics, with copy-on-write (CoW) for efficient updates.
- **Local imperatives:** mutable bindings and conventional loops express sequential algorithms and local state.
- **Explicit state changes:** functions cannot mutate caller bindings through parameters. Stateful computations receive state and return updated state; the caller reassigns it.
- **Functional transformations:** pure array operations express independent computations, eligible for fusion, SIMD, and parallelization.
- **Static duck typing:** structural compatibility through compile-time specialization (monomorphization).
- **Acyclic memory:** no mutable shared objects or escaping closures; scope-based drop and reference-counted buffers, with no tracing GC.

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

## 4. Syntax and Bindings

Lexical rules (settled, because they affect the lexer):

- Indentation-sensitive blocks, using **tabs only**. Spaces only separate tokens.
- **No colons and no block delimiters.** A newline ends a declaration or statement; a deeper indent opens a block.
- Newlines inside brackets are ignored, which gives line continuation for free.
- Comments start with `#`.
- Lambdas use the `fn` keyword: `fn(x) x + 1`.

Edge cases (proposed, D27): blank lines and comment-only lines never affect indentation; a space in a line's leading indentation is an error, not a warning; continuation happens only inside brackets (no trailing-operator or backslash continuation); a tab inside a line is ordinary whitespace; end of file closes all open blocks; CRLF is normalized to LF before lexing.

| Keyword | Meaning |
| --- | --- |
| `let` | Immutable binding |
| `var` | Mutable binding |
| `pub` | Publish a constructor field |
| `export` | Expose a module definition |
| `recur` | Guaranteed tail recursion |

Other keywords used below: `def`, `rec`, `enum`, `match`, `fn`, `import`, `alias`, `if`/`elif`/`else`, `for`/`in`, `while`, `return`, `break`, `continue`, `del`, `and`/`or`/`not`. Provisional additions from Draft 0.1, not yet designed in detail: `with ... as` (regions, 8.2) and the annotations `@layout`, `@fast`, and `@inplace`.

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
- Passing a value to a function is semantically a copy. Whether it is physically a copy, a borrow, or a move is the compiler's choice and invisible to the program, as are inline versus indirect storage and passing by hidden reference (layout and calling-convention choices).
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

A bare name selects the same-named field, so `let {a, b} = value` is shorthand for `let {a = .a, b = .b} = value`, exactly as in multiple assignment below. The same patterns are accepted in `for` headers (proposed, D6): `for {index, value} in enumerate(xs)`. Together with named-record results, this is why the language has no tuples.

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

**Methods** are ordinary functions whose first parameter is named `this`, invoked with dot syntax. `p.move(dx, dy)` statically resolves to `move(p, dx, dy)`, without virtual dispatch or receiver capture. If a receiver has both a function-valued field and an extension method of the same name, the call is an ambiguity error (proposed), so adding a field can never silently redirect existing calls.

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
- Functions and lambdas are first-class values with concrete function types `Fn[parameters..., return]`, determined by parameter types and return type, not by implementation identity. Every `Fn` is pure (see Callback purity below). Lambda parameter types are specialized from a contextual `Fn` type where one exists; otherwise annotate them.
- **Two kinds of function value (proposed, D2).**
  - A *function reference* is a named function or a noncapturing lambda. It is an unowned reference and can be stored in records and arrays, returned, and passed anywhere an `Fn` is expected.
  - A *scoped closure* is a lambda or nested `def` that reads surrounding local bindings. Captures are taken **by value**: the closure sees a snapshot of the captured bindings at the point it is formed, so no aliasing is possible. A scoped closure may only be passed as an argument to a parameter of type `Fn` (and forwarded onward as such an argument). It cannot be stored in a record, array, or `var`, returned, or converted to a function reference; the compiler rejects those uses statically. The rule is a property of the program, not of an optimization.
  - The type is `Fn[...]` in both cases. A scoped closure never allocates: the callee is specialized on the closure body (free under inlining) or receives the captured values as a stack-allocated environment. Because scoped closures cannot escape, cycles still cannot form.
  - Module constants may be referenced without capture; bound receivers are not implicit. The current compiler implements function references only.
- Stored function values stay noncapturing. Where a callback must be stored, or the callee is not generic over the closure, pass explicit context:

```sirius
import Std.Functional alias F

def main() -> i64
	let values = [1, 2]
	let scale = 3
	let offset = 2
	# Scoped closure: captures scale and offset by value and is never stored.
	let result = F.map(values, fn(x) x * scale + offset)
	# Equivalent with explicit context, which also works for stored callbacks.
	let ctx = {scale = 3, offset = 2}
	let same = F.map_with_context(values, ctx, fn(x, env) x * env.scale + env.offset)
	# result and same are both [5, 8]
	return result[!0] + same[!1]
```

- **Escaping closures** (captures that are stored in a value or returned) are not part of v1. If added, they will be a separate, explicitly costed feature (D2).

**Callback purity.** Callbacks to `map`, `filter`, `generate`, and similar may run in any order: sequentially, vectorized, fused, or in parallel. They must therefore be pure, and **every `Fn` is pure by definition** (proposed): a function is pure when it performs no I/O or FFI call and calls only pure functions. The compiler infers this as a hidden per-function bit with no surface syntax, and an impure function cannot be converted to `Fn`; the error names the first impure call in the chain. Because `Fn` values carry no purity flag, checking is transitive through function values by construction. Sequenced effects are written with loops, not callbacks. Local variables and local mutation are permitted; inputs, explicit context, and captured values are immutable. A parallel operation runs in parallel only when its captured values are flat as well (8.1). Panics are permitted; see 5.6 and 7.6 for how a failing element is reported.

### 5.6 Errors and fatal failures

- **Recoverable errors are ordinary returned values**, normally constructor-based `Result` unions (6.3). `match` must cover every alternative. There is no exception-unwinding mechanism.
- **No propagation operator (proposed, D4).** There is no `?`-style sugar. Absence is handled with `let value = optional else return fallback`; for `Result` unions the intended form is a refutable binding whose `else` branch must exit, once the pattern work in D14 exists.
- **`Optional[T]`** remains the form for simple absence. Status values or documented numeric sentinels avoid mandatory wrapping of routine operations.
- **IEEE-754 results are in-band:** `0.0 / 0.0` and negative `sqrt` give `NaN`; a nonzero finite value divided by zero gives infinity. No runtime error occurs.
- **Fatal traps** terminate the process instead of returning an error. Integer division or remainder by zero, the `i64` minimum divided by `-1`, failed `a[!i]` checks, invalid MIR, out-of-memory, and fatal assertions follow this policy. Process exit may discard live frames, so no cleanup is promised after a trap. Integer `+`, `-`, `*`, and negation wrap instead of trapping (6.1).

## 6. Type System

### 6.1 Scalar types

- Statically typed with local inference. Unannotated parameters make a function generic (6.4); annotations are expected at module boundaries for concrete functions.
- Primitives: `i8`..`i64`, `u8`..`u64`, `f32`, `f64`, `bool`, and `string` (section 9). Unconstrained integer literals default to `i64` and floating literals to `f64`.
- **Strict numeric typing:** no implicit promotion between numeric types. Literals may adopt a contextual type. Conversions are explicit: `f64(i64)` rounds to nearest, ties to even; `i64(f64)` truncates toward zero and traps on NaN, infinity, or values outside `[-2^63, 2^63)`.
- **Integer overflow wraps** (defined behavior, two's complement): `+`, `-`, `*`, and unary `-` wrap modulo 2^64 on `i64`. This vectorizes cleanly and keeps results deterministic.
- **Checked and saturating arithmetic** are named functions, not operators (proposed, D18): `checked_add(a, b) -> Optional[i64]`, `saturating_add(a, b) -> i64`, and likewise for `sub`, `mul`, and `neg`. Wrapping stays the operator default.
- Signed `/` truncates toward zero and `%` has the dividend's sign. Both trap as listed in 5.6. `/` is type-directed (proposed, D7): truncating on integers and IEEE division on floats, which strict numeric typing makes unambiguous. Draft 0.1's float-valued `/` on integers is not adopted, and there is no `//`; `div_floor` and `rem_euclid` are library functions.
- Bitwise `&`, `|`, `<<`, and `>>` operate on `i64`. They are distinct from `|` in type-union expressions and from elementwise `&`, `|`, `~` on boolean arrays.
- Floating-point arithmetic follows IEEE-754, with explicit FMA contraction (7.6). Decimal-literal parsing in MIR does not yet guarantee correctly rounded, bit-identical values across native and interpreted execution; closing this gap is required for the determinism goal (7.6).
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

Pattern rules:

- Patterns bind constructor parameters first, in declaration order; optional extra binders then select the remaining published fields in canonical (lexicographic) name order. A pattern may omit the extra binders but must name every constructor parameter. Tag-only patterns ignore the payload.
- `|` shares one body across alternatives, even with different payload shapes (`Error1 | Error2`). A parenthesized group applies one shared binding list, as in `(Error1 | Error2)(msg)`: its bindings must satisfy each constructor's arity and have identical static types, and each alternative extracts its fields before entering the shared body.
- Duplicates and exhaustiveness are checked across all tags in all branches; a missing case is a compile-time error.
- An `else` arm (proposed, D14) covers every alternative not listed, so it needs no new token. It weakens exhaustiveness checking for future alternatives, so an optional lint can require explicit arms for enums.
- `match` also accepts `Optional[T]` with the built-in labels `Some(value)` and `None` (proposed, D14). `Optional` stays a distinct type; it is not unified with user unions.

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

**Newtypes (proposed, D14).** A union with a single alternative is a nominal wrapper: `let UserId = UserId(value: i64)` style declarations need no new syntax, and layout elides the tag. Conversion is explicit construction and destructuring. Generic unions, nested patterns, and the exact form of refutable bindings need separate design (D14); nested patterns would desugar to nested matches.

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
- Users cannot override hashing or key equality (proposed, D10): keys are structural (6.5). `str` is customized by an ordinary overload `def str(this: T) -> string`, which interpolation and composite formatting use. Associated types are not planned for v1.
- There is no general row-polymorphic solver and no runtime structural lookup for static values.
- Not supported in v1: polymorphic recursion, existentials without boxing, and generic unions. Recursive types depend on the boxing rule of 6.6 (D9).
- Open: whether constraints can abstract over uniqueness or ownership (D3).

### 6.5 Operators, equality, and hashing

Operators resolve statically to functions, including generic implementations:

```sirius
def __add__(a: {x: f32, y: f32}, b: {x: f32, y: f32})
	return {x = a.x + b.x, y = a.y + b.y}
```

- Arithmetic, comparison, indexing, and iteration support overloading. Ambiguous matches are compile-time errors. Imported overloads must be explicitly visible. Structural types have no home module, so two modules can define the same overload on `{x: f32, y: f32}`: an overload is visible only in modules that import its defining module, and a use that matches two visible overloads is an ambiguity error naming both (proposed, D28).
- Compiler-recognized primitives support optimized numerical lowering.
- **Equality:** `==` and `!=` compare values of the same static type. Scalars use their usual comparisons (`f64` follows IEEE-754: NaN is unequal to itself, and signed zeros are equal). Records compare fields recursively, optionals compare presence then payload, and tagged unions compare the active label then payload. Nested arrays in records or optionals compare by length and elements. Comparison has no ownership or identity effect.
- **Array equality (proposed, D15):** `Array[T] == Array[T]` is whole-value equality returning a scalar `bool`: equal lengths, then elementwise equality with the element rules above (so `[NaN] == [NaN]` is `false`). This matches how arrays inside records already compare. Elementwise comparison uses named functions (`equal`, `greater`, and so on). The current compiler still rejects direct array `==`.
- **No equality for functions or dictionaries.** Insertion-ordered iteration makes dictionary order observable, so two dictionaries built in different orders are not interchangeable values. A composite comparison that would need either (for example a record containing a dictionary) is a compile-time error.
- **Dictionary keys:** `i64`, `bool`, `string`, `f64`, and records, optionals, and tagged unions whose payloads are recursively such keys. Arrays, dictionaries, and functions are not keys. Hashes depend on values and union tags, never identities, and are implementation details, not stable serialized values. Key equivalence differs deliberately from IEEE `==`: all NaNs are one key, and `-0.0` and `+0.0` are the same key, including inside composite keys. Because iteration follows insertion order, the hash function is not observable (proposed, D23): it is an implementation choice behind a fixed seed. A fixed seed is not hash-flooding resistant; a seeded `Dict` constructor for untrusted keys is a possible later addition.

### 6.6 Layout

- Fields are **stored inline by default**.
- A type that contains itself (a list, tree, or AST) has its back-edge **auto-boxed** by a deterministic rule. A diagnostic shows where boxing happened. Proposed semantics (D9):
  - A recursive type is written through a name: a `rec` constructor or union alias whose field types refer to its own name. Within a strongly connected component (SCC) of the type graph, identity is the defining module and name; there are no anonymous recursive structural types. Indirections that already exist (`Array`, `Dict`) need no box.
  - A box is a reference-counted single-element buffer with the same uniqueness check and CoW as other buffers, because persistent updates must be able to share subtrees (5.1). Records without recursion stay free of reference counts.
  - The boxed edges are those that close a cycle in a depth-first walk of each SCC in canonical field order (6.2), with the walk **rooted at the SCC's canonically first type**, so layout never depends on which type a program mentions first or on source order. For mutual recursion `A -> B -> A` the same edge is boxed in every program.
  - No override annotation exists in v1; only the diagnostic format remains open.
  - Dropping boxed structures is iterative (a loop for one recursive edge, an explicit worklist otherwise), so long lists and deep trees cannot overflow the stack. Generated copy and drop helpers stop at a box instead of recursing through it.
- There is no user-facing `ref` or pointer. Sharing and identity use handles (6.7) and `Shared[T]` (8.5).
- Layout is an annotation separate from the type. The canonical lexicographic field order (6.2) defines type identity and the default layout; `@layout(aos)` fixes a C-compatible physical field order for FFI and I/O, and AoSoA chunks sized to the SIMD width are optional.

### 6.7 Handles instead of pointers

- Graphs, entity references, and other linked structures use **typed handles** (generational indices) into arrays or pools, such as `Handle[Enemy]`.
- Handles compose with SoA and give stable identity under mutation and reordering. A stale handle (its slot was freed and reused) is detected by its generation counter. Proposed (D20): a handle packs a 32-bit index and a 32-bit generation, and the generation wraps deterministically. Staleness is an ordinary runtime condition, so the index modifiers apply: `pool[!h]` panics on a stale handle, `pool[?h]` returns an `Optional`.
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

Multi-index `a[i, j]` and partial indexing remain possible library extensions through overloading.

**Slices (proposed, D1).** Slices reuse range syntax and the index modifiers: `a[!i..j]` is runtime-checked and panics, `a[?i..j]` returns `Optional`, and plain `a[i..j]` requires the same static proof as `a[i]`. Bounds are non-negative in v1 (negative indices apply to element access only) and `j` may equal `len(a)`. A slice is a read-only borrowed view of the parent buffer, with value semantics: writing to the parent while a view is live copies, and the certain-copy diagnostic (8.4) names the view as the cause. Mutable slices and a uniqueness-aware `split` are not in v1; in-place algorithms use index ranges with ordinary checked updates. Strings keep `.slice` for now.

### 7.2 SoA representation

- An array of records is stored as a **structure of arrays** by default. Each leaf field becomes a contiguous column.
- SoA is a representation, not a semantic. A gather into a real record happens only when an element escapes (stored, returned, or passed to a non-inlined function).
- **Column projection is first-class:** given `ps: Array[Particle]`, `ps.pos` is an `Array[Vec2[f32]]` and is a free view. This gives pandas-style ergonomics at no cost.
- **Reference-count granularity (proposed, D12).**
  - An `Array[Record]` is an inline aggregate of ordinary column buffers with no container count of its own. Each column is a separately counted CoW buffer, so `ps.pos` is one retain and `ps.life -= dt` clones only `life` when that column is shared. Copying the whole array costs one retain per leaf column, which is why parameters default to borrowed (8.3).
  - All columns have equal length; the length lives in each column header, and debug builds check the invariant. Records with no leaf fields get a synthetic length column.
  - A packed single-allocation column group is a possible later representation choice, not a semantic change.
- Unions in arrays (proposed, D12): enums (all alternatives empty records) reduce to a bare integer tag column. Every other union is stored as a column of tagged cells in v1, which is the AoS fallback applied to that one field. A tag column plus per-variant columns is a later optimization, introduced only when a benchmark asks for it.
- Arrays nested inside records (proposed, D13) are a column of managed array handles in v1, exactly like `Array[Array[T]]` today, and the fallback applies per field, not per record. Segment-descriptor flattening (NESL style) is a later optimization with a known implementation cost.
- A slice of an array of records becomes a tuple of column views (7.1). Mutable slices are deferred (D1).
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
- Arithmetic operators on arrays are elementwise with broadcasting. Elementwise comparisons use named functions (`equal`, `greater`, and so on); `==` on arrays is whole-value equality (6.5).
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
- **Virtual lane width (proposed, D16):** 8 elements for every element type. Eight independent accumulators hide FMA latency and fit AVX2 and NEON; AVX-512 hardware still produces the same bits. A tail shorter than 8 is padded with the operation's identity, which for addition is `-0.0`, so `sum([-0.0])` is `-0.0`. The empty sum is `+0.0`.
- FMA contraction is explicit, not automatic.
- `@fast` opts a function out of these guarantees (proposed, D17). It applies per function, lexically. It drops only the reassociation and FMA-contraction constraints, never traps or integer wrapping, and an inlined callee keeps its own mode.
- Hash tables use a fixed seed and iterate in insertion order.
- Decimal literals must parse to correctly rounded values in every execution mode.
- When several elements of a vectorized or parallel operation trap, the failure at the lowest element index is reported (proposed, D4). The choice is deterministic and costs nothing unless something fails.
- Result: lockstep netcode, replays, and reproducible tests are possible.

### 7.7 CPU targeting

Compile for a baseline ISA (SSE2 or NEON) and emit multi-versioned hot loops (for example an AVX2 variant) with runtime dispatch. SIMD uses GCC/Clang vector extensions, with intrinsics only where needed.

## 8. Memory Model

### 8.1 Strategy: lenient, with optional strictness

Array buffers are reference-counted with copy-on-write. Reference counts are non-atomic, and execution is initially single-threaded. Uniqueness analysis removes the count and the check wherever it can prove sole ownership. The count lives on whole buffers, not elements, so the runtime cost is low even when the analysis fails. Compiler-managed buffer reuse and private mutable buffers for building immutable values (such as string builders) use the same machinery.

**Nested updates (proposed).** An update such as `state.items = state.items.append(x)` can run in place only if the compiler moves the child buffer out of its parent for the duration of the update and puts the result back. MIR therefore needs field-level ownership (take a field, leaving the parent partially empty, then restore it), not only whole-binding moves. Where the compiler cannot do this, the runtime uniqueness check and copy remain correct.

**Thread confinement (proposed, D5).**

- Ordinary buffers are confined to one thread, so their counts stay non-atomic.
- A parallel operation (`map`, `filter`, `generate`, reductions) runs in parallel only when its element, result, and captured-value types are flat, with no managed children: scalars, inline records of scalars, and columns of those. Workers read borrowed input columns and write disjoint parts of freshly allocated outputs, so they never retain or release a shared buffer.
- Managed temporaries created inside a callback cannot escape it and stay thread-local. MIR verification can enforce the rule by rejecting `dup` and `drop` of any value derived from an input borrow inside a parallel callback.
- Operations over managed element types run sequentially and report a performance diagnostic, not an error (principle 3).
- Widening the rule later (deep copy at the boundary, or a frozen mode for specific buffers) is a separate decision.

### 8.2 Ownership of everything else

- Owned values use **scope-based deterministic drop**. There is no tracing GC. Cycles cannot form, because there are no mutable shared objects and no escaping closures.
- Drop timing is not observable (there are no finalizers) but sets peak memory. The rewrite defaults to verified last-use drops and transfers, with overwrite and function-exit cleanup as a fallback. An experimental lexical scope-drop pass is available via `--scope-drops` (and its module equivalent); experimental `--combined-drops` and `--combined-reuse` modes run it before borrow inference and last-use optimization (the latter additionally reuses physical slots). Scope-exit drops are a prerequisite for scratch regions that reset at block boundaries.
- **Regions** (proposed) provide bulk lifetimes: bump allocation for the backing buffers of values the compiler proves do not escape a frame, block, or loop iteration. They are a compiler-internal allocation strategy first; no source syntax is committed. **Pools** (`Pool[T]` with `Handle[T]`, 6.7) are a different thing: a library type over arrays with generation counters, with no lifetime problem. The two should not share a name.
- Region buffers keep ordinary headers, so the runtime must tell them from heap buffers (a flag or sentinel checked on release, or static elision of reference counting for proven nonescaping buffers), and a region buffer cannot grow in place. Proposed (D5, D21): one immortal, non-owned sentinel in the reference-count header serves region buffers, static literals, and frozen `Shared[T]` contents, so a single check on release covers all three. Regions are not exposed in v1; the source syntax and escape rules below stay design notes until measurements justify them.
- If regions are ever exposed (`with frame_region as r`), escape is a copy, not a type error (proposed): a value that leaves the block is copied into the enclosing allocator. Values have no identity, so this changes cost, not meaning. It is reported as a certain-copy diagnostic (8.4) and can be promoted to an error in strict mode. That rank-2 scoping needs no lifetime syntax is a design goal, not a guarantee, until D21 settles how region-allocated values pass through callees and parameter conventions.
- The current compiler reference-counts all managed values, including records and union payloads (Appendix B); inline layout and drop are the target.

### 8.3 Parameter conventions

- Each function parameter is inferred to be **borrowed** (read only) or **consumed** (the callee may reuse its storage in place, so the caller gives it up). Parameters stay immutable in source (section 4); consumption is what lets `var local = param` be a move.
- The convention is stored in the module interface so separate compilation works (section 11).
- Conventions are inferred from function bodies, so a body edit can change the interface (proposed handling). Interface fingerprints must include conventions (D31), and a change that adds a copy at a caller should be visible through the diagnostics of 8.4 rather than silent (D3).
- **Inference only (proposed, D3).** Monomorphization already specializes per concrete types, so a convention is a property of each specialization's body, and no uniqueness polymorphism is needed. Recursive groups start with every parameter borrowed and iterate to a fixed point. An `Fn` value has one fixed convention, borrowed, with an adapter copy where a callee would consume. Whether exported signatures may carry an explicit convention annotation to freeze the interface stays open.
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
- **Default warning policy (proposed, D19).** A certain copy of a dynamically sized array inside a loop always warns, because it is the quadratic-time pattern. Elsewhere a certain copy warns only above a per-package size threshold (default 4 KiB for statically known sizes).

### 8.5 Shared data

- `Shared[T]` is the single opt-in form of shared ownership. It holds frozen, immutable data (assets, level geometry, lookup tables).
- It is reference-counted and readable from any thread. Its count is the one atomic count in the language (proposed, 8.1): reading through a `Shared[T]` borrows and touches no count, and only storing or dropping a `Shared[T]` handle does an atomic retain or release.
- Retaining an ordinary buffer inside frozen contents (for example storing `shared.name` in a local) would mutate a non-atomic count reachable from other threads. Proposed (D5): mark frozen contents immortal with the shared sentinel of 8.2, so retain and release on them are no-ops and cost the one flag check the release path already performs. Copy on extraction remains the fallback if that check proves too costly.
- It is the only place reference counting is visible in the language. Cycles through it are impossible because the contents are frozen.

## 9. Strings

Strings are immutable, validated UTF-8 values with CoW storage; the type is `string`. Invalid data cannot exist as a `string`. Raw bytes are `Array[u8]` (proposed, D22), with `string.from_utf8(bytes) -> Optional[string]` for validation and `.to_bytes()` for the reverse; no separate byte-string type exists.

- **No `s[i]` returning a character.** The error message points users to `.chars()`.
- Slicing and `find` use byte offsets, checked at code point boundaries.
- `byte_at(i)` returns `Optional[u8]` holding the unsigned UTF-8 byte at zero-based index `i` (`None` when out of bounds). This is the proposed target (D22); the current compiler returns `Optional[i64]`, and migration waits until after the self-compilation fixed point. Integer literals adopt `u8` from context in comparisons, and `i64(b)` converts explicitly. Byte-oriented operations are distinct from Unicode-aware ones.
- `.bytes()`, `.chars()`, and `.graphemes()` are iterators.
- Unicode tables (case folding, normalization, grapheme segmentation) live in separate modules, linked only when used. The compiler knows only about literals and interpolation. Core ships UTF-8 validation, `.chars()`, `.bytes()`, and ASCII case operations; case folding, normalization, and grapheme segmentation go in `Std.Unicode.*` (proposed, D22).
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
- Handles and pools (`Pool[T]`, `Handle[T]`).
- Optional string-related modules, linked only when used.

**Prelude (proposed, D24).** Only compiler-known names are available without an import: scalar types and conversions, `len`, `print`, `str`, `Array`, `Dict`, and `Optional`, plus `abs`, `min`, and `max`, which Python users expect everywhere. Everything else is imported. `Result` cannot live in the prelude until generic unions exist.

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
- Module-level `let` bindings are evaluated at **compile time** and cause no runtime module initialization. Evaluation is pure by default (no I/O or FFI); effectful compile-time code requires an explicit per-package opt-in, and every compile-time result that reaches an exported signature or constant is part of the interface fingerprint (proposed, D28).

**Separate compilation.** The module interface must carry everything downstream code needs to compile against it: exported type and signature identities, **parameter conventions** (8.3), **layouts** (6.6), and, for generics, the bodies needed for specialization. Source imports and source-free portable `.smirg` HIR packages transport this information, with dependencies included in interface fingerprints. Fingerprints come in two levels (proposed, D31): an *interface hash* over exported signatures, canonical type descriptors, parameter conventions, layouts, and compile-time results, which decides whether dependents recompile, and an *implementation hash* over everything else. See `docs/MIR_MODULES_AND_FFI.md` for the complete module, library, specialization, and interoperability design, and `README.md` for what the compiler supports today.

## 12. Python Familiarity

What Python users will expect, and what Sirius provides:

- Lists (rank-1 `Array[T]`), dicts, sets, and strings as value types.
- f-strings, `for x in xs`, and named record destructuring. Draft 0.1 promised comprehensions and tuple unpacking; the proposal is to drop both (D6). Scoped closures (5.5) make `map` and `filter` with captured locals as direct as a comprehension, and named-record destructuring (5.2) replaces tuples.
- A REPL and a fast debug backend. This matters more for adoption than any type system feature. The MIR interpreter (13.3) is the natural basis.
- Hot reload for game development, as a design constraint on the debug backend.

**Deliberate differences:** static types; `let`/`var` bindings and immutable parameters; tab-only indentation with no colons; `${expr}` interpolation instead of `{expr}`; `rec` constructors and structural records instead of classes; non-escaping lambdas; wrapping integers instead of bignums; no `s[i]` on strings; no aliasing.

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

Typed MIR shares Sirius value semantics across native C11 output, unrestricted compile-time interpretation, saved-MIR runtime interpretation, and eventual mixed native and interpreted calls. Compile-time evaluation is pure by default; effects (I/O and FFI where the host supports them) require an explicit opt-in (proposed, D28), because effectful compile-time code can make builds non-deterministic and its results unfingerprintable. The syntax and staging of explicit compile-time execution are unresolved.

Portable library metadata must expose exported type and signature identities and generic MIR for downstream specialization; compiled specializations may be registered through a native hook. Sirius native/interpreter ABI compatibility does **not** imply C FFI layout compatibility. See `docs/MIR_MODULES_AND_FFI.md` for artifacts, call adapters, host and target distinctions, and staging.

### 13.4 C backend requirements

| Concern | Setting |
| --- | --- |
| Signed overflow | `-fwrapv`, or emit unsigned arithmetic |
| Floating point | `-ffp-contract=off`, never `-ffast-math` |
| Diagnostics | Emit `#line` directives so C errors map back to source |
| Windows users | Bundle `zig cc` or clang (Zig's C toolchain is optional elsewhere) |

Proposed (D30): stay on C until M2 and M3 land. The MIR interpreter is the fast-iteration backend; consider Cranelift only if interpretation is too slow, and LLVM only if release benchmarks justify it.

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
5. **M4:** Standard library (`Dict`, `Set`, `string`), handles, pools.
6. **M5:** Benchmarks and dogfooding: n-body, a particle simulation, a small raycaster.
7. **M6:** Self-hosting, with the generated C committed as the seed and the fixed-point check in place.

**Relationship to the current compiler.** The compiler is already self-hosted, with committed bootstrap C and a typed MIR with interpreter and C emission, so M0, M1, and the self-hosting part of M6 are largely behind it. Rank-in-type arrays, SoA, and fusion (M2) and the ownership diagnostics of M3 are ahead. Treat the milestones as the roadmap for the target semantics, not a from-scratch build order, and confirm per-milestone status against `README.md` and `ROADMAP.md`.

## 14. Open Decisions

IDs (D1 to D33) are stable references. Each entry is either **Open** or carries a **Proposed** resolution that this revision writes into the section named. A proposal is not accepted until it is promoted explicitly (Appendix A.4); until then it is a scheduling input, not settled design. Items from Draft 0.1 that the merge closed are listed in Appendix A.2.

**Language semantics**

- **D1 Slices.** *Proposed (7.1):* `a[!i..j]` and `a[?i..j]` as read-only borrowed views; no mutable slices in v1. Open: string range slices, negative slice bounds, and a later `split`.
- **D2 Closures.** *Proposed (5.5):* scoped closures capture by value and may only be passed down to `Fn` parameters; stored `Fn` values stay noncapturing. Open: escaping closures, their cost model, and consumed captures.
- **D3 Uniqueness polymorphism.** *Proposed (8.3):* inference only, per specialization, with a fixed-point rule for recursion and a borrowed convention for `Fn` values. Open: explicit convention annotations at exported boundaries.
- **D4 Error propagation.** *Proposed (5.6, 7.6):* no `?` operator; refutable `let ... else` for `Result` once D14 patterns exist; a parallel trap reports the lowest element index. Open: the exact refutable-binding form.
- **D5 Concurrency.** Thread-confined counts and flat-only parallel operations are proposed (8.1), and frozen contents are immortal via the shared sentinel (8.5). Open: explicit threads and tasks, structured concurrency (`spawn`, `sync`, channels, cancellation), atomic RC for `Shared[T]`, an M:N scheduler, and whether the flat-only rule is later widened by a deep copy at the boundary.
- **D6 Comprehensions and tuples.** *Proposed (5.2, 12):* drop both. Scoped closures cover captured callbacks, and same-name pattern shorthand in `let` and `for` covers named results.
- **D7 Integer division.** *Proposed (6.1):* `/` is type-directed, truncating on integers and IEEE on floats. No `//`; `div_floor` and `rem_euclid` are functions. This documents current behavior.
- **D8 Multiple assignment.** *Proposed in 5.2, unchanged.* Recommended for acceptance: the explicit state-in, state-out principle depends on it.

**Types and layout**

- **D9 Auto-boxing rule.** *Proposed (6.6):* box the cycle-closing edges per SCC, with the walk rooted at the SCC's canonically first type; recursion only through named declarations; no override annotation in v1. Open: the diagnostic format.
- **D10 Constraints.** *Proposed (6.4):* structural satisfaction, no user-defined hashing or key equality, `str` customized by overload, no associated types in v1. Open: how much inference constraints add beyond error messages.
- **D11 Static array shapes.** *Proposed:* sizes are never part of the type in v1; small fixed shapes are records (`Vec3`). Rank as a value parameter (`Array[T, N]`) waits for value-parameter support.
- **D12 Sum types in SoA.** *Proposed (7.2):* enums become a tag column; other unions are a column of tagged cells in v1. Open: when per-variant columns pay for themselves.
- **D13 Nested arrays in records.** *Proposed (7.2):* a column of managed array handles, per field. Open: segment-descriptor flattening.
- **D14 Unions and patterns.** *Proposed (6.3):* newtype as a single-alternative union, `match` on `Optional` with `Some`/`None`, and an `else` default arm. Open: generic unions, recursive unions beyond D9, nested patterns, the refutable-binding form, and whether `Optional[T]` unifies with unions.
- **D15 Array equality.** *Proposed (6.5):* `==` on arrays is whole-value equality returning `bool`; elementwise comparison uses named functions.

**Numerics**

- **D16 Virtual lane width.** *Proposed (7.6):* 8 for every element type, with `-0.0` tail padding for addition.
- **D17 `@fast` scope.** *Proposed (7.6):* per function; drops reassociation and FMA-contraction constraints only. Open: a per-package default.
- **D18 Numeric edge cases.** *Proposed (6.1):* `checked_*` and `saturating_*` named functions; wrapping stays the operator default. Open: floating-point edge behavior beyond IEEE-754.

**Memory and diagnostics**

- **D19 Default of `warn`.** *Proposed (8.4):* always warn for certain copies of dynamic arrays in loops, otherwise above a per-package threshold (default 4 KiB). Open: the exact threshold mechanism.
- **D20 Handles.** *Proposed (6.7):* 32-bit index plus 32-bit generation; `pool[!h]` panics and `pool[?h]` returns `Optional` on a stale handle.
- **D21 Region API.** *Proposed (8.2):* regions are not exposed in v1. Open if they ever are: the `with ... as r` syntax, the escape rule (a copy into the enclosing allocator, reported as a certain-copy diagnostic, not a type error), and how region-allocated values pass through callees and parameter conventions. The shared immortal sentinel (8.2) is proposed as the runtime distinction.

**Strings and library**

- **D22 Strings.** *Proposed (9):* validated UTF-8, byte-offset slicing, `Optional[u8]` from `byte_at`, raw bytes as `Array[u8]` with `from_utf8`, and Unicode beyond ASCII in `Std.Unicode.*`.
- **D23 Dict hashing.** *Proposed (6.5):* the hash function is an implementation choice behind a fixed seed, invisible because iteration follows insertion order; no user-defined hashing.
- **D24 Prelude contents.** *Proposed (10):* compiler-known names plus `abs`, `min`, `max`.

**Syntax**

- **D25 Multi-line lambda bodies.** *Proposed:* not supported. Use a nested `def`, which may be a scoped closure (5.5), and pass it by name. (`fn(x) x + 1` itself is settled.)
- **D26 Generic syntax.** *Proposed:* parse `Name[a, b]` as a subscript with a comma list, and let name resolution decide between type application and indexing. `Fn[i64, i64]` and `Array[f32, 2]` already fit that shape. Angle brackets are rejected because of the collision with comparison. Open: the spelling of generic record types and value parameters.
- **D27 Tab handling edge cases.** *Proposed (4):* blank and comment-only lines are ignored for indentation, leading spaces are an error, and continuation happens only inside brackets.
- **D28 Compile-time execution.** *Proposed (11, 13.3):* pure by default, with effects behind an explicit per-package opt-in; imported operator overloads are visible only through the defining module's import, and ambiguity is a use-site error (6.5). Open: the syntax and staging of explicit compile-time execution.

**Implementation and tooling**

- **D29 MIR design.** Open: how SoA columns and `dup`/`drop` are represented; portable MIR formats and registration and dispatch ABIs (`docs/MIR_MODULES_AND_FFI.md`).
- **D30 Backends.** *Proposed (13.4):* C only until M2 and M3; the interpreter is the fast-iteration backend; Cranelift and LLVM only on evidence.
- **D31 Separate compilation.** *Proposed (11):* two-level fingerprints, with conventions and layouts in the interface hash. Open: the exact interface format.
- **D32 Packages and build tooling.** Open: build system, dependency format, and how per-package lint settings and the compile-time effect opt-in are declared.
- **D33 FFI.** *Proposed:* v1 covers scalars, `@layout(aos)` records, and borrowed `Array[scalar]` as a pointer and length, with no callbacks and no ownership transfer across the boundary. Open: everything beyond that.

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

### A.3 Memory-model proposals in this revision

Proposed, not accepted. Each is marked *proposed* in the text and should be accepted or dropped explicitly.

- Thread-confined, non-atomic reference counts; parallel operations only over flat element and result types, RC-free (8.1, D5).
- `Shared[T]` reads borrow; retaining buffers inside frozen contents is left open (8.5, D5).
- Per-column reference counts for arrays of records, with no container count (7.2, D12).
- Boxed recursive types: counted CoW boxes, the cycle-closing edge boxed, iterative drop (6.6, D9).
- Regions named apart from pools; regions compiler-internal first; escape from an explicit region is a copy with a certain-copy diagnostic; no lifetime syntax is a goal, not a guarantee (8.2, D21).
- Field-level ownership for nested updates (8.1).
- Inferred parameter conventions enter interface fingerprints (8.3, D3, D31).

### A.4 Decision proposals in this revision

This revision writes proposed resolutions for D1 to D4, D6 to D7, and D9 to D33 (except D29 and D32, and the open parts of D5) into the sections cited in 14. D8 is recommended for acceptance as already written. None is accepted: to accept one, mark its section text decided and update its D entry; to reject one, revert the text and restore the question. The main changes, for review:

| Topic | Proposal | Section |
| --- | --- | --- |
| Closures and callbacks | Scoped by-value closures passed down to `Fn` parameters; every `Fn` is pure | 5.5 |
| Equality | Whole-value `==` for arrays; no equality for functions or dictionaries | 6.5 |
| Recursive types | Per-SCC boxing rooted at the SCC's first type; recursion only through names | 6.6 |
| Unions | Newtype as a single-alternative union; `Optional` matching; `else` arm | 6.3 |
| SoA fallbacks | Enum tag column; other unions and nested arrays fall back per field | 7.2 |
| Slices | Read-only views, `a[!i..j]` and `a[?i..j]` | 7.1 |
| Determinism | 8 virtual lanes, `-0.0` padding, per-function `@fast`, lowest-index trap | 7.6 |
| Memory | Inferred conventions with fixed point; shared immortal sentinel; copy-warning policy | 8.2 to 8.5 |
| Strings | `Optional[u8]` from `byte_at`; raw bytes as `Array[u8]` | 9 |
| Modules and build | Pure compile time by default; two-level fingerprints; explicit overload visibility | 6.5, 11, 13.3 |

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
