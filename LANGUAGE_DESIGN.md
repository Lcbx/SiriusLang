# Sirius — Language Design

This document defines intended language semantics, syntax, guarantees and open decisions. It is not a feature inventory. See [implemented language subset](docs/LANGUAGE_SUBSET.md) for current behavior, [language implementation](docs/LANGUAGE_IMPLEMENTATION.md) for compiler algorithms and representation proposals, and [TODO.md](TODO.md) for priorities. Proposed rules are not accepted until explicitly marked as such.

## 1. Summary

Sirius is a functional, statically typed, compiled-first language with Python-like syntax and numpy-style array processing built into the core. Programs look imperative (`var`, loops, `xs[!i] = v`), but the semantics are pure: every value is independent, and mutation is a notation for producing a new value that the compiler turns into an in-place update when it can prove sole ownership.

The target is people who want Python-like ergonomics with predictable, compiled performance: simulations, games, signal and image processing, and numeric tools. There is no GPU target.

- **Immutable values:** records and arrays have value semantics, with copy-on-write (CoW) for efficient updates.
- **Local imperatives:** mutable bindings and conventional loops express sequential algorithms and local state.
- **Explicit state changes:** functions cannot mutate caller bindings through parameters. Stateful computations receive state and return updated state; the caller reassigns it.
- **Functional transformations:** pure array operations express independent computations, eligible for fusion, SIMD, and parallelization.
- **Static duck typing:** structural compatibility through compile-time specialization (monomorphization).
- **Module-level execution:** ordinary top-level Sirius code runs in the compiler and determines the declarations and constants to compile; there is no runtime module initialization (11, 13).
- **Acyclic memory:** no mutable shared objects or escaping closures; scope-based drop and reference-counted buffers, with no tracing GC.
- **Message-passing concurrency:** structured scopes, tasks and typed channels, with no shared mutable state and no `async`/`await`. Values cross task boundaries by move or by freezing; pure scopes are deterministic, and scheduling is an implementation policy (8.6, 8.7).

## 2. Goals and Non-Goals

**Goals**

- Familiar to Python users, with a small core and a rich standard library.
- Pure value semantics: no aliasing surprises, easy parallelism, and replays and undo that are almost free.
- Array programming as a core feature: fusion, SIMD, and explicit column-oriented collections.
- Predictable performance, with tooling that shows where it is lost.
- Predictable numerics: strict arithmetic by default, explicit contraction and defined transformations. Cross-platform bit-identical floating-point results are not a language guarantee.
- Concurrency without shared mutable state: tasks and channels with structured lifetimes, deterministic when pure, and with scheduling kept out of program meaning.
- A compiler small enough to understand and self-host, built on one typed MIR that serves native compilation and interpretation alike.

**Non-goals**

- GPU execution.
- General-purpose pointers or manual memory management. Native pointers appear only at the FFI boundary.
- Dynamic typing or runtime reflection. `Any` and runtime type introspection are therefore not part of the language.
- Competing with Rust or C++ on systems programming.

## 3. Design Principles

1. **Semantics first, representation second.** Physical layout within a collection and in-place mutation are optimizations that never change what a program means. `Array[T]` and `SoA[T]` explicitly distinguish row and column operations.
2. **Correct first, fast second.** Every program works without any optimization analysis. Analyses only remove costs.
3. **Lenient by default, strict on request.** A missed optimization is a warning, not an error, and can be promoted to an error where it matters.
4. **Small core.** If something can be written in the language itself, it lives in the standard library.
5. **Make costs visible.** Copies, gathers, and boxing are reported in diagnostics rather than hidden.
6. **Minimize overlapping constructs.** Functional operations transform collections; imperative control flow handles sequencing and local state. Higher-level utilities (`fold`, `scan`, `each`) are ordinary library code over simpler primitives.
7. **Keep state changes explicit.** Caller-visible changes are never hidden inside calls, which preserves clear data flow and room for parallel execution.
8. **Scheduling is policy, not semantics.** Thread counts, queueing and start order are implementation choices that may change between targets and releases. A program written to the rules of 8.6 never depends on how many threads exist or when a task starts.

## 4. Syntax and Bindings

Lexical rules (settled, because they affect the lexer):

- Indentation-sensitive blocks, using **tabs only**. Spaces only separate tokens.
- **No colons and no block delimiters.** A newline ends a declaration or statement; a deeper indent opens a block.
- Newlines inside brackets are ignored, which gives line continuation for free. Entries in bracketed lists, including record literals, record updates and patterns, are therefore separated by commas; a trailing comma is allowed (accepted).
- Comments start with `#`.
- Lambdas use the `fn` keyword: `fn(x) x + 1`.

Edge cases (accepted, D27): blank lines and comment-only lines never affect indentation; a space in a line's leading indentation is an error, not a warning; continuation happens only inside brackets (no trailing-operator or backslash continuation); a tab inside a line is ordinary whitespace; end of file closes all open blocks; CRLF is normalized to LF before lexing.

| Keyword | Meaning |
| --- | --- |
| `let` | Immutable binding |
| `var` | Mutable binding |
| `pub` | Publish a constructor field |
| `export` | Expose a module definition |
| `recur` | Guaranteed tail recursion |

Other keywords used below: `def`, `rec`, `enum`, `match`, `fn`, `import`, `alias`, `inline`, `extern`, `impure`, `if`/`elif`/`else`, `for`/`in`, `while`, `return`, `break`, `continue`, `del`, `and`/`or`/`not`. Provisional additions, not yet designed in detail: the annotations `@layout`, `@fast`, and `@inplace`. `with ... as` is proposed for task scopes (8.6).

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
rec Particle(x: f32, y: f32, vx: f32, vy: f32, life: f32)

def step(ps: SoA[Particle], dt: f32) -> SoA[Particle]
	var next = ps
	next.x += next.vx * dt
	next.y += next.vy * dt
	next.life -= dt
	return next.filter(fn(p) p.life > 0.0)

var state = initial_state
state = step(state, dt)
```

The last line replaces the local state with the function result. Whether storage is reused is an implementation choice.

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
	point.*,
	del y,
	x = 30,
	z = 40,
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

A bare name selects the same-named field, so `let {a, b} = value` is shorthand for `let {a = .a, b = .b} = value`, exactly as in multiple assignment below. The same patterns are accepted in `for` headers (accepted, D6): `for {index, value} in enumerate(xs)`. Together with named-record results, this is why the language has no tuples.

**Multiple assignment** (accepted, D8) mixes new bindings with reassignment of existing mutable bindings. In the pattern, a bare name reassigns an existing `var`, `let name` declares an immutable binding, and `var name` declares a mutable one. Names select same-named fields; `name = .field` selects a differently named field:

```sirius
var memo = Memo(expensive, Dict[i64, i64]())
{memo, let value} = memo.eval(42)

{let a, var b, c = .other} = result
```

The right-hand side is evaluated once and all fields are read before any target changes, so assignments take effect simultaneously. Targets must be distinct; missing fields, reassignment of immutable bindings, and type changes are compile-time errors. Unlisted fields are ignored. Destructuring is named, never positional, and nested patterns are initially excluded (there are no tuples or positional unpacking, D6).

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
		this.*,
		x = this.x + dx,
		y = this.y + dy,
	}

var p = Point(3.0, 4.0)
p .= move(1.0, 2.0)
```

A record update does not rerun a constructor, so computed fields keep their old values: after `p .= move(1.0, 2.0)`, `p.length` still holds the earlier length. Express derived values that must follow their inputs as methods.

Compound dot-call assignment (`target .= method(args)`) evaluates the mutable
assignment target once, calls the method with its current value as the first
argument, and assigns the returned value back. Chained calls such as
`xs .= filter(f).sorted()` use the target as the receiver of the first call;
only the final result must have exactly the target's type. Field paths and
checked indexed paths use the same evaluation and writeback rules as other
compound assignments. No caller binding is mutated by the method, and no
implicit result coercion or destructuring target is permitted. This is syntactic
sugar for an ordinary call and assignment, not a separate mutation primitive;
it should expose the same ownership-transfer opportunities as the equivalent
explicit assignment while retaining once-only target evaluation.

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

