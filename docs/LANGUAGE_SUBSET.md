# Implemented language subset

Current compiler behavior and limits. Start with the [language guide](LANGUAGE_GUIDE.md). See the [design](LANGUAGE_DESIGN.md) for target semantics and the [implementation](LANGUAGE_IMPLEMENTATION.md) for internals.

## Syntax and control flow

Source files must be valid UTF-8. Invalid sequences are diagnosed by line and one-based byte column. Blocks use tabs and no trailing colon. A `#` starts a comment.

`main` returns `i64` and takes either no arguments or a single `Array[string]` parameter (whose annotation may be omitted). Every reachable function exit returns a value of the result type. Direct calls, forward calls and mutual recursion are supported. Calls are expressions, with arguments evaluated once in source order. Standalone call statements, `_ = expression` discards, `{}` as a result type and trailing commas in call arguments are unsupported. `_` is still an ordinary name that can be declared, assigned and read. Exported Sirius functions do not yet enforce the accepted `impure` contract.

`let`, parameters and loop variables are immutable. `var` permits assignment and `+=`, `-=`, `*=`, `/=` on supported local paths. Nested scopes may shadow outer bindings. `if`/`elif`/`else`, `while`, `break`, `continue` and `return` are sequential. A guard such as `condition else return value` evaluates the exit only on false. `for i in start..end` ascends over a half-open range. Bound expressions are evaluated before iteration, except a bare mutable upper-bound name stays live. Use `end + 0` to snapshot that name.

## Scalars and strings

`i64` addition, subtraction, multiplication and negation wrap modulo 2^64. Division `/` truncates toward zero and remainder `%` has the numerator's sign. Both trap on zero and on minimum `i64` divided by `-1`. The design's floor division is pending. Operators `&`, `|`, `<<` and `>>` are supported. Shift counts must be 0–63; out-of-range counts trap and right shifts zero-fill. Integer literal magnitudes must fit positive `i64`, so the minimum value has no direct decimal spelling.

Boolean conditions use `bool`. Scalar comparisons and `and`, `or`, `not` support ordinary short-circuit conditions.

Strings have byte length and retain embedded NULs. Single or double quotes support `\n`, `\t`, `\r`, `\\`, `\"`, `\'` and `\0`. Concatenation uses `+`. The supported methods are:

| Operation | Behavior |
| --- | --- |
| `text.slice(start, end)` | Half-open byte range. Both bounds must be ordered, in range and on UTF-8 code-point boundaries. |
| `text.byte_at(index)` | Byte value as `Optional[i64]`. Out-of-range positions return absence. |
| `text.find(needle)` | First match's byte offset as `Optional[i64]`. Both ends must be code-point boundaries. An empty needle returns zero. |
| `text.starts_with(prefix)`, `text.ends_with(suffix)` | Prefix or suffix test, including empty strings. |
| `separator.join(strings)` | Join an `Array[string]`. Empty input produces an empty string. |

