# Sirius — Language Design

This document specifies intended semantics and records design decisions. For current behavior see the [implemented subset](LANGUAGE_SUBSET.md) and [implementation](LANGUAGE_IMPLEMENTATION.md). [Development priorities](../TODO.md)

## 1. Summary

Sirius is a statically typed, compiled-first language for simulations, games, signal and image processing, and numerical tools. Python-like syntax combines local state changes with independent values, static specialization and functional arrays. Native and interpreted execution share typed MIR. The target includes compile-time module execution and message-passing concurrency.

## 2. Goals and Non-Goals

Provide a small core, a rich library, strict numerics and predictable costs. Array operations can fuse, vectorize or run in parallel while preserving their semantics. Floating-point results need not be bit-identical across platforms. The compiler stays understandable and self-hosted.

GPU execution, runtime typing or reflection, general pointers, manual memory management and tracing GC are outside scope.

## 3. Design Principles

- Optimize independent values without changing semantics. Make row/column layout explicit, and diagnose copies, gathers and boxing. Missed optimizations can warn or be promoted to errors by request.
- Keep sequencing and state updates explicit. Library helpers express higher-level transformations over a small core.
- Treat scheduling and storage reuse as implementation policy. Correct programs work without relying on optimization, thread counts or task start order.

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

Other keywords used below: `def`, `rec`, `enum`, `match`, `fn`, `import`, `alias`, `inline`, `extern`, `impure`, `if`/`elif`/`else`, `for`/`in`, `while`, `return`, `break`, `continue`, `del`, `and`/`or`/`not`. Provisional additions, not yet designed in detail: the annotations `@layout`, `@fast`, and `@inplace`. `with ... as` opens task scopes (8.6). First-release concurrency is accepted; scheduling (8.7), freezing and `Shared[T]` (8.5) remain proposed.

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

Values are independent. Parameter passing is semantically a copy. Physical copies, borrows, moves and indirect storage are implementation choices. Mutable bindings update only their own values. CoW can reuse exclusively owned storage and share untouched children.

### 5.2 Records, destructuring, and updates

Records have named fields. Spreads, deletion and explicit replacements run top to bottom, with later fields overriding earlier ones. For example, `{point.*, del y, x = 30}` copies the fields of `point`, removes `y` and sets `x`. Field and checked indexed updates evaluate indices once and write back from the leaf to a mutable root. Compound updates read the selected value before evaluating the right-hand side; see 6.5 for checked indexed writes.

Named destructuring evaluates the source once. `let {first = .a, b} = value` selects `a` into `first` and `b` into `b`. The same patterns work in `for` headers. Named record results and destructuring replace tuples and positional unpacking (D6). Nested patterns are deferred.

In a multiple assignment (D8), bare targets reassign existing `var` bindings and `let`/`var` targets declare new bindings. For example, `{let a, var b, c = .other} = result` reads all selected fields before changing any targets. Targets must be distinct and type-compatible. Unlisted fields are ignored.

### 5.3 Functions, constructors, and methods

A `def` explicitly returns a value. The empty record `{}` is also the unit value and type: a function with no useful result can declare `-> {}` and return `{}`. Existing result-type inference remains available; this rule does not introduce implicit unit returns. A `rec` publishes its parameters as structural fields, and an optional body can compute or override fields. Published fields must be initialized unconditionally. Branches may override existing fields. Constructors cannot return early or capture locals. `pub x` publishes and freezes a binding, `pub x = expr` creates or overrides a field, and `pub value.x` abbreviates `pub x = value.x`.

A method is an ordinary function with first parameter `this`. `p.move(dx, dy)` statically resolves to `move(p, dx, dy)`. In generic code, imported extension candidates come from declarations visible at the generic definition site, not imports at the call site; ambiguity is an error, not resolved by import order. Type-home overloads follow 6.5. A matching function-valued field and method would be ambiguous (proposed). Record updates do not rerun constructors, so a stored computed field retains its previous value. Use methods for derived values that should follow their inputs.

`target .= method(args).other()` evaluates the mutable path once and writes back the chain's result, which must have the target's exact type. Field and checked indexed paths use ordinary compound-assignment rules. Destructuring targets are excluded.

### 5.4 Control flow: guards, loops, and recursion

Loops sequence effects and local updates. A guard evaluates one scalar `bool`. On false, its `else` exits with `return`, `break` or `continue`. Optional extraction uses the separate form `let value = optional else return fallback`. Ordinary recursion is supported in the design. Direct self-tail recursion with `recur` is guaranteed to lower to a loop.

### 5.5 Evaluation, lambdas, and callbacks

Evaluation is eager. Call arguments evaluate once, from left to right, including effects and traps. The entry returns `i64` and optionally receives immutable `Array[string]` arguments, beginning with the executable name.