- A program entry has the signature `def main() -> i64`, `def main(args) -> i64`, or `def main(args: Array[string]) -> i64`. When present, the immutable parameter receives the executable name at index zero followed by the command-line arguments. Ordinary value semantics apply to copies passed to helpers or changed locally.
- Evaluation is strict (eager).
- Higher-order functions (`map`, `reduce`, `filter`, and similar) specialize statically. Passing a lambda does not require heap allocation; implementation strategies are described in [implementation](docs/LANGUAGE_IMPLEMENTATION.md#functional-lowering-and-library-representations).
- Functions and lambdas are first-class values with concrete function types `Fn[parameters..., return]`, determined by parameter types and return type, not by implementation identity. Every `Fn` is pure (see Callback purity below). Lambda parameter types are specialized from a contextual `Fn` type where one exists; otherwise annotate them.
- Generic function references specialize statically when their input parameter types are determined by a concrete `Fn` context or by the other arguments to a typed higher-order function. Result types are checked or inferred without executing the callback; a function value itself always has a single concrete signature. Function references do not require scalar signatures; parameters and results are ordinary supported value types. See the [implemented subset](docs/LANGUAGE_SUBSET.md#noncapturing-function-values) for current syntax and restrictions.
- **Two kinds of function value (accepted, D2).**
  - A *function reference* is a named function or a noncapturing lambda. It is an unowned reference and can be stored in records and arrays, returned, and passed anywhere an `Fn` is expected.
  - A *scoped closure* is a lambda or nested `def` that reads surrounding local bindings. Captures are taken **by value**: the closure sees a snapshot of the captured bindings at the point it is formed, so no aliasing is possible. A scoped closure may only be passed as an argument to a parameter of type `Fn` (and forwarded onward as such an argument). It cannot be stored in a record, array, or `var`, returned, or converted to a function reference; the compiler rejects those uses statically. The rule is a property of the program, not of an optimization.
  - The type is `Fn[...]` in both cases. A scoped closure requires no heap allocation. Capture by value cannot create cycles, since a closure captures only values that already exist; the escape restriction keeps v1 closures allocation-free.
  - *Escape inference (accepted, D2).* Each parameter that receives an `Fn`, including a generic parameter instantiated with one, has an inferred `escapes` flag. It is set when the callee stores, returns or converts the value, or forwards it to an escaping parameter. Calls through an `Fn` value are treated as escaping. A scoped closure may be passed only to a non-escaping parameter, and the error is reported at the call site. Module interfaces record the flags.
  - Module constants may be referenced without capture; bound receivers are not implicit.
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

**Callback purity.** Callbacks to `map`, `filter`, `generate`, and similar may run in any order: sequentially, vectorized, fused, or in parallel. They must therefore be pure, and **every `Fn` is pure by definition** (accepted): a function is pure when it performs no observable I/O and calls only pure functions. C externals are assumed pure by contract unless declared `impure` (§13.1). Purity of Sirius functions is inferred transitively with no surface annotation; an impure function cannot be converted to `Fn`, and the error names the first impure call in the chain. Sequenced effects are written with loops, not callbacks, and concurrent effects with tasks and channels (8.6). Local variables and local mutation are permitted; inputs, explicit context, and captured values are immutable. A parallel operation runs in parallel only when its captured values are flat as well (8.1). Panics are permitted; see 5.6 and 7.6 for how a failing element is reported.

### 5.6 Errors and fatal failures

- **Recoverable errors are ordinary returned values**, normally constructor-based `Result` unions (6.3). `match` must cover every alternative. There is no exception-unwinding mechanism.
- **No propagation operator (accepted, D4).** There is no `?`-style sugar. Absence is handled with `let value = optional else return fallback`; for `Result` unions the form is a refutable binding whose `else` branch must exit and can access the failure payload. Its syntax is open (D14).
- **`Optional[T]`** remains the form for simple absence. Status values or documented numeric sentinels avoid mandatory wrapping of routine operations.
- **IEEE-754 results are in-band:** `0.0 / 0.0` and negative `sqrt` give `NaN`; a nonzero finite value divided by zero gives infinity. No runtime error occurs.
- **Fatal traps** terminate the process instead of returning an error. Integer `//` or `%` by zero, `//` or `%` of the `i64` minimum by `-1`, failed `a[!i]` checks, invalid MIR, out-of-memory, and fatal assertions follow this policy. Process exit may discard live frames, so no cleanup is promised after a trap. A trap in any task ends the whole process (8.6). Integer `+`, `-`, `*`, and negation wrap instead of trapping (6.1).

## 6. Type System

### 6.1 Scalar types

- Statically typed with local inference. Unannotated parameters make a function generic (6.4); annotations are expected at module boundaries for concrete functions.
- Primitives: `i8`..`i64`, `u8`..`u64`, `f32`, `f64`, `bool`, and `string` (section 9). Unconstrained integer literals default to `i64` and floating literals to `f64`.
- **Strict numeric typing:** no implicit promotion between numeric types. Literals may adopt a contextual type. Conversions are explicit: `f64(i64)` rounds to nearest, ties to even; `i64(f64)` truncates toward zero and traps on NaN, infinity, or values outside `[-2^63, 2^63)`.
- **Integer overflow wraps** (defined behavior, two's complement): `+`, `-`, `*`, and unary `-` wrap modulo 2^64 on `i64`. This vectorizes cleanly and keeps results deterministic.
- **Checked and saturating arithmetic** are named functions, not operators (accepted, D18): `checked_add(a, b) -> Optional[i64]`, `saturating_add(a, b) -> i64`, and likewise for `sub`, `mul`, and `neg`. Wrapping stays the operator default.
- **Division (accepted, D7).** `/` is IEEE division on floats and is a compile-time error on integers. Integer `//` rounds toward negative infinity, and `%` satisfies `a == (a // b) * b + a % b`, so a nonzero remainder has the divisor's sign, as in Python. Both trap as listed in 5.6. Truncating division and remainder are the library functions `div_trunc` and `rem_trunc`; `rem_euclid` is also a library function.
- Bitwise `&`, `|`, `<<`, and `>>` operate on `i64`. They are distinct from `|` in type-union expressions and from elementwise `&`, `|`, `~` on boolean arrays.
- Floating-point arithmetic follows IEEE-754, with explicit FMA contraction (7.6). Decimal literals must be correctly rounded (7.6). The scalar and rank-one array `f64` subset is implemented; see the [supported subset](docs/LANGUAGE_SUBSET.md#scalar-floating-point) for current limits.
- `Vec2`, `Vec3`, `Vec4`, `Mat4`, and similar small vector types are ordinary records, not special SIMD registers (7.3).

### 6.2 Structural records

- Records are structural. A constructor's name does not affect the record's type: two records with identical field names and types are interchangeable. (Inside unions an alternative's name is kept; see 6.3.)
- Structurally identical records share a canonical type and deterministic layout, with fields **sorted lexicographically by name**, independent of source order. Record schemas are statically resolved.
- Generic records and type application such as `Vec2[f32]` are part of v1 (accepted, D26).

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
- An `else` arm (accepted, D14) covers every alternative not listed, so it needs no new token. It weakens exhaustiveness checking for future alternatives, so an optional lint can require explicit arms for enums.
- A warning for an `else` arm after all alternatives are already covered is accepted (D14).
- `match` also accepts `Optional[T]` with the built-in labels `Some(value)` and `None` (accepted, D14). `Optional` stays a distinct type; it is not unified with user unions.

**Labeled alternatives.** In a union, the *name of an alternative* is kept alongside its structural payload type. `Meters(value: f64)` and `Feet(value: f64)` are the same record type outside a union, but `Meters | Feet` has two distinct alternatives. A union's identity is the **ordered sequence** of `(label, payload shape)` pairs: duplicate labels are invalid, and reordering defines a different union and renumbers its tags.

**Enums** are shorthand for unions of empty-record constructors, with tags assigned in declaration order (`Red = 0`, `Green = 1`, `Blue = 2`). No implicit integer conversion or ordering is defined:

```sirius
enum Color
	Red
	Green
	Blue
```

`UnionType.index(value_or_label) -> i64` returns the zero-based declaration-order index from a union value, a direct constructor call, or a label name (`Color.index(Green)`). Indices are discriminants, not permanent wire identifiers: inserting or reordering alternatives renumbers them. There is no separate `variant` declaration.

`len(EnumOrUnionType) -> i64` is a compile-time count of the type's
ordered alternatives, not the size or tag of a runtime value. `EnumType.values()`
returns an `Array[EnumType]` containing every enum value in declaration order.
The array has ordinary value semantics; an implementation may share immutable
backing storage as long as updates preserve independent snapshots. The operation
is not defined for payload-bearing unions, since a tag alone cannot construct
a payload. In `len(name)`, an in-scope value binding takes precedence over a
type name. Exported types can be qualified by their module alias. `values` is
a reserved enum member, like `index`.

**Derived enums, unions and type sets.** A type-set alias may select qualified enum
labels (`let Children = Royals.Prince | Royals.Princess`), combine sets using
`|`, or subtract a set (`let Adults = Royals - Children`). For sets originating
in one parent enum or union, order follows the parent's declared labels, independently
of operand order; each resulting type has dense local tags. Repeated selection
of the same constructor is idempotent, subtraction must remove only present
constructors, and empty sets are rejected. Singleton subsets are valid. An
alias does not introduce additional unqualified constructors. As with ordinary
enums and unions, runtime type compatibility is structural over ordered label
and payload sequences. A derived union preserves the exact payload type of
each parent alternative, for example `let Errors = Result.Network | Result.Parse`.
Same-parent union sets may contain heterogeneous payloads; the type of each
corresponding constructor must agree. Combining structurally identical parents
whose selected constructors disagree on positional field order is an error.
Type-set algebra is restricted to subsets of one canonical parent; sets
spanning distinct parents are invalid. Matching names, tag positions or
payload layouts alone do not establish compatibility between different
enum or union types. Existing structural identity rules are unchanged.

A match arm may name a parent-sharing subset, expanding to the intersection
of its labels with the subject type. An empty intersection is invalid.
Existing duplicate and exhaustiveness checks apply to the expanded tags.
Prefer explicitly selected alternatives or named positive subsets in concrete
exhaustive matches. A remainder pattern (`Parent - Handled`), even through a
named alias, automatically includes newly declared alternatives and therefore
weakens exhaustiveness checking across edits, just like a default arm. Reserve
complements for algorithms whose contract intentionally handles the entire
remaining set (for example generic narrowing in §6.4); this is a coding
standard, not a restriction on type-set expressions.
`Children(child)` explicitly binds a value of the named subset type with
its own dense tags and unchanged payload. A binding of a whole subset names
one value, not a list of constructor fields; use an inner match to destructure
it. Qualified individual alternatives may also refer to the same parent if
the label is present in both types. The subject's static type does not change.
Implicit subset widening is not supported or planned. Narrowing is expressed by explicit
subset matching; no dedicated `Subset.from(value)` operation is needed.
Generic type-set patterns (§6.4) allow an ordinary library function to return
an optional narrowed value. If structural identity makes a subject's visible
parent origin ambiguous, a parent-sharing subset arm is rejected rather than
choosing a parent arbitrarily.

Conversions between distinct tagged types require explicit reconstruction
through matching. For enums, an explicit integer conversion may be useful
when the programmer deliberately relies on tag ordering; a future
integer-to-enum conversion must check the destination tag range. No
implicit integer or positional enum conversion is defined.

**Construction and injection**

- A record is implicitly injected when exactly one alternative has its structural type; with several same-shaped alternatives the label must be explicit.
- A direct constructor call keeps its label in a contextually typed `let`, `return`, typed array literal, typed function argument, or `append`/`insert` into `Array[Union]` or `Dict[Key, Union]`. Qualified constructors (`C.Red()`) use the defining constructor's label across re-exports; module qualification never changes type identity.
- Storing a record first erases its constructor name, so no label can be inferred from it later.
- `Length.Meters(data)` accepts any structurally compatible record and builds a new tagged value. It does not relabel an existing tagged union: destructure first.
- Implicit record-to-union injections traverse records, homogeneous arrays, `Optional` payloads, and dictionary values (identical key types); this does not permit conversions between distinct tagged types. Dictionary-key conversion and unrelated record layouts are unsupported.

**Newtypes (accepted, D14).** A union with a single alternative is a nominal wrapper: `let UserId = UserId(value: i64)` style declarations need no new syntax, and layout elides the tag. Its home module is the one that declares it. Conversion is explicit construction and destructuring. Nested patterns are deferred and would desugar to nested matches; the exact form of refutable bindings is open.

**Generic records and unions (accepted, D14, D26).** Records and union aliases take type parameters and are specialized like generic functions:

```sirius
rec Ok[T](value: T)
rec Err[E](error: E)

let Result[T, E] = Ok[T] | Err[E]
```

Identity follows the structural rules applied to the substituted types.

### 6.4 Generics and constraints

Types are inferred, and generic functions specialize for concrete argument types (monomorphization):

```sirius
def norm(p)
	return sqrt(p.x*p.x + p.y*p.y)
```

`norm` works with any compatible record containing `x` and `y`.
Unannotated ("blind") parameters impose no nominal type requirement. Each
instantiated body is checked against the actual argument types and the
operations it performs; unused fields do not need to agree across instances:

```sirius
rec Dog(barking: f64, tail_length: f64)
rec Cat(laziness: f64, tail_length: f64)

def tail_length(animal) -> f64
	return animal.tail_length
```

Named type parameters express relationships between arguments and results,
without replacing implicit structural specialization:

```sirius
def map[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]
	var result = Array[R].with_capacity(len(values))
	for i in 0..len(values)
		result = result.append(callback(values[!i]))
	return result
```

`T` and `R` are inferred by matching the argument types to the declared type
patterns. Repeated occurrences of a named parameter must agree on one
canonical type. Type parameters are local to the function, and may be used in
its annotations and typed constructors. This is static specialization, not
runtime type reflection. Named and omitted parameter annotations may coexist.
Named parameters must be inferable from arguments or explicitly supplied at
the call site. Return annotations are optional for named and blind generic
functions; omitted results are inferred from their concrete bodies. Generic
record and union declarations are described in §6.3.

**Explicit function type arguments and generic type expressions (D26).**
`name[A, B](...)` supplies the concrete types of the named parameters in
declaration order. A type parameter used only in the result or body is valid
when explicitly supplied. Explicit types must agree with the ordinary argument
type checks; omitting the type argument list retains argument-based inference.
Partial type argument lists and result-context inference are separate decisions.

Type parameters and type-set expressions may be used in match patterns.
After substitution of concrete type arguments, `S | T` and `S - T` are
resolved as compile-time type expressions using the same constructor identity,
parent, payload and ordering rules as type-set aliases (§6.3). The expression
is not a runtime value or a dynamic type test. `T(narrowed)` is a whole-subset
binding, and `S - T` is a tag-only pattern covering the complementary set.
The ordinary overlap and exhaustiveness checks apply to the specialized
patterns. Parent provenance must remain available during specialization;
ambiguous origins are rejected rather than inferred from structural equality.

These features permit narrowing to be an ordinary library function:

```sirius
def narrow[S, T](value: S) -> Optional[T]
	match value
		T(narrowed)
			return T?(narrowed)
		S-T
			return T?()

let child = narrow[Royals, Children](royal)
```

This definition requires `S` and `T` to share a parent and `T` to be a
nonempty proper subset of `S`, with identical corresponding payload types.
Existing rules reject subtraction of absent constructors and empty type sets,
so equal or unrelated types are not valid instantiations of this definition.
The two arms partition `S`; the complementary arm intentionally handles every
nonmember of `T`. This is a type-set algorithm, not a default policy for concrete
matches. No special narrowing operation is required. The same rules apply to enums and
payload-bearing unions. Specialization introduces no runtime type reflection
or implicit widening.

- Structural compatibility is checked at compile time. Functions specialize for concrete argument types; implementation-specific caching and layout specialization are described in [implementation](docs/LANGUAGE_IMPLEMENTATION.md#functional-lowering-and-library-representations).
- Constraints are named capabilities such as `Eq`, `Hash`, `Ord`, `Num`, and `Format`. They give early, readable errors and are satisfied **structurally**, by the existence of the required operations, with no `impl` declarations (accepted, D10). `Format` means a type has `str` (section 9).
- Optional annotations support recursion, interfaces, and numeric precision.
- Users cannot override hashing or key equality (accepted, D10): keys are structural (6.5). `str` is customized by an overload `def str(this: T) -> string` on a nominal type (6.5), which interpolation and composite formatting use. Associated types are not planned for v1.
- There is no general row-polymorphic solver and no runtime structural lookup for static values.
- Not supported in v1: polymorphic recursion, and existentials without boxing. Recursive types depend on the boxing rule of 6.6 (D9).
- Open: whether constraints can abstract over uniqueness or ownership (D3).

### 6.5 Operators, equality, and hashing

Operators resolve statically to functions, including generic implementations:

```sirius
let Vector = Vector(x: f32, y: f32)

def __add__(a: Vector, b: Vector) -> Vector
	match a
		Vector(ax, ay)
			match b
				Vector(bx, by)
					return Vector(ax + bx, ay + by)
```

- Arithmetic, comparison, indexing, and iteration support overloading. Ambiguous matches are compile-time errors.
- **Overload homes (accepted, D28).** A user overload of an operator or of `str` must take at least one operand of a nominal type (6.3) declared in the same module. The overload travels with that type, so generic code resolves it the same way wherever it is defined or instantiated. Structural types cannot be overload targets.
- Compiler-recognized primitives support optimized numerical lowering.
- **Equality:** `==` and `!=` compare values of the same static type. Scalars use their usual comparisons (`f64` follows IEEE-754: NaN is unequal to itself, and signed zeros are equal). Records compare fields recursively, optionals compare presence then payload, and tagged unions compare the active label then payload. Nested arrays in records or optionals compare by length and elements. Comparison has no ownership or identity effect.
- **Array equality (accepted, D15):** `Array[T] == Array[T]` is whole-value equality returning a scalar `bool`: equal lengths, then elementwise equality with the element rules above (so `[NaN] == [NaN]` is `false`). Elementwise comparison uses named functions (`equal`, `greater`, and so on).
- **Dictionary equality:** `Dict[K,V]` is an unordered mapping. Two dictionaries of the same type compare equal when they contain equivalent keys and equal corresponding values, regardless of insertion order or storage layout. Equal dictionaries can therefore iterate in different orders. Values compare recursively, as in records (including nested arrays). Key matching uses dictionary key equivalence, not ordinary `==`. Direct and nested dictionary comparison follow the same rule.
- **Dictionary iteration (accepted, D23):** `Dict` preserves insertion order. Replacing the value of an existing key keeps its position; a new key, including one reinserted after deletion, goes to the end. Growth and CoW preserve the order. Iteration observes a snapshot of the value.
- **No equality for functions.** A composite comparison requiring an unsupported equality (for example, a record containing a function) is a compile-time error.
- **Dictionary keys:** `i64`, `bool`, `string`, `f64`, and records, optionals, and tagged unions whose payloads are recursively such keys. Arrays, dictionaries, and functions are not keys. Hashes depend on values and union tags, never identities, and are implementation details, not stable serialized values. Key equivalence differs deliberately from IEEE `==`: all NaNs are one key, and `-0.0` and `+0.0` are the same key, including inside composite keys. Hash algorithms and seed policy are implementation choices (D23). They cannot change lookup or equality; they do not affect iteration order. A fixed seed is not hash-flooding resistant; seeded hashing for untrusted keys remains an implementation/security decision.

### 6.6 Layout and recursive types

Records are inline by default. Physical layout does not affect structural identity or value semantics. Layout annotations (provisional), including `@layout(aos)` for FFI and I/O, are separate from types.

Recursive types are accepted (D9): recursion is through named declarations, not anonymous structural types. The defining module and name identify types within a recursive group. Cycle-closing edges are automatically boxed by a deterministic rule, with diagnostics identifying them; no override annotation in v1. The [boxing and layout strategy](docs/LANGUAGE_IMPLEMENTATION.md#66-layout) is an implementation proposal.

### 6.7 Handles instead of pointers

- Graphs, entity references, and other linked structures use **typed handles** (generational indices) into arrays or pools, such as `Handle[Enemy]`.
- Handles compose with SoA and give stable identity under mutation and reordering. A stale handle (its slot was freed and reused) is detected by its generation counter. Accepted (D20): a handle packs a 32-bit index and a 32-bit generation, and the generation wraps deterministically. Staleness is an ordinary runtime condition, so the index modifiers apply: `pool[!h]` panics on a stale handle, `pool[?h]` returns an `Optional`. A copied pool accepts the same handles as the original. After the copies diverge, a handle created in one may match a different entry in another; this is defined behavior and is not detected.
- Opaque handles for external resources (files, native objects) are a separate, FFI-level mechanism.

### 6.8 Type identity

Type identity is structural across modules and execution modes (subject to the labeled-union and recursive-type rules). Ordinary values have no user-facing runtime type ID, reflection or dynamic typing. Canonical compiler descriptors are described in [implementation](docs/LANGUAGE_IMPLEMENTATION.md#68-type-descriptors-compiler-internal).

## 7. Arrays and Numerics

### 7.1 Arrays and indexing

- `Array[T]` is the core array type. It lives in the core rather than the library because layout, fusion, and SIMD need compiler cooperation. Numerical *operations* stay library-first: standard-library functions over arrays, with compiler intrinsics added only where profiling shows a kernel needs one.
- **Rank is part of the type; sizes are dynamic.** `Array[f32, 2]` is a 2-D array of any shape, and `Array[T]` is shorthand for rank 1. This catches most broadcasting errors at compile time. Static sizes for small fixed shapes are open (section 14).
- Arrays are reference-counted CoW buffers. Rank-1 arrays grow through `append` and `insert` on unique values. `Array[T].with_capacity(n)` creates an empty ordinary array with room for at least `n` elements; `n` is a nonnegative `i64`. Reserved cells are not values, do not contribute to `len`, and cannot be indexed. Negative or unrepresentable reservations trap. Capacity is a storage hint, not part of value identity or a guarantee of preserved capacity across CoW detachment.
- `xs[i]` is a projection that the compiler fuses with surrounding code.

```sirius
a[i]       # Statically proven in bounds
a[?i]      # Optional[T]; None if out of bounds
a[!i]      # Runtime-checked; panics if out of bounds
optional!  # Unbox Optional[T]; panics if absent
```

For `a[?i]` and `a[!i]`, negative indices count backward: `-1` is the final element, `-len(a)` the first, and anything smaller is out of bounds. Empty arrays have no valid indices. The same rule applies to checked CoW writes (`a[!i] = value`), including nested updates, and index arithmetic never overflows `i64`. Plain `a[i]` is accepted only under the static proof rules below.

**Static proof rules (accepted).** Every conforming implementation accepts `a[i]` in exactly these cases:

1. `i` is the loop variable of `for i in 0..len(a)`, and the loop body does not assign `a` as a whole or apply a length-changing operation to it. Element assignment is allowed.
2. `i` is a nonnegative integer literal, and `a` is a `let` binding initialized with an array literal of more than `i` elements.

Plain `a[i..j]` is accepted when the range is `0..len(a)`, or `0..i` or `i..len(a)` with `i` proven by rule 1, or has literal bounds with `0 <= i <= j <= n` on an array literal of length `n` bound as in rule 2. Anything else is a compile-time error that suggests `!` or `?`.

```sirius
let value = a[?i] or 0
let value = a[?i] else return false
```

`or` on an `Optional` selects the fallback on absence, independent of truthiness. The fallback is checked against the expected type `T` and runs only when the optional is absent. Direct constructor calls keep their union label there, so `results.get(key) or Failure(404)` needs no explicit wrapper. Prefix `?` and `!` only modify indexing; postfix `!` unboxes any `Optional`.

Multi-index `a[i, j]` and partial indexing remain possible library extensions through overloading.

**Slices (accepted, D1).** Slices reuse range syntax and the index modifiers: `a[!i..j]` is runtime-checked and panics, `a[?i..j]` returns `Optional`, and plain `a[i..j]` requires a static proof. In checked slices, negative bounds count backward as for element access. After adjustment, `0 <= i <= j <= len(a)` must hold; there is no clamping. A slice is an ordinary copy-on-write value that shares the parent buffer, so it can be stored and returned. It keeps that buffer alive; `.copy()` releases the dependency. Writing to either value while the buffer is shared copies, and the certain-copy diagnostic (8.4) names the slice as the cause. Mutable views and a uniqueness-aware `split` are not in v1. Strings keep `.slice` for now.

### 7.2 Arrays of records and column projection

`Array[T]` is a row-oriented collection; `SoA[T]` is a distinct column-oriented collection of records. Both have immutable value semantics and `len` counts rows. Ordinary `Array[Record]` does not implicitly become SoA. No implicit conversion exists between the two collection types.

```sirius
def sum_mass(particles: SoA[Particle]) -> i64
	var total = 0
	for i in 0..len(particles)
		total += particles.mass[!i]
	return total
```

Field-first access `ps.mass[!i]` reads a cell without gathering a row. Assignment to a mutable root, such as `ps.mass[!i] += delta`, changes only that logical field and preserves snapshots. Row-first access `ps[!i]` gathers a record; `ps.append(p)` and `ps[!i] = p` scatter its fields. Row operations visit the columns, and explicit conversion via row extraction and append transposes the data. Growth and shared writes can also entail copying. SoA is intended for workloads dominated by column operations, not a universally cheaper array representation.

First-class column projection (`ps.mass` as an `Array[i64]`) returns an independent array value sharing the existing column buffer. Reassigning or updating that projected array does not change `ps`; updating `ps.mass[!i]` does not change an earlier projected value. Optional indexing follows ordinary array semantics. Whole-column assignment (`ps.mass = values`) on a mutable root requires an ordinary array of the column element type and traps if its length differs from the collection length. It shares or transfers the incoming backing buffer rather than copying the payload. The length check precedes the replacement. The representations for column sharing, tagged unions and nested arrays are described in the [implementation document](docs/LANGUAGE_IMPLEMENTATION.md#72-soa-representation) (D12, D13). Each top-level record field is a column of its own type, including managed and composite values. Record-valued columns remain ordinary `Array[Record]` rather than being recursively transposed. A field declared as `SoA[T]` can itself hold an explicit nested SoA value. Empty record types currently cannot be used as rows. These operations are implemented for the current acyclic runtime types; segment flattening and ranked storage remain targets.

### 7.3 Small vectors

`Vec2`, `Vec3`, `Vec4` and `Mat4` are ordinary records; no special SIMD register type is exposed. SoA primarily enables SIMD across independent array elements and fused numerical kernels, not just compact storage. Vectorization is a backend decision and must preserve wrapping arithmetic, observable traps and the default floating-point rules (7.6). See [SIMD strategy](docs/LANGUAGE_IMPLEMENTATION.md#73-two-kinds-of-simd).

### 7.4 Functional transformations and fusion

The minimal collection API is:

- `map`: pure elementwise transformation, producing the broadcast shape of its inputs.
- `filter`: pure selection, initially 1D, preserving relative element order.
- `generate`: pure construction from indices and a shape.

```sirius
# Illustrative; multidimensional generate is not implemented.
let doubled = map(values, fn(x) x * 2)
let positive = filter(values, fn(x) x > 0)
let grid = generate((100, 100), fn(i, j) i*i + j*j)
```

The reference intrinsic uses `map_intrinsic(f, a, b, ...)` with a statically
resolved named scalar function (including imported functions and pure C externals),
concrete `i64`, `f64` or `bool` signatures, and at least one rank-one ordinary
array. Scalar and singleton broadcasting follow the arithmetic rules. The
reference spelling is callback-first. The ordinary generic library
`Std.Functional.map(values, callback)` accepts concrete `Fn` values and
constructs its own typed result, including for empty inputs, using named type
parameters (`Array[T]`, `Fn[T, R]` and `Array[R]`). The provisional
`Fn.result_type(callback)` query has been removed; named generic parameters
express the required type relationships.
Broader type-query syntax remains open under D26. Broadcasting
and fusion of library loops remain targets; the renamed intrinsic is retained
as a reference, and `map` is an ordinary identifier.

Callbacks follow the purity rules of 5.5. Results preserve the specified shape and ordering semantics regardless of execution order.

- `where` evaluates its arguments eagerly. Elementwise conditionals retain ordinary conditional semantics.
- Fusion, scheduling, buffer reuse, and parallel execution are optimizations, not observable semantics. They must preserve the eager shape validation and observable trap ordering of the original operations, including intermediate shape mismatches.

### 7.5 Broadcasting and numerical operations

- Dimensions align from the right and must match or have size 1; scalars broadcast to compatible arrays.
- Rank mismatches are compile-time errors where rank is static. Remaining shape mismatches are reported explicitly. Rank-one arithmetic operators trap on incompatible lengths; higher-level checked APIs remain open. A dimension of size one broadcasts to size zero, producing an empty result.
- Matrix multiplication is a separate operation. Conditions require scalar booleans. `&`, `|`, and `~` operate elementwise on boolean arrays.
- Arithmetic operators on arrays are elementwise with broadcasting. Elementwise comparisons use named functions (`equal`, `greater`, and so on); `==` on arrays is whole-value equality (6.5).
- `reshape` and `transpose` preserve value semantics. Arbitrary strided views and advanced indexing are deferred; physical storage choices are implementation details.

| Category | Functions |
| --- | --- |
| Elementwise | `abs`, `sqrt`, `exp`, `log`, `sin`, `cos` |
| Selection | `where`, `minimum`, `maximum` |
| Reductions | `sum`, `mean`, `min`, `max`, `any`, `all` |
| Shape | `shape`, `reshape`, `transpose` |
| Construction | `zeros`, `ones`, `full`, `arange`, `generate` |

Functions accept compatible scalars or arrays. Reductions initially operate over all elements; axis-specific reductions come later. `min`, `max`, `minimum` and `maximum` return NaN if either compared value is NaN and order `-0.0` below `+0.0`. `min` and `max` of an empty array trap; `mean` of an empty float array is NaN (accepted, D18). Their evaluation order is the fixed tree of 7.6.

### 7.6 Determinism

- A **fixed-shape tree over a virtual lane width** is the reduction policy (accepted, D16), to make evaluation order explicit and independent of vectorization. Its purpose is predictable reductions, not a guarantee of matching floating-point bits on every platform.
- **Virtual lane width (accepted, D16):** 8 elements for every element type. A tail shorter than 8 is padded with the operation's identity, which for addition is `-0.0`, so `sum([-0.0])` is `-0.0`. The empty sum is `+0.0`.
- FMA contraction is explicit, not automatic. `fma(a, b, c)` computes the product plus the addend with a single rounding to the operand floating type. Ordinary `a * b + c` rounds each operation separately. `fma` accepts matching floating scalars or arrays, with the usual broadcasting rules and no implicit numeric conversion.
- `@fast` opts a function out of these guarantees (accepted, D17). It applies per function, lexically, with no package-wide default. It drops only the reassociation and FMA-contraction constraints, never traps or integer wrapping, and an inlined callee keeps its own mode.
- `Dict` iterates in insertion order (6.5), so results that depend on that order are reproducible for the same sequence of operations. It is not a sorted order.
- Decimal literals must parse to correctly rounded values in every execution mode.
- When several elements of a vectorized or parallel operation trap, the failure at the lowest element index is reported (accepted, D4). The choice is deterministic.
- Cross-platform bit-identical numerical results are not guaranteed, including results of mathematical C library functions. Strict arithmetic and explicit contraction still apply to Sirius operations. Applications needing bitwise reproducibility across targets must choose and validate appropriate implementations.

### 7.7 Execution independence

Hardware selection, vector width and instruction selection must respect the defined arithmetic and transformation semantics above; platform-specific floating-point library results may differ. See [CPU targeting](docs/LANGUAGE_IMPLEMENTATION.md#77-cpu-targeting) for the backend strategy.

## 8. Memory and Concurrency Model

### 8.1 Ownership and parallelism

Values are independent; sharing and copy-on-write are invisible except through performance and diagnostics. Ordinary backing buffers use reference counting; inline aggregate values are not separately counted. A missed uniqueness proof is not a program error. Nested updates preserve value semantics whether or not a buffer can be reused.

**Thread confinement (accepted for v1, D5):** ordinary buffers are thread-confined: reference counts are non-atomic, and a buffer belongs to one task at a time. Implicit parallel transformations (`map`, `filter`, `generate`) initially accept only flat element, result and captured-value types with no managed children. Managed callback temporaries remain thread-local and cannot escape. Operations over managed types run sequentially with a performance diagnostic, not an error. Widening these rules is a separate decision. Tasks and channels (8.6) cross thread boundaries only by *move* or by *freeze* (8.5). See [implementation strategy](docs/LANGUAGE_IMPLEMENTATION.md#81-strategy-lenient-with-optional-strictness).

### 8.2 Deterministic lifetimes

Owned values use scope-based deterministic drop; there are no finalizers, so exact drop timing is not observable. No tracing GC is needed because values cannot form mutable shared cycles. Allocation strategy (stack, arena or heap) is a compiler choice that is never visible in the language, and is distinct from library pools (`Pool[T]`, §6.7). There is no region syntax and no lifetime syntax (D21).

Because drop timing is unobservable, no language feature may depend on it. Channel closing (8.6) is therefore explicit. See [ownership implementation proposals](docs/LANGUAGE_IMPLEMENTATION.md#82-ownership-of-everything-else).

### 8.3 Parameter conventions

Parameters are immutable in source. The compiler infers borrowed or consumed conventions without changing value semantics; consumption permits reuse when the caller gives up its value. Conventions belong in module interfaces (§11).

**Accepted (D3):** infer conventions per specialization, including recursive groups. `Fn` values have a fixed borrowed convention, with adapter copies when required. An edit that adds a caller copy should be diagnosable. Explicit exported convention annotations remain open. See [inference strategy](docs/LANGUAGE_IMPLEMENTATION.md#83-parameter-conventions).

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
- `@inplace` on a function or loop overrides locally: any certain copy or unproven mutation site inside it is a compile error (accepted, D19).
- A debug-build **copy tracer** reports implicit copies above a size threshold, with counts and locations.
- **Default warning policy (accepted, D19).** A certain copy of a dynamically sized array inside a loop always warns, because it is the quadratic-time pattern. Elsewhere a certain copy warns only above a per-package size threshold (default 4 KiB for statically known sizes).

### 8.5 Shared data

`Shared[T]` is the opt-in shared-ownership type for frozen immutable data, readable from any thread. Cycles are impossible because the contents are frozen. Reading through it borrows; storing or dropping a shared handle manages shared ownership. Atomic RC and the treatment of nested frozen buffers are proposed implementation choices (D5), described in [implementation](docs/LANGUAGE_IMPLEMENTATION.md#85-shared-data).

**Freezing (proposed, D5).** A value used by more than one task is *frozen*: its reachable buffers are marked shared and their reference counts become atomic. A write through a frozen buffer follows ordinary CoW: it copies unless the writer holds the only reference. Moves and sends freeze a value when it is not uniquely owned or the sender keeps using it (8.6); `Shared[T]` is the explicit, typed form. Freezing is a one-way mark per buffer, so it is O(1) for flat buffers and proportional to the number of nested buffers otherwise. The copies and freezes it causes are reported by the diagnostics of 8.4 (for example, *this send freezes 4 MB because `a` is used again on line 14*). Freezing never changes what a program means.

### 8.6 Tasks, scopes, and channels (proposed, D5, D35)

Concurrency has three parts: **scopes** bound lifetimes, **tasks** run functions concurrently, and **channels** carry values between tasks. There is no shared mutable state, no lock or atomic in the surface language, no `async`/`await` and no future type. Waiting is an ordinary blocking call, so concurrency adds no function coloring beyond the purity already inferred (5.5). Implicit parallel transformations (5.5, 7.4, 8.1) are unaffected and keep their own rules.

```sirius
import Std.Concurrency alias C

def load(ctx: {path: string, out: C.Chan[Chunk]}) -> i64
	var count = 0
	for chunk in read_chunks(ctx.path)
		ctx.out.send(chunk) else break
		count += 1
	ctx.out.close()
	return count

def main() -> i64
	let chunks = C.Chan[Chunk](8)
	var total = 0
	with C.scope() as s
		let loader = s.spawn(load, {path = "level.dat", out = chunks})
		while true
			let chunk = chunks.recv() else break
			total += process(chunk)
		return total + loader.join()
```

**Scopes**

- `with C.scope() as s` opens a scope whose lifetime is the block. Leaving the block by any path (normal end, `return`, `break`, `continue`) first waits for every task spawned in it, including tasks never joined; their results are discarded. A task never outlives its scope.
- `with` accepts only scope values in this proposal. The scope handle `s` cannot be stored, returned, captured by a closure or sent to a task. A task that needs subtasks opens its own scope.
- Scope exit is a scheduling point (8.7).

**Tasks**

- `s.spawn(f)` starts a zero-parameter function and `s.spawn(f, ctx)` starts a one-parameter function applied to the context `ctx`; both return `Task[R]`, where `R` is the result type. A pure `Fn[R]`, including a scoped closure, is accepted by the first form. This is the one place a scoped closure may be stored, and only for the lifetime of its scope; captures are by-value snapshots, so nothing aliases. An impure function cannot become an `Fn` (5.5), so effectful tasks are named functions passed with a context, possibly an empty record.
- `spawn` never blocks the caller and does not say when the task starts (8.7).
- The context and the result cross the task boundary as values. They are moved when uniquely owned and the sender no longer uses them, and frozen otherwise (8.5).
- `t.join()` waits for the task and returns its result; repeated joins return the same value. `Task[R]` is a typed generational handle in the sense of 6.7, so it can be stored in arrays and records. Using it after its scope has ended is a detected stale-handle condition and traps.
- There is no forced termination. Cancellation is cooperative, for example by closing a channel.
- `spawn` and `join` are pure when the spawned function is pure.

**Channels**

- `C.Chan[T](capacity)` creates a bounded FIFO channel; `capacity` is a nonnegative `i64`, and 0 is a rendezvous. `C.Chan[T].unbounded()` is the explicit opt-in for an unbounded queue, because unbounded buffering hides a memory cost (principle 5).
- `send(v) -> bool` waits while the channel is full and returns `false` without delivering when it is closed. `recv() -> Optional[T]` waits while the channel is empty and open, and returns `None` only when it is closed and drained. `try_send` and `try_recv` never wait. `close()` is idempotent. Sending to a closed channel is an ordinary runtime condition, not a trap.
- Messages are values. A send moves or freezes (8.5), so the receiver never observes a later change by the sender. Any value type may be sent except scoped closures and scope handles; function references and channel handles may be sent, for example a reply channel inside a request.
- Order: FIFO per channel, each message goes to exactly one receiver, and messages from one sender arrive in the order sent. Several senders or receivers interleave arbitrarily.
- **Close is explicit.** It is never inferred from drops or task completion, because drop timing is unobservable (8.2). A channel that nobody closes keeps its receivers waiting.
- `Chan[T]` is an opaque handle: copies denote the same channel. With external resource handles (6.7), it is the only place identity exists. It has no equality or hashing. All channel operations are impure.

**Effects and determinism**

- A scope is *pure* when every function spawned in it is pure and it uses no channel. Its reference semantics is sequential: each task runs to completion at its `spawn`, in spawn order, and `join` returns the result. Every conforming implementation produces exactly the reference results for any scheduling policy, including a single thread. Pure scopes may appear inside `Fn` bodies, so fork-join code composes with `map` and the other higher-order functions:

```sirius
def both[A, B](f: Fn[A], g: Fn[B])
	with C.scope() as s
		let a = s.spawn(f)
		let b = s.spawn(g)
		return {first = a.join(), second = b.join()}
```

- Effectful scopes have no sequential reference: interleavings are unspecified under every scheduler. An interpreter may use a seeded deterministic scheduler for replay (13).

**Failure**

- Traps are fatal to the whole process (5.6); there is no cross-task unwinding. Recoverable failures travel as `Result` values through `join` results or messages.
- In a pure scope the reported trap is the one the reference execution hits first, so a trap in a later task is held until every earlier task has completed or trapped (extends D4 and 7.6). In an effectful scope which trap is reported is unspecified.
- **Deadlock.** When every live task is blocked in `join`, scope exit, `send` or `recv`, and nothing external such as a timer or I/O can wake any of them, the runtime traps with a diagnostic naming the blocked operations. Detection is best effort: a task inside native code (13.1) counts as running.

Open details (D35): `select` over several channels, timeouts, scope-level cancellation, separate sender and receiver types, `for` iteration over a channel (depends on the iteration protocol), tasks that return no value (depends on the unit-type gap), the capacity argument (depends on default arguments), and the closure forms accepted by `spawn`.

### 8.7 Scheduling (proposed, D34)

Scheduling is implementation policy, not language semantics. This section states what a program may rely on. Everything else may differ between targets and releases and may change without notice: how many threads run tasks, which runnable task starts next, queue discipline, stack sizes, and whether a task runs on an OS thread, a pooled thread or a lightweight thread.

- **Thread budget.** The scheduler runs at most as many tasks at once as the target has available hardware parallelism, or a build or run-time setting outside the language (D32). The language exposes neither the budget nor thread identity, so a program cannot observe them and library code must not let results depend on them (7.6).
- **Start may be delayed.** `spawn` records a runnable task and returns. While all threads are busy the task waits for a free one. Tasks may start in any order and long after being spawned; a program may assume a task will run, never that it has started.
- **Blocked tasks do not use the budget.** A task waiting at a scheduling point gives up its slot so other tasks, including ones that have not started, can run. Scheduling points are `join`, scope exit, `send` and `recv` when they wait, `try_send` and `try_recv`, `sleep`, and task completion. How a waiting task is held (parked thread, suspended stack or continuation) is policy. Consequently a program that cannot deadlock with unlimited threads cannot deadlock merely because threads are scarce.
- **Progress, not fairness.** Every runnable task eventually runs, provided running tasks eventually reach a scheduling point or finish. A task that computes without reaching one can hold its slot and starve queued tasks; a budget of one makes this visible. No priorities, affinity or time slicing are promised.
- **Meaning does not depend on the budget.** Pure scopes give identical results for every budget, including one. Effectful programs have unspecified interleavings under any scheduler, so a program that is correct under all interleavings is correct under all budgets. A single-threaded interpreter or a seeded deterministic scheduler is a conforming policy.
- **Native calls are opaque.** A task inside an `extern C` call (13.1) counts as running even if the native code blocks, so blocking natives can reduce effective parallelism. Declaring blocking externals is open (D34).
- **Costs stay visible.** Tools may report tasks that waited long for a thread, and parallel operations that fall back to sequential execution (as 8.1 already does for managed types).

## 9. Strings

Strings are immutable, validated UTF-8 values with CoW storage; the type is `string`. Invalid data cannot exist as a `string`. Raw bytes are `Array[u8]` (accepted, D22), with `string.from_utf8(bytes) -> Optional[string]` for validation and `.to_bytes()` for the reverse; no separate byte-string type exists.

- **No `s[i]` returning a character.** The error message points users to `.chars()`.
- Slicing and `find` use byte offsets, checked at code point boundaries.
- `byte_at(i)` returns `Optional[u8]` holding the unsigned UTF-8 byte at zero-based index `i` (`None` when out of bounds). This is accepted (D22). Integer literals adopt `u8` from context in comparisons, and `i64(b)` converts explicitly. Byte-oriented operations are distinct from Unicode-aware ones.
- `.bytes()`, `.chars()`, and `.graphemes()` are iterators.
- Unicode tables (case folding, normalization, grapheme segmentation) live in separate modules, linked only when used. The compiler knows only about literals and interpolation. Core ships UTF-8 validation, `.chars()`, `.bytes()`, and ASCII case operations; case folding, normalization, and grapheme segmentation go in `Std.Unicode.*` (accepted, D22).
- The library provides concatenation, comparison, searching, slicing, splitting, joining, replacement, and explicit formatting.

### String interpolation

`f"..."` and `f'...'` interpolate `${expr}`; ordinary strings stay literal. Expressions are arbitrary Sirius expressions, evaluated once from left to right. String results are inserted unchanged and all other results are converted with `str()`, so interpolation desugars to `str` calls. The result is an ordinary immutable string.

```sirius
let name = "Alice"
let numbers = [1, 2, 3]
let message = f"Hello ${name}; numbers: ${numbers}"
let literal = f"Braces: {x}; marker: \${name}"
```

`str()` is defined for every type, including scalars, records, arrays, dictionaries, optionals, and tagged unions. Composite values format recursively, with embedded strings quoted and escaped, whereas `str(string)` returns the string unchanged. Custom representations use ordinary functions returning strings, not inline format specifiers. Only `${` begins an interpolation; other braces and dollar signs are literal, and `\${` produces a literal `${` in both ordinary and interpolated strings. An unescaped `${` in an ordinary string is still literal, but warns by default; strict warning mode promotes it to a compilation error.

**Further proposals and open details.** Lower interpolation as one n-ary concatenation of the evaluated parts, avoiding quadratic intermediate allocations from chained concatenation. The lexical treatment of nested quotes, braces inside interpolation expressions, and newlines inside `${...}` needs specification. Whether function values are an exception to the general `str()` rule is open; one proposal is to reject their interpolation with a diagnostic at the interpolation site.

## 10. Standard Library

**Test for a small core:** `Dict` and `Set` must be writable in the language itself. That requires generics with monomorphization, constraints for `Hash` and `Eq`, a raw buffer intrinsic that the library wraps safely, and in-place mutation of unique values.

**Planned contents**

- Collections built on arrays: `Dict`, `Set`, `Deque`, and `Heap`. Rank-1 `Array[T]` plays the role of Python's list. `Dict` preserves insertion order; dictionary key and equality rules are in 6.5.
- `Std.Functional`: `fold` and friends (`count_if`, `any`, `all`, `find_index`, `partition`, `enumerate`, `map_with_context`), written as ordinary functions over loops.
- `Std.Numeric` and math: matrices and vectors, quaternions, explicitly seeded deterministic random number generators, FFT, and linear algebra.
- `Std.Filesystem`, I/O, and time. Filesystem failures are returned as `Result`-style unions.
- `Std.Concurrency`: scopes, tasks and channels (8.6). Fork-join helpers such as `both` are ordinary library code over them.
- Handles and pools (`Pool[T]`, `Handle[T]`).
- Optional string-related modules, linked only when used.

**Prelude (accepted, D24).** Only compiler-known names are available without an import: scalar types and conversions, `len`, `print`, `str`, `Array`, `Dict`, and `Optional`, plus `abs`, `min`, and `max`, which Python users expect everywhere. Everything else is imported. Whether `Result` joins the prelude, now that generic unions are accepted, is open.

## 11. Modules

```sirius
import Math.Stats alias Stats

export let DEFAULT_LIMIT = 100

export def process(data)
	return Stats.mean(data)
```

**Target module semantics (accepted design, not yet fully implemented):**

- One module per source file, named from its path relative to a source root (`Math/Stats.sirius` is `Math.Stats`). Case-sensitive names must resolve unambiguously; optional `namespace` declarations are deferred.
- `import Math.Stats alias Stats` provides qualified access. Declarations are private by default; `export` makes them public, and `export Alias.member alias Name` re-exports a public member under a chosen name (omitting `alias Name` keeps the original name). Namespace-wide re-exports are deferred. There are no wildcard imports and no runtime module objects.
- **The module body is a compile-time program.** Ordinary top-level statements execute sequentially in the compiler's MIR interpreter, including `let`, `var`, assignment, `if`, `for`, `while` and calls to ordinary Sirius functions. The result is a set of declarations and immutable constants to compile, not executable runtime initialization code. Functions have no special `comptime` declaration form: a function may run during module evaluation and also be compiled for runtime use, subject to the operations available in each context. The complete rule set is in 11.1.
- **Conditional declarations.** Executing a `def`, `rec`, `enum`, type alias or other declaration at module scope registers it in the module environment; declarations in unexecuted branches do not exist. This also applies to declarations nested under top-level control flow. Different branches may introduce the same name or distinct names, provided the *executed* declarations form a valid module. Introducing the same module name twice along an executed path is an error (overloads are distinct entries, 11.1 rule 9). Declarations may not appear inside loops (11.1 rule 6).
- **Checking and resolution.** All source must lex and parse, including inactive branches. Top-level expressions and statements are type-checked as they execute; inactive branches do not have their bodies type-checked merely because they occur in the source. Runtime function bodies are resolved, specialized and checked against the *completed* module environment, so forward references and mutual recursion between selected declarations remain possible. A top-level expression can call only definitions already made available by execution or imports. The final module must type-check; exported interfaces must be valid. Rules 4, 5 and 12 to 14 of 11.1 fix the exact timing.
- **Compile-time bindings.** Module-level `var` bindings are temporary state for module evaluation and cannot be exported or accessed as mutable runtime globals. `export let` publishes a frozen result of module execution. Compiled functions can refer to these immutable module constants without capturing local state. Ordinary Sirius value semantics apply during compilation (11.1 rules 10, 11 and 15 to 20).
- **Imports.** Imported modules are evaluated before their dependents, in import-statement order (11.1 rule 1). For v1, imports remain statically resolved, acyclic and independent of statement order; conditional imports are not yet specified. Structural records stay compatible across modules; generic specialization uses the defining declaration and canonical concrete types.

**Compiler arguments (accepted, D28).** `compiler_arguments() -> Array[string]` is a compile-time-only builtin returning arguments explicitly supplied for the package being compiled, or an empty array if none are supplied. It does not expose the compiler's own flags, source paths or executable arguments. Runtime program arguments are supplied separately through the entry function parameter; `compiler_arguments()` cannot be called by runtime-compiled code. It may be called only directly in module-level code, never inside a function body; its value is passed to helpers as an argument (proposed, 11.1 rule 21). Arguments are immutable, explicit build inputs, so changing them must invalidate affected compile-time results and interfaces. Package argument-passing and command-line syntax belong to D32.

```sirius
import Std.CLI alias cli

# Std.CLI parsing API is illustrative; it is ordinary library code.
let flags = cli.parse(compiler_arguments())

if flags.use_simd
	export def dot(a: Array[f64], b: Array[f64]) -> f64
		return simd_dot(a, b)
else
	export def dot(a: Array[f64], b: Array[f64]) -> f64
		var result = 0.0
		for i in 0..len(a)
			result += a[!i] * b[!i]
		return result
```

Only one `dot` is defined by this module execution. The unselected definition is not checked as a runtime function, and consumers compile against the selected signature and implementation.

**Effects and reproducibility.** Module execution is pure by default: it may call ordinary pure Sirius code, but not perform I/O or use hidden environmental state. `compiler_arguments()` is permitted because its value is an explicit build input. Effectful compile-time operations require an explicit per-package opt-in and must be supported by the interpreter; this does not implicitly enable executing native C. The v1 effect set and who may grant it are in 11.1 (rule 25). The exact build-system controls and tracking of other permitted effects remain open (D32). Compilation must track supplied arguments and imported compile-time dependencies; results that affect exported constants, types or declarations affect interface fingerprints (D31).

**Limits of declaration generation.** Conditional declarations select from definitions present in source. Constructing arbitrary new declaration names, syntax or type definitions programmatically is not implied by module-level execution; compile-time type values and generated declarations are future, separately designed extensions (D26, D28). 11.1 lists the full v1 exclusions.

**Separate compilation (deferred).** Module interfaces preserve exported types, signatures, layouts and inferred conventions. Libraries carry exported generic definitions as packed AST bundles for downstream specialization, with the declaration context and dependencies needed to resolve them. Compiled libraries also provide registration hooks for their contents so the compiler and interpreter can use compiled implementations; the interpreter requires adapters between its values and the compiled Sirius ABI. Proposed interface and implementation fingerprints (D31) distinguish changes that require dependent recompilation from private implementation changes. The AST bundle format, registration mechanism and ABI details remain open; see [language implementation](docs/LANGUAGE_IMPLEMENTATION.md#compiler-and-backend-plan).

### 11.1 Compile-time execution rules (proposed, D28)

These rules complete the module-evaluation semantics above. They are **proposed**. Where they are stricter than the accepted text (declarations in loops, where `compiler_arguments()` may be called) the stricter rule is intended to replace it. The aim is that evaluating a module is a pure function of its source, its package arguments, its dependencies' interfaces and any explicitly granted effect inputs.

**Order and checking**

1. Imported modules are evaluated first, each once, in import-statement order wherever the imports appear. Then the module body runs top to bottom.
2. A module's evaluation depends only on its source, its package arguments, its dependencies' interfaces and granted effect inputs. An importer cannot influence an imported module's evaluation.
3. Module-level statements are declarations, `let`, `var`, assignment, `if`/`elif`/`else`, `for`, `while` and expression statements (including calls that trap, rule 24).
4. Each statement is checked immediately before it executes. A compound statement's header (condition or iterable) is checked on entry and each block on its first entry. Top-level code sees only names already registered at that point.
5. All source must lex and parse, including inactive branches. Only code that executes is type-checked.

**Declarations and names**

6. A declaration may appear only at the top level or inside a module-level `if`/`elif`/`else` chain (nested chains included). A declaration inside a `for` or `while` body is a parse error, even if the loop would run once or never. This removes duplicate-name failures that depend on loop counts.
7. A `let` or other declaration directly in a module-level `if` chain registers in module scope, private unless marked `export`. A `var` is local to its block, and a `let` in a loop body is block-local.
8. Registration is monotonic: declarations are added, never replaced, removed or shadowed.
9. Registering the same name twice on one executed path is an error, keyed on the name and its overload key. Overloads for different nominal types in one module (`__add__`, `str`) are distinct entries (6.5).
10. A module-level `var` exists only during evaluation. Functions cannot read it and it cannot be exported; the error names the variable.
11. A top-level `let` is a constant visible to every function in the module, including functions defined earlier in the file.

**Resolution consistency**

12. A function called during evaluation needs every transitive callee already registered and every module constant it reads already evaluated. Otherwise the error says what is not yet defined at compile time.
13. Each name, operator and `str` resolution made inside a function that runs at compile time is recorded. If a later registration would change any of them, the compiler reports an error naming that declaration, so final runtime checking never contradicts what was executed.
14. A resolution or inference result is valid only for the environment in which it was made. An implementation must not reuse one across a registration that could change it.

**Constant values**

15. Supported constant values are `i64`, `f64`, `bool` and `string`; records, enums, unions and optionals; arrays and nested arrays; `SoA`; and noncapturing named function references. Pure scopes evaluate sequentially by their reference semantics (8.6).
16. Not supported: scoped closures, channels, handles, effectful scopes and anything that refers to native state.
17. Constants are immutable values with ordinary value semantics; mutating a copy detaches it. They can be shared across tasks without freezing (8.5).
18. `Dict` constants are allowed only once the implementation iterates in insertion order (D23). Until then they are rejected.
19. Floating-point constants are bit-exact. Compile-time evaluation supports `+ - * /`, `sqrt`, `fma`, `abs`, `min`, `max` and comparisons. Functions whose results are not correctly rounded across libraries (`sin`, `exp`, `pow`) are not compile-evaluable in v1.
20. A configurable per-constant size cap turns an oversized table into a diagnostic rather than a huge data section.

**Context-sensitive operations**

21. `compiler_arguments()` may be called only directly in module-level code, not in function bodies. Its value is passed to helper functions as an argument. No function becomes compile-only, and library code never has to decide whose arguments apply.
22. Operations that exist only at runtime are not compile-evaluable: file I/O (outside the granted effects, rule 25) and every `extern C` call, pure or impure. Reaching one during evaluation is an error that names the first such call in the chain. It is reported at the point of use, not at the definition, like the purity errors of 5.5.
23. `inline C` and `extern C` declarations may be registered, including under a condition, but are never executed (13.1). A module that merely contains them remains evaluable.

**Effects, diagnostics and limits**

24. Evaluation is pure: no `print` and no I/O. Failure is reported by a trap (5.6). A dedicated assertion form with a message is proposed, but its syntax is open.
25. Effects are granted in the package manifest of the *consuming* package, per dependency (D32). A dependency cannot grant itself any. v1 permits only `read_text`, rooted in the package directory, and file content hashes enter the interface fingerprints. Writes, network, environment, clocks and randomness are excluded.
26. A trap, failed assertion or exceeded limit during evaluation is a compile error that reports the module, the statement and a Sirius call stack. Evaluation of that module stops and its dependents are not compiled.
27. Limits (step fuel counted in MIR instructions, never wall-clock time; call depth; memory; constant size) apply per module evaluation, are configurable per package, and default well above the interpreter's current guards. An exceeded limit names itself and never truncates silently.

**Interfaces and tooling**

28. A module's interface is its evaluation result: the exported declarations with their signatures, and the values of exported constants. Interface fingerprints (D31) include these together with the arguments and effect inputs that produced them.
29. Checking takes an argument set. Results are cached by source hash, arguments, dependency interface hashes and effect inputs.
30. If branches export the same name with different signatures, a lint reports it (default warning).
31. Optimizers may prune function-level `if` conditions on constants, but both branches are always type-checked, so no semantics depend on pruning.
32. Every compile-evaluable function must give identical results in the interpreter and in native code. Differential tests enforce this (13).

**Out of scope for v1:** generated names, syntax or types and type values; conditional imports; declarations in loops; executing native C; replacing or shadowing registered declarations; compile-time reflection; effects beyond `read_text`; compile-time blocks inside functions and "must be constant" assertions, which wait for value parameters (D11, D26).

## 12. Python Familiarity

What Python users will expect, and what Sirius provides:

- Lists (rank-1 `Array[T]`), dicts, sets, and strings as value types.
- f-strings, `for x in xs`, and named record destructuring. Draft 0.1 promised comprehensions and tuple unpacking; both are dropped (accepted, D6). Scoped closures (5.5) make `map` and `filter` with captured locals as direct as a comprehension, and named-record destructuring (5.2) replaces tuples.
- A REPL and a fast debug backend. This matters more for adoption than any type system feature. The MIR interpreter (§13) is the natural basis.
- Hot reload for game development, as a design constraint on the debug backend.

**Deliberate differences:** static types; `let`/`var` bindings and immutable parameters; tab-only indentation with no colons; `${expr}` interpolation instead of `{expr}`; `rec` constructors and structural records instead of classes; non-escaping lambdas; wrapping integers instead of bignums; `//` for integer division, with `/` rejected on integers; no `s[i]` on strings; no aliasing.

## 13. Execution model

Native compilation and eventual interpretation must share the same typed MIR value semantics. A simple unoptimized interpreter should serve as the reference for differential testing, and support a REPL. Native and interpreted code should eventually interoperate. At compile time, the compiler incrementally checks and interprets top-level Sirius statements using the same MIR semantics, registering selected declarations for subsequent whole-module resolution and native compilation (11, D28). This does not require interpreting unselected function bodies, or a second expression evaluator; declaration registration is a compiler operation, not a runtime effect. Pure execution is the default, with an explicit per-package opt-in for supported effects. Tasks and channels (8.6) are part of the shared MIR semantics; an interpreter may run all tasks on one thread or under a seeded deterministic scheduler (8.7).

The compiler pipeline, backend requirements, bootstrap and implementation milestones are maintained in [language implementation](docs/LANGUAGE_IMPLEMENTATION.md#compiler-and-backend-plan).

### 13.1 C interop (D33)

```sirius
inline C """
    #include <math.h>
    static bool is_even(int64_t x) { return x % 2 == 0; }
"""

extern C def sqrt(x: f64) -> f64
export extern C def is_even(x: i64) -> bool
extern C impure def clock_ms() -> i64
```

`inline C` introduces module-level raw C source. `extern C def` declares a
native function with explicit parameter and result types; the symbol has the
same spelling in C. Normal Sirius visibility, qualified imports and call typing
apply. Native code is a trusted extension, not inspected by Sirius. The initial
boundary supports `i64`, `f64` and `bool` as C `int64_t`, `double` and `bool`.
String conversions and their lifetime and NUL policy, opaque types, records and
borrowed buffers require separate ABI decisions. There is no implicit ownership
transfer or callback ABI in the initial boundary.

**Purity contract.** An external C function declared without `impure` is assumed observationally pure.
Results depend on explicit
arguments and the fixed execution environment; temporary allocation and local
mutation are allowed, but externally observable I/O, hidden state changes,
retention or mutation of Sirius-owned memory, and changes to the caller's
rounding mode or trap configuration are outside the contract. C math may set
`errno` or floating-point status flags, but these must not be observable by
Sirius code.
Native code must not expose such effects through pure externals. It must be
safe to reorder independent calls and run them concurrently where the ordinary
language permits. Violating the contract is outside Sirius's guarantees; the
compiler does not verify C bodies, and no call count or effect order is promised.
Purity does not imply totality, termination or absence of traps; speculative
execution and duplication still require their own justification.

**Impure externals (accepted, D33).** `extern C impure def` declares a function that may perform I/O, read clocks or keep hidden native state. Calls run in program order and are never reordered, duplicated or removed. A Sirius function that calls one is impure, so it cannot become an `Fn` or run during pure compile-time evaluation. The rules on Sirius-owned memory, rounding mode and trap configuration still apply.

Native C must obey the declared ABI and memory rules. Native source and Sirius
runtime symbols share a C translation unit in the initial implementation;
use non-conflicting names and do not alter generated-code or runtime contracts.
Embedded C remains native-only: module evaluation may register `inline C` blocks
and `extern C` declarations for subsequent native compilation, but cannot execute
those C functions. Interpreted execution of runtime code depending on these
native declarations remains unsupported until explicit interop is designed. A
compile-time effects opt-in does not bypass this restriction. Numerical results
need not match across C libraries or hardware platforms.

## 14. Decisions

IDs (D1 to D35) are stable references. **Accepted** entries are settled design, not a statement that they are implemented. **Proposed**, **Open** and **Deferred** entries are not settled.

**Language semantics**

- **D1 Slices.** *Accepted (7.1):* copy-on-write slice values, with negative bounds in checked forms. Open: string range slices, open-ended ranges, and a later `split`.
- **D2 Closures.** *Accepted (5.5):* scoped closures capture by value; escape flags are inferred per parameter. Deferred: escaping closures, their cost model, and consumed captures.
- **D3 Uniqueness polymorphism.** *Accepted (8.3):* inference per specialization, a fixed-point rule for recursion and a borrowed convention for `Fn` values. Open: explicit convention annotations at exported boundaries.
- **D4 Error propagation.** *Accepted (5.6, 7.6):* no `?` operator; refutable `let ... else` with access to the failure payload; a parallel trap reports the lowest element index. Open: the binding syntax.
- **D5 Concurrency.** *Accepted for v1 (8.1):* thread-confined counts and flat-only implicit parallel transformations. *Proposed (8.5, 8.6):* structured scopes, tasks and bounded channels with no shared mutable state; values cross tasks by move or freeze; pure scopes are deterministic and add no function coloring. Deferred: widening the flat-only rule for implicit parallel transformations, and the atomic-RC representation of frozen buffers.
- **D6 Comprehensions and tuples.** *Accepted (5.2, 12):* neither is included.
- **D7 Integer division.** *Accepted (6.1):* `//` and `%` floor as in Python; `/` is float-only.
- **D8 Multiple assignment.** *Accepted (5.2).*

**Types and layout**

- **D9 Auto-boxing rule.** *Accepted (6.6).* Open: the diagnostic format.
- **D10 Constraints.** *Accepted (6.4):* structural satisfaction, no user-defined hashing or key equality, no associated types in v1. Open: constraint syntax and how much constraints add to inference.
- **D11 Static array shapes.** *Accepted:* sizes are not part of the type in v1; small fixed shapes are records. Rank as a value parameter (`Array[T, N]`) waits for value-parameter support.
- **D12 Sum types in SoA.** *Deferred:* keep the implemented representation (7.2).
- **D13 Nested arrays in records.** *Deferred:* keep the implemented representation (7.2).
- **D14 Unions and patterns.** *Accepted (6.3):* newtypes, `Some`/`None`, `else` arms, and generic records and unions. `Optional[T]` stays distinct. Deferred: nested patterns. Open: recursive unions beyond D9 and the refutable-binding syntax.
- **D15 Array equality.** *Accepted (6.5).*

**Numerics**

- **D16 Virtual lane width.** *Accepted (7.6).*
- **D17 `@fast` scope.** *Accepted (7.6):* per function, with no package-wide default.
- **D18 Numeric edge cases.** *Accepted (6.1, 7.5):* named checked and saturating functions, and the `min`/`max`/`mean` edge rules. Open: other floating-point edge behavior beyond IEEE-754.

**Memory and diagnostics**

- **D19 Copy warnings.** *Accepted (8.4).* Open: the threshold mechanism.
- **D20 Handles.** *Accepted (6.7).*
- **D21 Regions.** *Removed (8.2):* regions are not part of the language. Allocation strategy is compiler-internal and never visible. The `with` keyword is reused for task scopes (8.6).

**Strings and library**

- **D22 Strings.** *Accepted (9).*
- **D23 Dict order and hashing.** *Accepted (6.5):* insertion-ordered `Dict`, no separate `OrderedDict`, no user-defined hashing. Open: seed policy and collision resistance.
- **D24 Prelude contents.** *Accepted (10).* Open: whether `Result` is included.

**Syntax**

- **D25 Multi-line lambda bodies.** *Accepted:* not supported. Use a nested `def`.
- **D26 Generic syntax.** *Accepted (6.3, 6.4):* generic functions, records and unions; `Name[a, b]` parses as a subscript with a comma list, and name resolution chooses between type application and indexing. Open: partial type argument lists, result-context inference, value parameters and broader compile-time type expressions.
- **D27 Tab handling.** *Accepted (4).*
- **D28 Compile-time module execution and overloads.** *Accepted (6.5, 11, 13):* ordinary module-level code executes in the MIR interpreter; executed branches determine declarations and constants, while unselected function bodies are not checked; final runtime functions resolve against the completed module. `compiler_arguments() -> Array[string]` is a compile-time-only, package-scoped build input, distinct from runtime entry-function arguments. Pure execution is the default, with an explicit per-package opt-in for supported effects; overloads belong to nominal types. No special compile-time block or function syntax is required. *Proposed (11.1):* evaluation order, declaration placement and scoping, resolution freezing, constant value classes, lexical `compiler_arguments()`, limits and failure reporting, and interface contents. Open: arbitrary generated declarations, compile-time type values, conditional imports, and detailed effect dependency tracking.

**Concurrency**

- **D34 Scheduling.** *Proposed (8.7):* scheduling is implementation policy. The scheduler bounds running tasks by available threads, may delay starting tasks until a thread is free, and releases the slot of any blocked task, so meaning and deadlock-freedom never depend on the thread count. Open: declaring blocking externals, a user-set thread budget, and start-delay diagnostics.
- **D35 Task and channel details.** *Open (8.6):* `select`, timeouts, cancellation, separate sender and receiver types, channel iteration, tasks without a result, `spawn` closure forms, and the `with` syntax.

**Implementation and tooling**

- **D29 MIR design.** *Open:* SoA and `dup`/`drop` representation, portable formats and dispatch ABIs.
- **D30 Backends.** *Proposed ([backend requirements](docs/LANGUAGE_IMPLEMENTATION.md#134-c-backend-requirements)):* C only until M2 and M3; interpreter for fast iteration; Cranelift and LLVM only on evidence.
- **D31 Separate compilation.** *Proposed (11):* two-level fingerprints, with conventions, escape flags and layouts in the interface hash. Open: the interface format.
- **D32 Packages and build tooling.** *Open:* package manifests, how build tools supply package-specific `compiler_arguments()` values, per-package effect opt-in syntax (grants are made by the consuming package, 11.1 rule 25) and dependency tracking for permitted effects.
- **D33 FFI.** *Accepted (13.1):* module-level `inline C`, scalar `extern C def`, pure by default with an `impure` marker, native-only execution. Implemented: pure `i64`, `f64` and `bool` externals. Open: C strings, opaque types, record layouts, borrowed array views and build/link directives.

**Unresolved gaps without a decision ID**

- Overflow, conversion and bitwise rules for integer widths other than `i64`, and shift behavior.
- Argument evaluation order, a unit return type, and default arguments.
- The iteration protocol, and stack size and overflow behavior (including per-task stacks).
- How imported extension methods resolve inside generic code.

## 15. Future Improvements

Long-term possibilities, **not an implementation priority order**. See [implementation directions](docs/LANGUAGE_IMPLEMENTATION.md#functional-lowering-and-library-representations) and the active [TODO.md](TODO.md).

**High priority**

- Parallel transformations (D5); advanced fusion and SIMD lowering are implementation work.
- More precise purity and effect analysis.
- Atomic RC and freezing for shared buffers, a scheduler that counts only running tasks, and `select`, timeouts and cancellation (D5, D34, D35).
- Advanced pattern matching and richer algebraic data types beyond labeled variants.

**Medium priority**

- Strided views, advanced indexing, axis-specific reductions, and richer linear algebra.
- Serialization and metadata built on compiler descriptors (runtime reflection stays a non-goal).
- Extensions to compile-time execution (D28): conditional imports, constant conditions inside function bodies and "must be constant" assertions (with value parameters, D11/D26), generated declarations and type values, and effects beyond `read_text`.
- Advanced Unicode operations and advanced static bounds analysis.
- Mutual tail recursion.
- A lightweight-thread backend for very many blocked tasks, as a scheduling-policy change that needs no language change (D34).

**Low priority / potentially unnecessary**

- Full row-polymorphic constraint solver.
- Conditional constructor fields.
- General automatic tail-call optimization.
- Mutable shared objects and general exception unwinding.
- Generalized NumPy ufunc dispatch and user-level SIMD intrinsics.
- Generalized unions beyond constructor-labeled record alternatives.
- Escaping closures (D2).

**Language influences:** Python (syntax), NumPy (arrays), Codon (compiled numerics), Roc (immutable values and CoW), Koka (FBIP and ARC), Futhark (functional arrays), NESL (segmented array flattening), Rust (per-package lint levels), Zig (compiler implementation and C toolchain). GPU kernel compilation is a non-goal.