`str` formats scalars and `Optional[i64]`, `Optional[bool]`, `Optional[f64]`, `Optional[string]` as `Some(value)` or `None`. An embedded string is enclosed in double quotes; `"` and `\` are backslash-escaped, and bytes below 0x20 or at or above 0x7f are written as lowercase `\xhh`. This byte-based representation also handles embedded NUL and invalid UTF-8. `str(string)` itself returns the string unchanged. General aggregate formatting is pending. Both quote styles support interpolation such as `f"value = ${x}"`. Expressions evaluate once, left to right, using `str`. `\${` escapes the marker. Unescaped `${` in an ordinary string is literal and warns. Put `--warnings-as-errors` before other flags to reject it.

## Scalar floating point

`f64` is IEEE binary64. Decimal and exponent literals round to nearest, ties to even. Overflow yields infinity, underflow yields subnormals or zero, and negation preserves signed zero. Supported arithmetic is `+`, `-`, `*`, `/` and unary `-`. Division follows IEEE semantics for zero. Signed zeros compare equal and NaNs compare unequal, including in composite equality.

`f64(i64)` rounds to nearest, ties to even. `i64(f64)` truncates toward zero and traps outside `[-2^63, 2^63)` or on nonfinite inputs. Mixed numeric operands require explicit conversion. Formatting uses 17 significant digits for finite values and `nan`, `inf`, `-inf` otherwise.

`fma(a, b, c)` rounds once. Ordinary multiply-add rounds separately. Build generated C and the runtime with `-ffp-contract=off`, normal round-to-nearest binary64 and no fast-math. Floating module constants, floating dictionary keys, other numeric widths and deterministic reductions are pending.

## Functions, optionals and records

A function parameter or result can use any supported concrete value type. Calls and updates preserve value independence, including managed children.

- `Optional[T]` wraps any supported payload and is the type annotation syntax. Construct with `T?(value)` or `T?()`, including with an aggregate or nested optional type expression in place of `T`. `value!` traps on absence. `value or fallback` is lazy and checks presence, so present zero and false keep their values. `let x = value else return result` unwraps into a new binding on success. Its optional annotation describes the payload. The same form works with `var`.
- `rec Name(field: Type, ...)` declares a record and positional constructor. Record compatibility uses field names and types, irrespective of declaration order. Field types must already be declared. Functions may refer to later record declarations.
- `{z = "text", a = [1, 2]}` is a structural literal, and `{}` is the empty record. Entries evaluate left to right. `{point.*, del y, x = 30}` spreads the fields of a record value, deletes `y`, and replaces or adds `x`; later entries override earlier fields, even with a different type. Each spread expression is evaluated once. Deletion requires a field already present at that point. Overridden expressions still evaluate. Known record contexts supply expected types for final explicit fields and conversions; an explicit field whose value may be overridden or deleted must currently have an independently inferable type. `let {first = .a, b} = value` evaluates a record once and binds its selected fields immutably; shorthand uses the same field and binding name. The same patterns work in collection `for` headers. Empty patterns accept any record, duplicate binding names are rejected, and nested patterns are pending. Recursive and forward field types, and constructor bodies are pending.
- A field/index update such as `outer.rows[!i].text = value` writes back to a mutable local root. Index expressions evaluate once. Compound updates read the selected value before evaluating the right-hand side. Copies keep their earlier values.
- `target .= method(args).other()` uses the same path rules. The result must have the target's exact canonical type. Dot calls resolve built-in methods first, then same-module functions whose first parameter is named `this` (including linked generics). Imported extensions, direct calls of function-valued fields and conflicting extension calls are unsupported.

## Enums, unions, matching and equality

```sirius
enum Color
	Red
	Green

def main() -> i64
	let color = Color.Red()
	print(Color.index(color)) # 0
	return 0
```

Enums define payload-free labels in declaration order. `Color.Red()` constructs a label, and bare `Red()` works when unambiguous. Enum identity uses the ordered label sequence. `Color.index(value)`, `Color.index(Red)`, `len(Color)` and `Color.values()` provide tag indices, cardinality and a fresh array in declaration order. `values` is reserved as an enum label. Values shadow type names in `len`, which also accepts concrete generic type operands.

`let Item = Number | Word` defines a tagged union of record alternatives. Its identity uses ordered labels and payload types. `Item.Number(Number(7))` chooses a tag explicitly. `len(Item)` counts alternatives and `Item.index` accepts a tagged value, label or directly injected constructor. The union has no `.values()` method.

A union-typed binding, argument, return, record field, optional or collection element can inject a matching record. Direct constructors preserve their labels even when payload shapes coincide. Stored records and structural literals require exactly one matching alternative. Compatible records, ordinary arrays, optionals and dictionary values can be recursively rewrapped. Changed array or dictionary element types require new collection storage, with no change to keys. Injections cannot relabel already-tagged values.

`match` evaluates its subject once and covers every label exactly once. Bare labels ignore payloads. `Number(n)` binds fields in constructor order. A group `Number | Word` tests tags only. `(A | B)(x)` binds across alternatives with the same binder arity and corresponding types. Binders are immutable local values. Qualification may use a compatible enum or union containing the label. Nested field patterns and default arms are pending.

### Derived sets and generic narrowing

`let Children = Royals.Prince | Royals.Princess` and `let Adults = Royals - Children` select labels of one parent enum. Analogous aliases select union labels and exact payloads. Sets follow parent order, deduplicate union selections and use dense local tags. Aliases may be imported. Empty sets, missing subtractions and unrelated parents are errors. Singleton sets are valid. Use qualified constructors such as `Children.Prince()`. A declaration needs a set operator.

A whole-set arm such as `Children(child)` matches its intersection with the subject and binds a narrowed value with local tags. Tag-only groups can combine sets. A binder requires one named set. Overlap, disjoint arms, ambiguity and missing coverage are errors. Bare labels take precedence over ordinary set names. Named generic parameters take precedence in specialized patterns.

Generic tag-only subtraction (`S-T`, including repeated subtraction) and type-operand `|` groups involving a type parameter resolve at specialization. Conflicting declaration parents for a canonical descriptor are rejected across the linked graph. Mixed operators, bindings on compound set expressions and implicit widening are unsupported. [`Std.Types.narrow`](../stdlib/README.md) implements explicit generic narrowing.

## Structural equality

`==` and `!=` compare records by field, enums by tag, unions by tag and payload, optionals by presence and payload, arrays by length and element, and dictionaries by key/value content. Comparisons with composites containing a `Fn` are rejected, as are ordered comparisons of these aggregates. Direct `SoA` comparisons are unsupported.

## Arrays and dictionaries

`Array[T]` is rank one and can contain any supported acyclic runtime type, including other arrays. `Array[T]()` constructs an empty array and `Array[T].with_capacity(n)` reserves for a nonnegative `i64` count with length zero. `len`, `.append(value)`, iteration and checked indexed updates are supported. Appending returns an array. A shared buffer detaches on write and may lose unused capacity. Iteration snapshots the receiver.

- `[!index]` checks signed indices, including negative offsets from the end. `[?index]` instead returns `Optional[T]` for reads. Invalid checked reads and writes trap.
- `[]` needs an expected array type, for example from an annotated binding, simple variable reassignment, return, typed argument, record constructor such as `Box([])`, record field in a literal, optional payload or nested literal. Typed `.append` and `.insert` supply context from their receiver. Field/index assignment targets and unrelated generic arguments currently do not infer empty literals.
- Integer arrays support `+`, `-`, `*`, `/`, `%` and negation. Float arrays omit remainder and support explicit ternary `fma`. Operands must have the same numeric type. Scalars and singleton arrays broadcast to the common length, including zero. Other mismatches trap before cell computation. Empty results perform no cell operations. Integer and floating operations retain scalar semantics. Fusion and guarded reuse preserve snapshots, rounding and traps.
- `Dict[K,V]()` accepts `i64` or `string` keys and supported acyclic value types. `.insert(key, value)` returns a new dictionary. `[!key]` traps when missing, while `[?key]` and `.get(key)` return an optional. `len` counts entries and iteration visits a snapshot of keys in unspecified order. Dictionary literals and `OrderedDict` are pending.

### Explicit SoA

`SoA[T]()` creates an explicit column-oriented collection for a nonempty record with supported acyclic fields. Each field is an ordinary array, including record-valued fields. Rows support `len`, append, checked/optional reads and checked replacement. Reading a row gathers its fields. Row writes and append touch all columns.

`rows.field` is a zero-copy ordinary array projection with independent value semantics. `rows.field[!i]` and `rows.field[?i]` read one column cell. Cell updates on mutable roots detach only the changed column if shared. Whole-column assignment requires an ordinary array of matching element type and checks length before replacement. The incoming buffer is shared or transferred. Use the projected array for arithmetic. Direct SoA arithmetic, literals, capacity reservation and implicit conversions between row arrays and SoA are unsupported.

## Source modules and specialization

`import Path.Module alias U` resolves `source-root/Path/Module.sirius`. Module graphs must be acyclic. Use `--check-modules source-root Entry` or `--compile-modules source-root Entry output.c`. The two-argument single-file mode rejects imports and does not specialize generics.

Native emission also accepts `--split-dispatch` before the other emission options. Given `output.c`, it writes the body to `output.c`, dispatchers to `output.c.dispatch.c`, and their shared declarations to `output.c.shared.h`. Compile both C files with the same flags and link their objects with the runtime. Keep the three files together. This experimental mode still emits the whole linked program. See [split dispatch](LANGUAGE_IMPLEMENTATION.md#split-emission-and-incremental-builds).

For module compilation, experimental `--split-modules` replaces `--split-dispatch`. It additionally writes `output.c.literals.c`, a stable owner-named `output.c.module.m1_….c` for each loaded source module and `output.c.modules`, whose tab-separated rows contain a module name and the suffix to append to `output.c`. Compile and link the main body, dispatcher, literal file and every module file listed in the manifest with the same flags and runtime. The literal file is required even when the pool is empty. Module files left from an earlier build that are absent from the manifest are not inputs. Native C blocks and foreign-call wrappers remain together in the main body, in graph order, so native symbols shared across modules retain their existing visibility. Preprocessor directives in those blocks do not extend into separate module body files. Static literals remain link-owned and are registered by the entry point.

The split builder caches native objects and can reuse the complete generated C set on an unchanged build when compiler inputs are declared complete. By default, or when Sirius emission is otherwise needed, it still prepares and emits the whole graph. [Split builder](TOOLING.md#build-and-bootstrap) · [Emission details](LANGUAGE_IMPLEMENTATION.md#split-emission-and-incremental-builds)

`export` exposes functions, record types/constructors, enum and union aliases and integer constants. Module `let` constants support signed decimal `i64` literals, previous constants and imported constants. Local values can shadow them. Initializer expressions, annotations and forward references are unsupported.

Use `U.Box(3)`, `U.Color.Red()` or `U.Item.Number(U.Number(3))`. Bare module labels such as `U.Red()` must be unambiguous across public enum declarations. Imported matches accept both `U.Red` / `U.Number(n)` and three-part qualified labels. The latter can match a public union's private alternatives without exporting constructors. An imported index expression such as `U.Color.index(U.Red)` requires both qualifiers to refer to the same module. Bare three-part labels as index arguments and general re-exports are unsupported.

Named patterns such as `def first[T](values: Array[T]) -> T` infer variables from concrete arguments. Nested `Array`, `SoA`, `Dict`, `Optional` and `Fn` patterns bind variables consistently by canonical type identity. A direct call can give all named arguments in declaration order. Types used only in the result or body require explicit arguments. Those types provide context for literals and references. Local annotations and constructors can use type parameters. Unannotated parameters specialize independently and can use structural field access across different layouts.

An omitted result is inferred from the first checked return. Later returns must be compatible. Use an annotation or typed constructor for an empty first result and an annotated anchor for recursive inference cycles. Ordinary results resolve even in unused functions. A generic body is checked in its defining namespace when instantiated, including during result resolution before MIR pruning. The generic result and reachable specialization budgets are each 128 instances. Partial type lists, explicit type arguments on methods or standalone references, result-context inference and generic records are pending.

## Noncapturing function values

`Fn[parameters..., result]` is a concrete structural signature. `Fn[i64]` takes no arguments and returns `i64`. A pure named Sirius function or pure scalar C external can be passed, returned or stored as a value, including in managed aggregates. Invoke through a local name. Equality, formatting, lambdas and direct invocation of arbitrary expressions are unsupported.

A bare generic reference needs a concrete `Fn` context, or a direct call with a named `Fn` parameter pattern whose inputs can be inferred from other arguments or earlier resolved callback results. The compiler specializes it without running it. Arbitrary indirect calls do not infer generic references. Sirius callbacks must be pure transitively. See [sequential library transforms](../stdlib/README.md).

## Named scalar maps

`map_intrinsic(f, a, b, ...)` takes a statically named pure function and at least one ordinary rank-one array. Inputs and result cells are exactly `i64`, `f64` or `bool`. Shape checks precede scalar/singleton broadcasting and ascending callback execution. Empty results invoke no callbacks. Results are fresh arrays. Local function handles, fusion and buffer reuse are unsupported here.

## Program arguments and file I/O

In native programs, an entry parameter receives the executable name at index zero and user arguments thereafter. `print` and `eprint` write scalar values with a newline to stdout or stderr. Optionals need unwrapping, a default or explicit formatting.

`read_text(path)` returns `Optional[string]` (including present empty files) and reads bytes without UTF-8 validation. `write_text(path, text)` creates or replaces a file and returns success as `bool`. Text may include NUL bytes. Paths may not. File I/O is excluded transitively from function values and scalar maps. These bootstrap operations differ from the accepted [structured-result filesystem API](LANGUAGE_DESIGN.md#10-standard-library), which requires generic unions, byte arrays and interpreter-to-native adapters before migration can finish.

## Native C interop

Module-level `inline C """..."""` inserts raw text once per loaded module, in dependency/source order. `extern C def sqrt(x: f64) -> f64` declares a native symbol, optionally with `export`. Allowed parameter and result types are `i64`, `f64`, `bool` (`int64_t`, `double`, `bool` in C). Provide headers and link flags as needed. The `s_ffi_` prefix is reserved.

C shares the generated translation unit. Sirius checks signatures and trusts ordinary externals to be pure. Declare an effectful external with `extern C impure def`; it may be called in sequential code, but cannot be used directly or transitively as a `Fn` or `map_intrinsic` callback. Aggregate ABIs, opaque handles and C strings are pending. [Design contract](LANGUAGE_DESIGN.md#131-c-interop-d33)

## Reference MIR interpretation

`--interpret file.sirius [-- args...]` and `--interpret-modules source-root Entry [-- args...]` run verified MIR. Index zero of the entry arguments is the source path or module name. Supported operations include native Sirius calls and callbacks, recursive aggregates and collections, SoA lowered to columns, numeric arrays, strings, matching, text I/O and traps.

Inline C blocks are ignored, and foreign calls fail if execution reaches them; prior program output remains observable. Unsupported MIR instructions or slot types are rejected before execution. Limits are 128 call frames and 1,000,000 steps per call. Capacity checks model the host ABI without reserving native storage. This mode does not execute module bodies at compile time. Native differential tests share MIR transformations and do not independently verify them. [Interpreter tests](../tests/test_mir_interpreter.py)

Multidimensional arrays, general compile-time execution, concurrency and Unicode string APIs remain design work. [Development priorities](../TODO.md)