A pure `Fn[parameters..., result]` has a concrete structural signature. Higher-order functions specialize statically. Context supplies generic reference or lambda input types, and result checking or inference never runs the callback. A noncapturing function reference can be stored, returned and passed wherever its signature matches. Use explicit context for stored callbacks that need extra values. [Current callback syntax](LANGUAGE_SUBSET.md#noncapturing-function-values)

D2 records the scoped-closure design. A lambda or nested `def` may capture an immutable snapshot by value and pass it to a non-escaping `Fn` parameter without heap allocation. Scoped closures cannot be stored, returned or converted to function references. Each `Fn` parameter has an inferred escape flag if stored, returned, converted or forwarded into an escaping position. Indirect calls are conservatively escaping. Interfaces record these flags, and invalid arguments are diagnosed at the call site. Module constants do not require capture. Escaping closures are deferred, and the active v1 implementation target is noncapturing functions.

Purity is inferred transitively, including recursive cycles. A pure function can update locals and trap. Observable I/O is sequenced in imperative code and tasks, not in `Fn` callbacks. C externals are pure by contract unless declared `impure` (§13.1). Diagnostics identify the first impure call in the chain. Callbacks may be reordered or parallelized subject to flat-type and trap rules (§7.6, §8.1).

**Effect boundaries (accepted).** Private functions may have their effects inferred. An exported function that may perform effects must be declared `impure`; an unmarked export promises purity. The declaration is part of the interface and calls to an `impure` export are treated as effectful even if a particular implementation has no effects. Every specialization of an exported generic must satisfy its declared contract. Only pure functions can become `Fn` values. A call returning `{}` may be used as a statement whether pure or impure. For another result type, `_ = expression` evaluates the expression once, discards its value and creates no binding; it works for calls such as `_ = s.spawn(f, ctx)`. `_` never names a readable value: expressions cannot read it, and `let` and `var` cannot declare it. Other binding positions can use it as a placeholder, as in `for _ in 0..n`. Evaluation, effects and traps remain observable; purity alone does not justify removing a potentially trapping call. `print` and `eprint` are effectful and return `{}`. Filesystem operations and process-argument access are effectful; reading an already supplied argument value is pure. An `extern C impure def` is effectful; unmarked C externals retain their trusted purity contract. Effectful calls and operations retain their execution and relative order, including across traps. These surface rules are not yet fully implemented; see the [supported subset](LANGUAGE_SUBSET.md).

### 5.6 Errors and fatal failures

- **Recoverable errors are ordinary returned values**, normally constructor-based `Result` unions (6.3). `match` must cover every alternative. There is no exception-unwinding mechanism.
- **No propagation operator (accepted, D4).** There is no `?`-style sugar. Absence is handled with `let value = optional else return fallback`. Handle `Result` unions with `match`, including an explicit return or other exit on failure. Generic union definitions and helpers belong in the library; they do not return from a caller. Match binders are scoped to their arm, so continuing after a success can require nesting or a separately initialized mutable binding. A separate refutable binding for unions is deferred until actual use justifies it (D14).
- **`Optional[T]`** remains the form for simple absence. Status values or documented numeric sentinels avoid mandatory wrapping of routine operations.
- **IEEE-754 results are in-band:** `0.0 / 0.0` and negative `sqrt` give `NaN`; a nonzero finite value divided by zero gives infinity. No runtime error occurs.
- **Fatal traps** terminate the process instead of returning an error. Integer `//` or `%` by zero, `//` or `%` of the `i64` minimum by `-1`, an out-of-range shift count, failed `a[!i]` checks, invalid MIR, out-of-memory, and fatal assertions follow this policy. Process exit may discard live frames, so no cleanup is promised after a trap. A trap in any task ends the whole process (8.6). Integer `+`, `-`, `*`, and negation wrap instead of trapping (6.1).

## 6. Type System

### 6.1 Scalar types

- Statically typed with local inference. Unannotated parameters make a function generic (6.4); annotations are expected at module boundaries for concrete functions.
- Primitives: `i8`..`i64`, `u8`..`u64`, `f32`, `f64`, `bool`, and `string` (section 9). Unconstrained integer literals default to `i64` and floating literals to `f64`.
- **Strict numeric typing:** no implicit promotion between numeric types. Literals may adopt a contextual type. Conversions are explicit: `f64(i64)` rounds to nearest, ties to even; `i64(f64)` truncates toward zero and traps on NaN, infinity, or values outside `[-2^63, 2^63)`.
- **Integer overflow wraps** (defined behavior, two's complement): `+`, `-`, `*`, and unary `-` wrap modulo 2^64 on `i64`. This vectorizes cleanly and keeps results deterministic.
- **Checked and saturating arithmetic** are named functions, not operators (accepted, D18): `checked_add(a, b) -> Optional[i64]`, `saturating_add(a, b) -> i64`, and likewise for `sub`, `mul`, and `neg`. Wrapping stays the operator default.
- **Division (accepted, D7).** `/` is IEEE division on floats and is a compile-time error on integers. Integer `//` rounds toward negative infinity, and `%` satisfies `a == (a // b) * b + a % b`, so a nonzero remainder has the divisor's sign, as in Python. Both trap as listed in 5.6. Truncating division and remainder are the library functions `div_trunc` and `rem_trunc`; `rem_euclid` is also a library function.
- Bitwise `&`, `|`, `<<`, and `>>` operate on `i64`; shift counts must be 0–63 inclusive and an out-of-range count traps; right shifts zero-fill. They are distinct from `|` in type-union expressions and from elementwise `&`, `|`, `~` on boolean arrays. Specify wrapping, conversions and shift counts for each additional integer width before adding it.
- Floating-point arithmetic follows IEEE-754, with explicit FMA contraction (7.6). Decimal literals must be correctly rounded (7.6). The scalar and rank-one array `f64` subset is implemented; see the [supported subset](LANGUAGE_SUBSET.md#scalar-floating-point) for current limits.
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

**Newtypes (accepted, D14).** Explicit declarations introduce nominal wrappers, with no tag in their layout:

```sirius
newtype UserId(value: i64)
newtype Vec[T](data: Array[T])
```

Their identity is the defining module, declaration name and concrete type arguments. Aliases and re-exports preserve that identity; distinct declarations remain distinct even with identical fields. A single-alternative union or singleton union subset is not a newtype. Conversion is explicit construction and destructuring. In the home module, fields can be read and updated like record fields. Outside it, only `pub` fields are visible; a newtype with any private field can be constructed or destructured only in its home module. Nested patterns and dedicated refutable union bindings are deferred.

The current compiler does not yet implement newtypes, field privacy or the overloads in 6.5; its union identity remains structural across modules.

**Generic records and unions (accepted, D14, D26).** Records and union aliases take type parameters and are specialized like generic functions:

```sirius
rec Ok[T](value: T)
rec Err[E](error: E)

let Result[T, E] = Ok[T] | Err[E]
```

Identity follows the structural rules applied to the substituted types.
The standard library can define `Result[T, E]` with these ordinary generic
declarations and provide pure helpers. `match` handles its alternatives;
converting to `Optional` deliberately discards the error. Generic records and
union aliases are not yet implemented. Import `Result` initially; its prelude
availability can be reconsidered after broader library use (D24).

### 6.4 Generics and constraints

Generic bodies specialize against concrete arguments. Unannotated parameters require only the operations the body performs, so `def tail_length(animal) -> f64` can read `animal.tail_length` across distinct record layouts. Named parameters express relationships and may coexist with unannotated ones. Repeated occurrences bind one canonical type. Type parameters are local to the function and usable in annotations and typed constructors. Omitted results are inferred from the concrete body. Generic records and unions follow §6.3.

`name[A, B](...)` supplies every named type argument in declaration order. Parameters used only in the result or body require explicit types. Partial lists, result-context inference, value parameters and broader type expressions are deferred (D26).

Specialized match patterns resolve `S | T` and `S - T` with §6.3's label, parent, payload and ordering rules. `T(narrowed)` binds the narrowed value. A tag-only `S - T` can intentionally cover all nonmembers of a proper subset, as in [`Std.Types.narrow`](../stdlib/Std/Types.sirius). Overlap and exhaustiveness are checked after substitution, and ambiguous origins are rejected. No runtime type reflection or implicit widening is introduced.

Constraints such as `Eq`, `Hash`, `Ord`, `Num` and `Format` are structurally satisfied by operations (D10). `Format` requires `str`, customizable by a nominal overload. User-defined hashing and key equality, associated types, general row-polymorphic solving, polymorphic recursion and unboxed existentials are excluded in v1. Constraint syntax and ownership abstraction remain open.

### 6.5 Operators, equality, and hashing

**Declarations and ownership (accepted, D28).** Operators resolve statically to pure functions with explicit parameter and result types. Local updates and traps are allowed. Declare them with quoted names; quoted names are declaration-only, so callers use operator expressions or ordinary named helpers:

```sirius
newtype Vector(x: f32, y: f32)

def "+"(a: Vector, b: Vector) -> Vector
	return Vector(a.x + b.x, a.y + b.y)
```

The fixed overloadable spellings are binary `+`, `-`, `*`, `/`, `%`, `//` (once D7 is implemented), unary `+` and `-`, binary `&`, `|`, `<<`, `>>`, comparisons `==` and `<`, and indexing `[?]`, `[!]`, `[!]=`. Arity distinguishes unary and binary signs; precedence and associativity do not change. Compound assignments are sugar, not separate overloads. User-defined spellings, `and`, `or`, `not`, `..`, postfix `!`, field access, invocation, general assignment, plain `[]` and optional `[?]=` are not overloadable. A general proof protocol for plain indexing and multidimensional overloads remain open.

At least one operand must have an outermost newtype declared in the overload's module; for indexing and named collection operations the collection operand must be that locally owned type. Records, structural unions, enums, aliases and core types cannot independently own overloads; containing a local newtype is insufficient. Core operations cannot be replaced. Type-bound generics are allowed only when every type parameter is inferable from the locally owned newtype operand or operands. Thus `def "*"[T](a: Vec[T], b: T) -> Vec[T]` is allowed, but `def "+"[T](a: UserId, b: T) -> UserId` is not. Scalar-on-left operations need their own declarations. Unannotated parameters are forbidden.

Overloads travel with their owning types, including through aliases, re-exports and indirect public interfaces; they are neither explicitly exported nor imported. Resolution considers the applicable built-in and the overloads in the relevant operand type homes, matches exact types after generic substitution and requires one candidate. There are no implicit promotions or newtype injections, operand reversal, result-type selection, specificity or declaration-order ranking. No candidate is an error unless a defined structural fallback applies; multiple candidates are ambiguous. A numeric literal gets its type from the corresponding parameter after the newtype fixes generic arguments, but never becomes a newtype or selects among candidates. A failing generic body is an error, not a reason to try another candidate.

Reject overlapping operand signatures at declaration checking, even if unused, including overlaps across modules. Check against overloads in the homes of all nominal types named by the signature; with acyclic imports, a declaration that can overlap another module's overload must depend on and see that module. Generic and concrete patterns may coexist only if disjoint. The initial overlap check may be limited to simple first-order patterns; broader type expressions and constraints need separate rules. Resolution precedes MIR generation, and native and interpreted execution use the same resolved functions. Compiler-recognized primitives retain optimized lowering.

**Comparisons.** User-defined `==` and `<` require two operands of the same type and return `bool`. A newtype declaring `<` must also declare `==`; their semantic compatibility and strict ordering are the author's responsibility. Custom equality replaces structural fallback. `!=` is `not (a == b)`, `a > b` is `b < a`, `a <= b` is `(a < b) or (a == b)`, and `a >= b` is `(b < a) or (a == b)`. Evaluate operands once. Existing primitive comparisons stay unchanged; in particular, unordered values must not acquire ordering through negation.

**Checked indexing.** `d[?k]` calls `"[?]"`, returning an optional; `d[!k]` calls `"[!]"`, returning a value or trapping. `d[!k] = v` calls `"[!]="`, which returns the exact collection type and rebinds the mutable path; it cannot mutate the caller's binding or existing snapshots. For `Dict`, a write inserts or replaces; checked array writes still require an existing index. Evaluate the target path and its indices or keys once. For a plain indexed write, evaluate the right-hand side before the final checked write, so its effects or traps precede a final bounds failure. For a compound indexed write, read the selected value first, then evaluate the right-hand side, apply the operator and write back; a missing key or invalid index traps before the right-hand side runs. Traversing a nested path can itself require checked reads before reaching the final write. Nested writes take the inner collection, update it and restore it from leaf to root. Preserve this evaluation order and independent snapshots even when indices, keys or the right-hand side read the same collection. A unique path must permit taking its inner value uniquely so the write need not copy it.

**Named operations and iteration.** The compiler-recognized operations `len` and `str` use the same ownership, generic and type-home resolution rules; this does not overload arbitrary ordinary names. `len` returns a nonnegative `i64`, and `str` returns a string. Structural formatting, including interpolation and `print`, recursively selects each component's `str`. Iteration uses a separate library protocol, not an operator overload; its signatures remain open and must preserve snapshots without capturing closures or hidden caller mutation.

- **Equality:** `==` and `!=` compare values of the same static type. Scalars use their usual comparisons (`f64` follows IEEE-754: NaN is unequal to itself, and signed zeros are equal). Records compare fields recursively, optionals compare presence then payload, and tagged unions compare the active label then payload. Nested arrays in records or optionals compare by length and elements. Comparison has no ownership or identity effect.
- **Array equality (accepted, D15):** `Array[T] == Array[T]` is whole-value equality returning a scalar `bool`: equal lengths, then elementwise equality with the element rules above (so `[NaN] == [NaN]` is `false`). Elementwise comparison uses named functions (`equal`, `greater`, and so on).
- **Dictionary equality:** `Dict[K,V]` is an unordered mapping. Two dictionaries of the same type compare equal when they contain equivalent keys and equal corresponding values, regardless of insertion order or storage layout. Equal dictionaries can therefore iterate in different orders. Values compare recursively, as in records (including nested arrays). Key matching uses dictionary key equivalence, not ordinary `==`. Direct and nested dictionary comparison follow the same rule.
- **Dictionary iteration (D23):** Iteration observes a snapshot in unspecified order. An insertion-ordered collection is deferred as a separate `OrderedDict`.
- **Structural equality** recursively selects component equality, including custom newtype equality within arrays, records and optionals. A comparison requiring unsupported equality (for example, a function field) is an error unless an outer custom equality handles it.
- **Dictionary keys:** `i64`, `bool`, `string`, `f64`, and records, optionals, tagged unions and newtypes whose fields or payloads are recursively eligible keys. Arrays, dictionaries, and functions are not keys. A newtype with custom equality, or any type recursively containing one, is initially ineligible pending a key-equivalence protocol. Key equivalence is structural and differs deliberately from IEEE `==`: all NaNs are one key, and `-0.0` and `+0.0` are the same key, including inside composite keys. The library needs a consistent structural key hash and equivalence pair: equivalent keys have equal hashes. User-defined hash or key equivalence is excluded for now; API names and boundary remain open. Per-process randomized seeding is permitted at runtime; compile-time evaluation uses a fixed seed and reproducible traversal policy (11.1). Hashes depend on values and union tags, never identities, and are not stable serialized values. A fixed seed is not hash-flooding resistant.

### 6.6 Layout and recursive types

Records are inline by default. Physical layout does not affect structural identity or value semantics. Layout annotations (provisional), including `@layout(aos)` for FFI and I/O, are separate from types.

Recursive types are accepted (D9): recursion is through named declarations, not anonymous structural types. The defining module and name identify types within a recursive group. Cycle-closing edges are automatically boxed by a deterministic rule, with diagnostics identifying them; no override annotation in v1. The [boxing and layout strategy](LANGUAGE_IMPLEMENTATION.md#66-layout) is an implementation proposal.

### 6.7 Handles instead of pointers

- Graphs, entity references, and other linked structures use **typed handles** (generational indices) into arrays or pools, such as `Handle[Enemy]`.
- Handles compose with SoA and give stable identity under mutation and reordering. A stale handle (its slot was freed and reused) is detected by its generation counter. Accepted (D20): a handle packs a 32-bit index and a 32-bit generation, and the generation wraps deterministically. Staleness is an ordinary runtime condition, so the index modifiers apply: `pool[!h]` panics on a stale handle, `pool[?h]` returns an `Optional`. A copied pool accepts the same handles as the original. After the copies diverge, a handle created in one may match a different entry in another; this is defined behavior and is not detected.
- Opaque handles for external resources (files, native objects) are a separate, FFI-level mechanism.

### 6.8 Type identity

Type identity is structural across modules and execution modes, subject to the labeled-union and recursive-type rules; explicit newtypes are nominal by defining module, declaration name and concrete type arguments (6.3). Ordinary values have no user-facing runtime type ID, reflection or dynamic typing. Canonical compiler descriptors are described in [implementation](LANGUAGE_IMPLEMENTATION.md#68-type-descriptors-compiler-internal).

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

Multi-index `a[i, j]` and partial indexing are possible future extensions; their overload rules are not yet defined.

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

First-class column projection (`ps.mass` as an `Array[i64]`) returns an independent array value sharing the existing column buffer. Reassigning or updating that projected array does not change `ps`; updating `ps.mass[!i]` does not change an earlier projected value. Optional indexing follows ordinary array semantics. Whole-column assignment (`ps.mass = values`) on a mutable root requires an ordinary array of the column element type and traps if its length differs from the collection length. It shares or transfers the incoming backing buffer rather than copying the payload. The length check precedes the replacement. The representations for column sharing, tagged unions and nested arrays are described in the [implementation document](LANGUAGE_IMPLEMENTATION.md#72-soa-representation) (D12, D13). Each top-level record field is a column of its own type, including managed and composite values. Record-valued columns remain ordinary `Array[Record]` rather than being recursively transposed. A field declared as `SoA[T]` can itself hold an explicit nested SoA value. Empty record types currently cannot be used as rows. These operations are implemented for the current acyclic runtime types; segment flattening and ranked storage remain targets.

### 7.3 Small vectors

`Vec2`, `Vec3`, `Vec4` and `Mat4` are ordinary records; no special SIMD register type is exposed. SoA primarily enables SIMD across independent array elements and fused numerical kernels, not just compact storage. Vectorization is a backend decision and must preserve wrapping arithmetic, observable traps and the default floating-point rules (7.6). See [SIMD strategy](LANGUAGE_IMPLEMENTATION.md#73-two-kinds-of-simd).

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
- `Dict` traversal has unspecified order (6.5).
- Decimal literals must parse to correctly rounded values in every execution mode.
- When several elements of a vectorized or parallel operation trap, the failure at the lowest element index is reported (accepted, D4). The choice is deterministic.
- Cross-platform bit-identical numerical results are not guaranteed, including results of mathematical C library functions. Strict arithmetic and explicit contraction still apply to Sirius operations. Applications needing bitwise reproducibility across targets must choose and validate appropriate implementations.

### 7.7 Execution independence

Hardware selection, vector width and instruction selection must respect the defined arithmetic and transformation semantics above; platform-specific floating-point library results may differ. See [CPU targeting](LANGUAGE_IMPLEMENTATION.md#77-cpu-targeting) for the backend strategy.

## 8. Memory and Concurrency Model

### 8.1 Ownership and parallelism

Values are independent; sharing and copy-on-write are invisible except through performance and diagnostics. Ordinary backing buffers use reference counting; inline aggregate values are not separately counted. A missed uniqueness proof is not a program error. Nested updates preserve value semantics whether or not a buffer can be reused.

**Thread confinement (accepted for v1, D5):** ordinary buffers are thread-confined: reference counts are non-atomic, and a buffer belongs to one task at a time. Implicit parallel transformations (`map`, `filter`, `generate`) initially accept only flat element, result and captured-value types with no managed children. Managed callback temporaries remain thread-local and cannot escape. Operations over managed types run sequentially with a performance diagnostic, not an error. Widening these rules is a separate decision. Tasks and channels (8.6) cross thread boundaries only by *move* or by *freeze* (8.5). See [implementation strategy](LANGUAGE_IMPLEMENTATION.md#81-strategy-lenient-with-optional-strictness).

### 8.2 Deterministic lifetimes

Owned values use scope-based deterministic drop; there are no finalizers, so exact drop timing is not observable. No tracing GC is needed because values cannot form mutable shared cycles. Allocation strategy (stack, arena or heap) is a compiler choice that is never visible in the language, and is distinct from library pools (`Pool[T]`, §6.7). There is no region syntax and no lifetime syntax (D21).

Because drop timing is unobservable, no language feature may depend on it. Channel closing (8.6) is therefore explicit. See [ownership implementation proposals](LANGUAGE_IMPLEMENTATION.md#82-ownership-of-everything-else).

### 8.3 Parameter conventions

Parameters are immutable in source. The compiler infers borrowed or consumed conventions without changing value semantics; consumption permits reuse when the caller gives up its value. Conventions belong in module interfaces (§11).

**Accepted (D3):** infer conventions per specialization, including recursive groups. `Fn` values have a fixed borrowed convention, with adapter copies when required. An edit that adds a caller copy should be diagnosable. Explicit exported convention annotations remain open. See [inference strategy](LANGUAGE_IMPLEMENTATION.md#83-parameter-conventions).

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

`Shared[T]` is the proposed opt-in shared-ownership type for frozen immutable data, readable from any thread. Cycles are impossible because the contents are frozen. Reading through it borrows; storing or dropping a shared handle manages shared ownership. Atomic RC and the treatment of nested frozen buffers are proposed implementation choices (D5), described in [implementation](LANGUAGE_IMPLEMENTATION.md#85-shared-data).

**Freezing (proposed, D5).** A value used by more than one task is *frozen*: its reachable buffers are marked shared and their reference counts become atomic. A write through a frozen buffer follows ordinary CoW: it copies unless the writer holds the only reference. Moves and sends freeze a value when it is not uniquely owned or the sender keeps using it (8.6); `Shared[T]` is the explicit, typed form. Freezing is a one-way mark per buffer, so it is O(1) for flat buffers and proportional to the number of nested buffers otherwise. The copies and freezes it causes are reported by the diagnostics of 8.4 (for example, *this send freezes 4 MB because `a` is used again on line 14*). Freezing never changes what a program means.

### 8.6 Tasks, scopes, and channels (D5, D35)

**Accepted for the first release; not yet implemented.** Scheduling policy (8.7) and the move-or-freeze transfer mechanism (8.5) remain proposed. Whatever the mechanism, values that cross a task boundary stay independent.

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
- `with` accepts only scope values in the first release. The scope handle `s` cannot be stored, returned, captured by a closure or sent to a task. A task that needs subtasks opens its own scope.
- Scope exit is a scheduling point (8.7).

**Tasks**

- For the first release, `s.spawn(f, ctx)` accepts a named one-parameter function and an explicit context record, possibly `{}`, and returns `Task[R]`. `R` can be `{}` when the task has no useful result. An impure function cannot become an `Fn` (5.5), so an effectful task uses a named function. Zero-argument, function-value and scoped-closure spawn forms remain future design work.
- `spawn` never blocks the caller and does not say when the task starts (8.7).
- The context and the result cross the task boundary as values. They are moved when uniquely owned and the sender no longer uses them, and frozen otherwise (8.5).
- `t.join()` waits for the task and returns its result; repeated joins return the same value. `Task[R]` is a typed generational handle in the sense of 6.7, so it can be stored in arrays and records. Using it after its scope has ended is a detected stale-handle condition and traps.
- There is no forced termination. Cancellation is cooperative, for example by closing a channel.
- `spawn` and `join` are pure when the spawned function is pure.

**Channels**

- `C.Chan[T](capacity)` creates a bounded FIFO channel; `capacity` is a nonnegative `i64`, and 0 is a rendezvous. `C.Chan[T].unbounded()` is the explicit opt-in for an unbounded queue, because unbounded buffering hides a memory cost (principle 5).
- `send(v) -> bool` waits while the channel is full and returns `false` without delivering when it is closed. `recv() -> Optional[T]` waits while the channel is empty and open, and returns `None` only when it is closed and drained. `try_send` and `try_recv` never wait. `close()` returns `{}` and is idempotent. Sending to a closed channel is an ordinary runtime condition, not a trap.
- Messages are values. A send moves or freezes (8.5), so the receiver never observes a later change by the sender. Any value type may be sent except scoped closures and scope handles; function references and channel handles may be sent, for example a reply channel inside a request.
- Order: FIFO per channel, each message goes to exactly one receiver, and messages from one sender arrive in the order sent. Several senders or receivers interleave arbitrarily.
- **Close is explicit.** It is never inferred from drops or task completion, because drop timing is unobservable (8.2). A channel that nobody closes keeps its receivers waiting.
- `Chan[T]` is an opaque handle: copies denote the same channel. With external resource handles (6.7), it is the only place identity exists. It has no equality or hashing. All channel operations are impure.

**Effects and determinism**

- A scope is *pure* when every function spawned in it is pure and it uses no channel. Its reference semantics is sequential: each task runs to completion at its `spawn`, in spawn order, and `join` returns the result. Every conforming implementation produces exactly the reference results for any scheduling policy, including a single thread. Pure scopes may appear inside `Fn` bodies. A future function-value spawn form would also allow this generic helper to compose with `map`:

```sirius
def both[A, B](f: Fn[A], g: Fn[B])
	# Illustrative future function-value spawn forms, not part of the first release.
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

First-release scope syntax is `with ... as`, and channel capacity is required. Defer `select`, timeouts, scope-level cancellation, separate sender and receiver types, channel iteration and closure forms accepted by `spawn` (D35). Task stack limits and overflow handling still need a concrete implementation contract.

### 8.7 Scheduling (proposed, D34)

Scheduling is implementation policy, not language semantics. This section states what a program may rely on. Everything else may differ between targets and releases and may change without notice: how many threads run tasks, which runnable task starts next, queue discipline, stack sizes, and whether a task runs on an OS thread, a pooled thread or a lightweight thread.

- **Thread budget.** The scheduler runs at most as many tasks at once as the target has available hardware parallelism, or a build or run-time setting outside the language (D32). The language exposes neither the budget nor thread identity, so a program cannot observe them and library code must not let results depend on them (7.6).
- **Start may be delayed.** `spawn` records a runnable task and returns. While all threads are busy the task waits for a free one. Tasks may start in any order and long after being spawned; a program may assume a task will run, never that it has started.
- **Blocked tasks do not use the budget.** A task waiting at a runtime scheduling point gives up its slot so other tasks, including ones that have not started, can run. The scheduling points are `join`, scope exit, `send` and `recv` when they wait, `try_send`, `try_recv`, and task completion. How a waiting task is held (parked thread, suspended stack or continuation) is policy. Subject to the progress condition below and excluding blocking native calls, thread scarcity alone cannot cause a deadlock that would not occur with unlimited execution slots. Program-level deadlocks remain possible.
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

**Test for a small core:** `Dict` and `Set` must be writable in the language itself. Library `Dict` requires generic newtypes and private fields, checked indexing and equality overloads, a structural key hash and equivalence pair, snapshot iteration, literal and constructor resolution to library functions, imported dot calls, prelude availability and efficient write-back of unique nested values. Arrays suffice for the initial implementation; raw buffers are not a prerequisite.

**Planned contents**

- Collections built on arrays: `Dict`, `Set`, `Deque`, and `Heap`. Rank-1 `Array[T]` plays the role of Python's list. Dictionary key, equality and iteration rules are in 6.5.
- `Std.Functional`: `fold` and friends (`count_if`, `any`, `all`, `find_index`, `partition`, `enumerate`, `map_with_context`), written as ordinary functions over loops.
- `Std.Numeric` and math: matrices and vectors, quaternions, explicitly seeded deterministic random number generators, FFT, and linear algebra.
- `Std.Filesystem`, I/O, and time. Filesystem failures are returned as `Result`-style unions.
- `Std.Concurrency`: scopes, tasks and channels (8.6). Generic fork-join helpers such as `both` are ordinary library code once function-value spawn is available; that form is deferred beyond the first release.
- Handles and pools (`Pool[T]`, `Handle[T]`).
- Optional string-related modules, linked only when used.

**Prelude (accepted, D24).** Only compiler-known names are available without an import: scalar types and conversions, `len`, `print`, `str`, `Array`, `Dict`, and `Optional`, plus `abs`, `min`, and `max`, which Python users expect everywhere. Everything else is imported. Keep `Result` imported initially; reconsider the prelude after the generic library type is used by more than one API.

**Whole-file API (accepted target).** `Std.Filesystem` provides
`read_text(path: string) -> Result[string, FilesystemError]`,
`write_text(path: string, text: string) -> Result[{}, FilesystemError]`,
`read_bytes(path: string) -> Result[Array[u8], FilesystemError]` and
`write_bytes(path: string, bytes: Array[u8]) -> Result[{}, FilesystemError]`.
The error carries a portable category, operation and path, with optional native
error domain and code for diagnostics. Text reads report invalid UTF-8 as a
recoverable error; binary data uses byte operations. A successful write means
the whole content was written and the file closed successfully; failure may
leave a partially changed destination. Atomic replacement is a separate API.
Each operation captures its own error information rather than relying on a
subsequent last-error lookup. Streaming handles and their lifetimes need a
separate design. These signatures depend on generic unions and `u8` and are
not the current bootstrap builtins; see the [I/O migration](../TODO.md#standard-library-io-migration-d33).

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

**Separate compilation (deferred).** Module interfaces preserve exported types, signatures, layouts and inferred conventions, including nominal identities, applicable overload signatures, purity and generic operand patterns. Libraries carry exported generic definitions and overload bodies that dependents may specialize or inline, with the declaration context and dependencies needed to resolve them. Changes to these interface facts or bodies invalidate dependent resolutions; other body changes follow ordinary incremental rules. Non-recursive overloads must be inlinable before array fusion, preserving trap order. Compiled libraries also provide registration hooks for their contents so the compiler and interpreter can use compiled implementations; the interpreter requires adapters between its values and the compiled Sirius ABI. Interface and implementation fingerprints (D31) distinguish changes that require dependent recompilation from private implementation changes. Persisted interfaces and bundles carry explicit compatibility versions; change a version when its format or contract breaks compatibility, not for each compiler release. A non-matching version is an error, with no backward-compatibility readers. Cache keys separately account for compiler changes that can affect their outputs; a stale cache entry is regenerated. The exact format, registration mechanism and ABI details remain open; see [language implementation](LANGUAGE_IMPLEMENTATION.md#compiler-and-backend-plan).

### 11.1 Compile-time execution rules (proposed, D28)

These rules complete the module-evaluation semantics above. They are **proposed**. Where they are stricter than the accepted text (declarations in loops, where `compiler_arguments()` may be called) the stricter rule is intended to replace it. The aim is that evaluating a module is a pure function of its source, its package arguments, its dependencies' interfaces and any explicitly granted effect inputs.

**Order and checking**

1. Imported modules are evaluated first, each once, in import-statement order wherever the imports appear. Then the module body runs top to bottom.
2. A module's evaluation depends only on its source, its package arguments, its dependencies' interfaces and granted effect inputs. An importer cannot influence an imported module's evaluation.
3. Module-level statements are declarations, `let`, `var`, assignment, `if`/`elif`/`else`, `for`, `while`, unit-result call statements and explicit discards, subject to the effect rules of 5.5 and compile-time restrictions below.
4. Each statement is checked immediately before it executes. A compound statement's header (condition or iterable) is checked on entry and each block on its first entry. Top-level code sees only names already registered at that point.
5. All source must lex and parse, including inactive branches. Only code that executes is type-checked.

**Declarations and names**

6. A declaration may appear only at the top level or inside a module-level `if`/`elif`/`else` chain (nested chains included). A declaration inside a `for` or `while` body is a parse error, even if the loop would run once or never. This removes duplicate-name failures that depend on loop counts.
7. A `let` or other declaration directly in a module-level `if` chain registers in module scope, private unless marked `export`. A `var` is local to its block, and a `let` in a loop body is block-local.
8. Registration is monotonic: declarations are added, never replaced, removed or shadowed.
9. Registering the same name twice on one executed path is an error, keyed on the name and its overload key. Overloads with disjoint operand patterns in one module (`"+"`, `str`) are distinct entries; overlapping signatures are rejected under 6.5.
10. A module-level `var` exists only during evaluation. Functions cannot read it and it cannot be exported; the error names the variable.
11. A top-level `let` is a constant visible to every function in the module, including functions defined earlier in the file.

**Resolution consistency**

12. A function called during evaluation needs every transitive callee already registered and every module constant it reads already evaluated. Otherwise the error says what is not yet defined at compile time.
13. Each name, operator and recognized named-operation resolution made inside a function that runs at compile time is recorded. If a later registration would change any of them, the compiler reports an error naming that declaration, so final runtime checking never contradicts what was executed.
14. A resolution or inference result is valid only for the environment in which it was made. An implementation must not reuse one across a registration that could change it.

**Constant values**

15. Supported constant values are `i64`, `f64`, `bool` and `string`; records, enums, unions and optionals; arrays and nested arrays; `SoA`; and noncapturing named function references. Pure scopes evaluate sequentially by their reference semantics (8.6).
16. Not supported: scoped closures, channels, handles, effectful scopes and anything that refers to native state.
17. Constants are immutable values with ordinary value semantics; mutating a copy detaches it. They can be shared across tasks without freezing (8.5).
18. `Dict` constants remain deferred. Compile-time dictionary operations use a fixed seed and a reproducible traversal policy, including where a dictionary is local to evaluation. A fixed seed alone does not ensure reproducibility: the traversal and related hashing behavior must also be specified independently of host and execution. This does not give runtime programs a stable iteration order.
19. Floating-point constants are bit-exact. Compile-time evaluation supports `+ - * /`, `sqrt`, `fma`, `abs`, `min`, `max` and comparisons. Functions whose results are not correctly rounded across libraries (`sin`, `exp`, `pow`) are not compile-evaluable in v1.
20. A configurable per-constant size cap turns an oversized table into a diagnostic rather than a huge data section.

**Context-sensitive operations**

21. `compiler_arguments()` may be called only directly in module-level code, not in function bodies. Its value is passed to helper functions as an argument. No function becomes compile-only, and library code never has to decide whose arguments apply.
22. Operations that exist only at runtime are not compile-evaluable: file I/O (outside the granted effects, rule 25) and every `extern C` call, pure or impure. Reaching one during evaluation is an error that names the first such call in the chain. It is reported at the point of use, not at the definition, like the purity errors of 5.5.
23. `inline C` and `extern C` declarations may be registered, including under a condition, but are never executed (13.1). A module that merely contains them remains evaluable.

**Effects, diagnostics and limits**

24. Evaluation is pure by default: no `print` and no I/O outside the grants of rule 25. Failure is reported by a trap (5.6). A dedicated assertion form with a message is proposed, but its syntax is open.
25. Effects are granted in the package manifest of the *consuming* package, per dependency (D32). A dependency cannot grant itself any. v1 permits only `read_text`, rooted in the package directory; path resolution must stay within the grant, and successful reads and relevant failures are tracked as dependencies. File content hashes enter the interface fingerprints. Writes, network, environment, clocks and randomness are excluded.
26. A trap, failed assertion or exceeded limit during evaluation is a compile error that reports the module, the statement and a Sirius call stack. Evaluation of that module stops and its dependents are not compiled.
27. Limits (step fuel counted in MIR instructions, never wall-clock time; call depth; memory; constant size) apply per module evaluation, are configurable per package, and default well above the interpreter's current guards. An exceeded limit names itself and never truncates silently.

**Interfaces and tooling**

28. A module's interface is its evaluation result: exported declarations and constant values, plus associated overload facts and bodies available for downstream specialization or inlining (6.5, 11). Interface fingerprints (D31) include these together with the arguments and effect inputs that produced them.
29. Checking takes an argument set. Results are cached by source hash, arguments, dependency interface hashes and effect inputs.
30. If branches export the same name with different signatures, a lint reports it (default warning).
31. Optimizers may prune function-level `if` conditions on constants, but both branches are always type-checked, so no semantics depend on pruning.
32. Interpreter and native execution must both satisfy the same Sirius semantics. For computations whose results do not depend on unspecified behavior, differential tests compare results and traps. Dictionary traversal order is unspecified at runtime: order-dependent results or traps may differ between native execution and compile-time evaluation, and each must be a permitted outcome. Tests of such programs must validate permitted outcomes or control the traversal policy; a fixed compile-time seed alone does not make runtime order identical. The floating-point portability limits of 7.6 also apply.

**Out of scope for v1:** generated names, syntax or types and type values; conditional imports; declarations in loops; executing native C; replacing or shadowing registered declarations; compile-time reflection; effects beyond `read_text`; compile-time blocks inside functions and "must be constant" assertions, which wait for value parameters (D11, D26).

## 12. Python Familiarity

Sirius keeps familiar loops, rank-one collection operations and interpolated strings, with static types, named records and independent values. It uses tabs, `${expr}` interpolation, wrapping integers and named destructuring. A MIR-based REPL and hot reload are targets.

## 13. Execution model

Native compilation and eventual interpretation must share the same typed MIR value semantics. A simple unoptimized interpreter should serve as the reference for differential testing, and support a REPL. Native and interpreted code should eventually interoperate. At compile time, the compiler incrementally checks and interprets top-level Sirius statements using the same MIR semantics, registering selected declarations for subsequent whole-module resolution and native compilation (11, D28). This does not require interpreting unselected function bodies, or a second expression evaluator; declaration registration is a compiler operation, not a runtime effect. Pure execution is the default, with an explicit per-package opt-in for supported effects. Tasks and channels (8.6) are part of the shared MIR semantics; an interpreter may run all tasks on one thread or under a seeded deterministic scheduler (8.7).

The compiler pipeline, backend requirements, bootstrap and implementation milestones are maintained in [language implementation](LANGUAGE_IMPLEMENTATION.md#compiler-and-backend-plan).

### 13.1 C interop (D33)

Module-level `inline C` embeds raw source. `extern C def` declares a symbol with explicit Sirius types and ordinary module visibility. The initial ABI maps `i64`, `f64`, `bool` to `int64_t`, `double`, `bool`. Names must coexist with generated and runtime symbols. String conversion and lifetime, NUL policy, opaque types, records, borrowed buffers, ownership transfer and a callback ABI need separate decisions.

For the planned string adapter, input is borrowed bytes and an explicit length
valid for the call; owned results use runtime allocation and ownership helpers,
not the private string layout. The adapter validates bytes returned by C before
constructing a Sirius `string` and rejects invalid UTF-8; each API must specify
how it reports that failure and releases native resources. An explicit C-string
adapter must specify and enforce its embedded-NUL policy. Exact adapter
signatures and the aggregate and buffer ABIs remain to be designed.

Pure externals depend only on explicit arguments and a fixed environment. They can allocate temporarily and mutate local storage, and must tolerate reordering and concurrent calls where the language allows them. They cannot expose I/O, hidden state changes or `errno` and FP status flags to Sirius. They must not retain or mutate Sirius-owned memory or change the caller's rounding mode or trap configuration. Purity alone does not establish termination, totality or freedom from traps. Speculative execution and duplication require separate justification.

`extern C impure def` permits I/O, clocks and hidden native state. Calls run in program order and are never removed, duplicated or reordered. Transitive callers are impure and cannot become `Fn` or run in pure compile-time evaluation. The same ABI, memory and FP rules apply.

Compile-time execution may register C blocks and declarations. Executing native C remains native-only, including with compile-time effect grants. Libraries and hardware may differ in numerical results.

## 14. Decisions

IDs (D1 to D35) are stable references. **Accepted** entries are settled design, not a statement that they are implemented. **Proposed**, **Open** and **Deferred** entries are not settled.

**Language semantics**

- **D1 Slices.** *Accepted (7.1):* copy-on-write slice values, with negative bounds in checked forms. Open: string range slices, open-ended ranges, and a later `split`.
- **D2 Closures.** *Accepted (5.5):* scoped closures capture by value; escape flags are inferred per parameter. Deferred: escaping closures, their cost model, and consumed captures.
- **D3 Uniqueness polymorphism.** *Accepted (8.3):* inference per specialization, a fixed-point rule for recursion and a borrowed convention for `Fn` values. Open: explicit convention annotations at exported boundaries.
- **D4 Error propagation.** *Accepted (5.6, 7.6):* no `?` operator; use `match` for `Result` failures and `let ... else` for optional extraction; a parallel trap reports the lowest element index. Deferred: a dedicated refutable union binding, pending demonstrated need.
- **D5 Concurrency.** *Accepted for v1 (8.1):* thread-confined counts and flat-only implicit parallel transformations. *Accepted for the first release (8.6, D35):* structured scopes, tasks and channels with no shared mutable state; values cross tasks as independent values; pure scopes are deterministic and add no function coloring. *Proposed (8.5):* transfer by move or freeze, and `Shared[T]`. Deferred: widening the flat-only rule for implicit parallel transformations, and the atomic-RC representation of frozen buffers.
- **D6 Comprehensions and tuples.** *Accepted (5.2, 12):* neither is included.
- **D7 Integer division.** *Accepted (6.1):* `//` and `%` floor as in Python; `/` is float-only.
- **D8 Multiple assignment.** *Accepted (5.2).*

**Types and layout**

- **D9 Auto-boxing rule.** *Accepted (6.6).* Open: the diagnostic format.
- **D10 Constraints.** *Accepted (6.4):* structural satisfaction, no user-defined hashing or key equality, no associated types in v1. Open: constraint syntax and how much constraints add to inference.
- **D11 Static array shapes.** *Accepted:* sizes are not part of the type in v1; small fixed shapes are records. Rank as a value parameter (`Array[T, N]`) waits for value-parameter support.
- **D12 Sum types in SoA.** *Deferred:* keep the implemented representation (7.2).
- **D13 Nested arrays in records.** *Deferred:* keep the implemented representation (7.2).
- **D14 Unions and patterns.** *Accepted (6.3):* explicit nominal `newtype` declarations with private-field access rules, `Some`/`None`, `else` arms, and generic records and unions. Single-alternative unions remain structural; `Optional[T]` stays distinct. Deferred: nested patterns and dedicated refutable union bindings. Open: recursive unions beyond D9.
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
- **D23 Dict order and hashing.** *Accepted (6.5):* `Dict` is unordered and uses structural key equivalence; per-process randomized hash seeding is permitted at runtime. Compile-time evaluation uses a fixed seed and reproducible traversal; the exact policy remains to be specified. `OrderedDict` is deferred.
- **D24 Prelude contents.** *Accepted (10).* Keep `Result` imported initially; reconsider prelude inclusion after broader library use.

**Syntax**

- **D25 Multi-line lambda bodies.** *Accepted:* not supported. Use a nested `def`.
- **D26 Generic syntax.** *Accepted (6.3, 6.4):* generic functions, records and unions; `Name[a, b]` parses as a subscript with a comma list, and name resolution chooses between type application and indexing. Deferred: partial type argument lists, result-context inference, value parameters and broader compile-time type expressions.
- **D27 Tab handling.** *Accepted (4).*
- **D28 Compile-time module execution and overloads.** *Accepted (6.5, 11, 13):* ordinary module-level code executes in the MIR interpreter; executed branches determine declarations and constants, while unselected function bodies are not checked; final runtime functions resolve against the completed module. `compiler_arguments() -> Array[string]` is a compile-time-only, package-scoped build input, distinct from runtime entry-function arguments. Pure execution is the default, with an explicit per-package opt-in for supported effects. Explicitly typed, pure overloads belong to newtype homes, travel with their types, and resolve statically without ranking; 6.5 specifies their syntax and families. No special compile-time block or function syntax is required. *Proposed (11.1):* evaluation order, declaration placement and scoping, resolution freezing, constant value classes, lexical `compiler_arguments()`, limits and failure reporting, and interface contents. Open: arbitrary generated declarations, compile-time type values, conditional imports, and detailed effect dependency tracking.

**Concurrency**

- **D34 Scheduling.** *Proposed (8.7):* scheduling is implementation policy. The scheduler bounds running tasks by available threads, may delay starting tasks until a thread is free, and releases the slot of a task blocked at a runtime scheduling point. Under the stated progress condition, scarcity alone does not cause deadlock; native calls are an exception. Program-level deadlocks remain possible. Open: declaring blocking externals, a user-set thread budget, and start-delay diagnostics.
- **D35 Task and channel details.** *Accepted for the first release (8.6):* `with ... as`, named functions with explicit context records, required capacity and `Task[{}]` for unit results. *Deferred:* `select`, timeouts, cancellation, separate sender and receiver types, channel iteration and spawn closure forms. Task stacks and overflow handling remain open.

**Implementation and tooling**

- **D29 MIR design.** *Open:* SoA and `dup`/`drop` representation, portable formats and dispatch ABIs.
- **D30 Backends.** *Proposed ([backend requirements](LANGUAGE_IMPLEMENTATION.md#134-c-backend-requirements)):* C only until M2 and M3; interpreter for fast iteration; Cranelift and LLVM only on evidence.
- **D31 Separate compilation.** *Accepted (11):* version persisted interfaces and bundles by compatibility, reject mismatches, and provide no backward-compatibility readers. Cache invalidation separately accounts for compiler and other output-affecting inputs. *Proposed:* two-level fingerprints, with conventions, escape flags and layouts in the interface hash. Open: the interface format and ABI.
- **D32 Packages and build tooling.** *Open:* package manifests, how build tools supply package-specific `compiler_arguments()` values, per-package effect opt-in syntax (grants are made by the consuming package, 11.1 rule 25) and dependency tracking for permitted effects.
- **D33 FFI.** *Accepted (13.1):* module-level `inline C`, scalar `extern C def`, pure by default with an `impure` marker, native-only execution. Implemented: pure and impure `i64`, `f64` and `bool` externals. Open: C strings, opaque types, record layouts, borrowed array views and build/link directives.

**Unresolved gaps without a decision ID**

- Overflow, conversion, bitwise and shift rules for integer widths other than `i64`.
- Default arguments and implicit unit returns are deferred.
- The iteration protocol, and stack size and overflow behavior (including per-task stacks).

## 15. Future Improvements

Potential extensions include advanced array indexing and reductions, Unicode operations, separate compilation, more compile-time effects, mutual tail recursion and lightweight task scheduling. See the [backlog](../TODO.md) for priorities.

Sirius draws on Python syntax, NumPy arrays, Codon numerics, Roc values, Koka ownership, Futhark and NESL arrays, Rust lint scopes and Zig tooling.
