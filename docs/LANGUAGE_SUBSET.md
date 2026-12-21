# Implemented language subset

This reference describes the active native compiler, not the full [language design](../LANGUAGE_DESIGN.md). Source and regression tests establish behavior; [TODO.md](../TODO.md) tracks gaps. Commands and code paths in prose are relative to the repository root. See the [README](../README.md) for a quick start.

## Design targets versus current implementation

| Area | Current compiler | Design target |
| --- | --- | --- |
| IR and execution | Checked syntax, flat typed per-function IR, explicit buffer duplication/consuming append and insert, native C11; partial interpreter for verified MIR from single files and linked modules, including named functions and recursive aggregates | General typed MIR interpretation and compile-time execution (§13) |
| Numeric types | `i64`, `f64`, `bool`; wrapping integer and strict scalar binary64 arithmetic | Strict scalar numeric types including narrower signed/unsigned integers and `f32`/`f64`; strict floating-point operations (§6.1, §7.6) |
| Arrays | Rank 1, nested arrays, specialized integer storage and generic AoS buffers; rank-one i64/f64 arithmetic and scalar/singleton broadcasting; explicit `SoA[T]` for nonempty records with independently counted ordinary columns | Static rank, dynamic shape, SoA columns, bounds proofs, broadcasting, pure transformations and fusion (§7) |
| Ownership | Typed inline aggregate slots, retained string/array/dictionary storage, CoW, explicit buffer receiver transfers, inferred borrowed/consumed parameters, explicit transfers and cleanup | Scope-based drop, buffer RC, arenas and copy diagnostics (§8) |
| Concurrency | Single-threaded execution; no task scopes, channels, `Shared[T]` or parallel array transformations | Flat-only implicit parallel transformations; proposed structured tasks, channels and move-or-freeze transfers (§8.1, §8.5–8.7, D5, D34–D35) |
| Dictionaries | Native runtime, `i64`/`string` keys, unspecified hash-slot iteration | Library implementation over buffers, structural hashable keys; separate deferred `OrderedDict` (§6.5, §7.6, §10) |
| Equality | Structural record/union/optional and dictionary content equality (including nested arrays); composites containing `Fn` reject equality; direct array equality rejected | Order-independent `Dict` equality; direct array equality remains open (D15, §6.5) |
| Strings | Byte offsets for slicing and search, checked at UTF-8 code-point boundaries; limited `str` | Validated UTF-8, Unicode APIs and `str` for all types (§9, D22) |
| Functions | Direct calls, bounded structural and named generic module specialization, named noncapturing `Fn` values with concrete runtime signatures, transitive purity checks, bounded callback specialization | Context-free generic function references, noncapturing lambda syntax, structural constraints (§5.5, §6.4) |
| Modules | Linked acyclic source graph; compile-time `i64` constant subset | General compile-time evaluation, re-exports, portable interfaces with layout and parameter conventions (§11, D31) |
| C interop | Raw module C blocks and typed `i64`/`f64`/`bool` externals, assumed pure | Further ABI types and build integration (D33) |

This table is a gap inventory, not a commitment to implement everything before
self-compilation. `Any`, runtime reflection, general pointers and GPU execution
are non-goals. Do not assume that old compiler artifact formats or every old
language extension must be restored. Proposed features and open decisions in
§14 are not settled guarantees.

## Reference MIR interpretation

`./sirius --interpret file.sirius [-- args...]` accepts one source file;
`./sirius --interpret-modules source-root Entry [-- args...]` loads and lowers an acyclic
source graph with the same specialization as native compilation. Both execute
the verified MIR prepared by the default native compiler pipeline. It supports
`i64`, `bool`, `f64`, strings, noncapturing named function values, inline records, enums, optionals and tagged unions,
recursively nested in ordinary rank-one arrays, dictionaries or record fields, including
explicit SoA values as records of ordinary columns. Supported
operations include array construction, length, signed checked and optional reads,
append, replacement, copying, snapshot preservation, rank-one numeric arithmetic
and `fma` and named Sirius scalar maps with scalar/singleton broadcasting, dictionary lookup, insertion,
iteration and record field operations,
structural equality, optional construction/default/unwrap and scalar formatting,
union construction/index/matching and payload projection, string operations
including byte lookup, substring search and joining string arrays,
control flow, direct/recursive and indirect calls, arguments, text file I/O, output and traps.
The first entry argument is the source path for single-file interpretation and the
entry name for module interpretation; subsequent elements follow `--`.
It is not a general-purpose
REPL and does not change ordinary native C compilation.

Native interop is not interpreted: an `inline C` block or an `extern C def`
declaration causes rejection before any program code runs, even if it is unused.
The latter lowers to a foreign-call MIR instruction; ordinary Sirius calls and
the built-in I/O operations remain supported. Unsupported MIR instructions or
slot types are also rejected before execution. A maximum call depth of 128 and 1,000,000 steps per function call are
interpreter guards only; native programs have no such language limits. This
mode does not support compile-time evaluation. Capacity checks model the host C
ABI, assuming a matching ABI for emitted C. They do not reserve backing storage
or reproduce native allocation failures. See
[`mir_interpret.sirius`](../src/mir_interpret.sirius) and
[`test_rewrite_mir_interpreter.py`](../tests/test_rewrite_mir_interpreter.py).
Native differential tests exercise the interpreter and C emitter, but cannot
independently validate MIR transformations shared by both execution paths.

## Native C interop

```sirius
inline C """
    #include <math.h>
    static bool is_even(int64_t x) { return x % 2 == 0; }
"""
extern C def sqrt(x: f64) -> f64
extern C def is_even(x: i64) -> bool

def main() -> i64
	print(sqrt(81.0))
	print(is_even(-4))
	return 0
```

`inline C """..."""` is raw source (no Sirius interpolation, escaping or
indentation processing inside the delimiter). Blocks are emitted once per
loaded source module, in dependency/source order, in the generated C file.
`export extern C def` participates in ordinary module visibility. Every
parameter and result must be annotated with `i64`, `f64` or `bool`. Native
prototypes use `int64_t`, `double` and `bool`, respectively. The C compiler
checks the declarations and the linker resolves the native symbols; provide
headers and any additional link flags through the native build command.
Native symbols must not conflict with generated/runtime identifiers; the
`s_ffi_` prefix is reserved for generated adapters. C source is trusted and
shares the translation unit, not an isolated sandbox.

Every external is assumed pure; no effect annotation is supported. Internal
scratch state is fine, but observable effects or hidden mutable state violate
[D33](../LANGUAGE_DESIGN.md#131-c-interop-d33). Sirius checks signatures and
MIR slots, not the C implementation. No general C strings, aggregate ABI,
opaque handles, array views, callbacks or foreign-function interpretation are implemented.
Ordinary direct calls and named scalar `map_intrinsic` work. Existing built-in `fma`
still supplies the fused array path. See `python tests/test_rewrite_ffi.py`.

## Named scalar maps

`map_intrinsic(f, a, b, ...)` applies a statically resolved named function (including
`Alias.f` or a scalar C external) to rank-one arrays and scalar arguments.
The concrete callback parameters and result must be `i64`, `f64` or `bool`;
argument cell types must match, without implicit conversions. At least one
argument is an ordinary array. Scalar and singleton broadcasting use the
ordinary arithmetic shape rule; all shape checks precede callback execution.
The output is a fresh ordinary array of the result type. Empty results do
not invoke the callback. Sirius I/O is rejected transitively; C purity is
trusted. Evaluation is in ascending element order. This intrinsic still accepts only named callbacks, not local `Fn` values.
Map fusion and intrinsic map buffer reuse remain unimplemented. The previous intrinsic name `map` is now an ordinary identifier; the reference implementation is reserved as `map_intrinsic`. See
`python tests/test_rewrite_map.py`.

## Noncapturing function values

`Fn[parameters..., result]` is structural: `Fn[i64]` denotes a zero-argument
function returning `i64`. Parameters and results may be any supported concrete
Sirius runtime type, including managed aggregates and other `Fn` values. A
concrete named Sirius function or scalar C external can be
referenced without calling it (`let f = twice`, or `let f = Alias.twice`).
The value can be passed, returned, assigned to a mutable binding or stored
in an aggregate. Invoke it through a local name (`f(x)`); invoking an arbitrary
expression directly is not supported. Function equality and formatting are
not supported. Generic function names can be referenced in a concrete `Fn`
context (for example `let f: Fn[i64, i64] = identity`) or as direct arguments
to named generic `Fn` parameter patterns. The latter bind callback input
types from the other concrete arguments or previously inferred callback
results, then infer the callback result. Argument order is not a constraint.
The referenced function is specialized without being executed; exact function
signature matching and the existing specialization limits apply. An unconstrained
name (`let f = identity`), a bare generic reference passed to an untyped
parameter, and lambda syntax remain unsupported. A concrete `Fn` context must
be available to the contextual prepass; arbitrary indirect calls do not infer
generic references from their callee. Function values must be pure, including all reachable
Sirius callees; foreign purity is trusted.

Ordinary generic functions in source modules can accept a callback and infer
its result type. A bounded MIR pass specializes known callback identities;
unknown or multiply assigned values retain dynamic dispatch. This is not a
source-level change of type. `Std.Functional.map_same(values, callback)`
transforms a same-element-type array through ordinary local indexed updates;
`map_append(values, callback, output)` appends results to a supplied typed
array. Pass `Array[T].with_capacity(len(values))` for an exactly reserved empty output of a concrete result type. `Std.Functional.map(values, callback)` constructs and reserves its own result, without any special compiler treatment of the function name.

```sirius
export def map[T, R](values: Array[T], callback: Fn[T, R]) -> Array[R]
	var result = Array[R].with_capacity(len(values))
	for i in 0..len(values)
		result = result.append(callback(values[!i]))
	return result
```

The provisional `Fn.result_type` query has been removed. Use named type
parameters to express the callback result type in constructors and annotations.
Managed callback arguments and results are supported; the C external and
`map_intrinsic` signatures remain scalar.
Import `Std.Functional` under an explicit source root. It also provides
`filter`, `fold`, `scan`, `map_with_context`, `zip_with`, `generate`,
`map_indexed`, `count_if`, `find_index`, `any` and `all` as ordinary named
generic functions. `zip`, `enumerate` and `partition` use inferred structural
record results; `partition` also accepts contextual generic predicate references.
See the [library reference](../stdlib/README.md) for their
ordering and empty-input contracts. Library transforms use sequential traversal,
not N-ary broadcasting or fusion. See `python tests/test_rewrite_functional_core.py`,
`python tests/test_rewrite_callback_result.py` and
`python tests/test_rewrite_function_values.py`.

## Source modules and specialization

Entry files and imported modules must be valid UTF-8, including comments and
inline C blocks. The compiler reports malformed sequences by line and by the
one-based byte column where the sequence starts.

Source-module loading and initial linking live in
[`src/modules.sirius`](../src/modules.sirius), [`src/semantic.sirius`](../src/semantic.sirius)
and [`src/lower.sirius`](../src/lower.sirius). `import Path.Module alias Local`
resolves modules under `source-root/Path/Module.sirius`. Acyclic dependencies
are checked in source order and linked dependency-first. Private declarations
are not visible through aliases; exported function signatures, record types,
record constructors, enum types, union aliases and integer constants can be referred to from the
importing module where supported. Types share one canonical descriptor table;
function IDs are stable in traversal/source order, not dictionary order.
The source-module CLI is:

```sh
./sirius --check-modules source-root Entry
./sirius --compile-modules source-root Entry generated.c
```

For example, `import Util alias U` permits `U.make(3)` and a
`let value: U.Box = U.Box(3)` for an exported record `Box`.
Exported enum and tagged-union aliases use three-part names for labels:
`U.Color.Red()`, `U.Value.Number(U.Number(3))`,
`U.Color.index(U.Color.Red())`, and match arms such as
`(U.Value.Number | U.Value.Word)(n, text)` when their payload binder types
agree. Index expressions also accept bare module-qualified labels such as
`U.Color.index(U.Red)` and `U.Value.index(U.Number)`, with no runtime payload
construction. This subset requires the receiver and label qualifiers to name
the same defining module (different aliases are allowed), and a two-part
union label must refer to an exported record constructor. Local value bindings
still shadow the argument's import alias. General cross-module label resolution
and three-part bare label arguments are not implemented. A public union's private record alternatives remain matchable via
`U.Value.Alternative`, but private record *constructors* are not exported.
Direct enum calls such as `U.Red()` are also supported when exactly one
exported enum declaration in `U` has that label. Multiple public declarations
with the same label are ambiguous, even if structurally identical; use
`U.Color.Red()` to disambiguate. Private enums do not contribute direct labels.
The defining module's alias environment is retained for generic specializations.
The existing parser restrictions on intrinsic method spellings in two-part
calls still apply. Direct module-qualified patterns (`U.Red`, `U.Number(n)`)
resolve exported enum labels and record constructors, including grouped and
mixed two-/three-part patterns. Enum labels must be unambiguous and compatible
with the scrutinee type; record alternatives must have the matching label and
compatible payload shape, even when ignoring the payload. Private record
alternatives still require the public union's three-part name when qualified.
Imported positional match bindings use the declaring module's constructor
field order; canonical descriptor field order is never substituted.
Imported function calls are statically checked (including nested and
transitive dependencies); exported functions may accept and return records,
arrays, optionals and dictionaries. C emission, ownership and CoW are shared
with the single-file compiler. The original two-argument single-file CLI is
unchanged, and deliberately rejects sources that contain imports.

Module-level `let` supports the bootstrap subset of compile-time integer
constants: signed decimal `i64` literals, references to previously declared
local constants, and qualified references to exported constants in dependencies.
For example, `export let LIMIT = 32` exposes `U.LIMIT` to importers of `U`.
Functions (including generic specializations) see constants in their defining
module; local bindings shadow them. Integer values are lowered into ordinary
IR constants, without runtime globals or initialization. Unused declarations
are checked too. General initializer expressions, non-integer constants,
annotations and forward constant references are not supported yet; `let A = B | C`
continues to declare a union alias in this subset.

The module-linking path supports a first stage of **generic specialization**:
parameters may omit their type annotations and the result may be omitted when
it has a statically determined result rule. For example:

```sirius
# Utility.sirius
export def identity(value)
	return value
export def length(values)
	return len(values)
```

Named type parameters are also supported in linked functions:

```sirius
export def pair[T](first: T, second: T) -> Array[T]
	return Array[T]().append(first).append(second)
```

Type variables are inferred from concrete arguments, including nested `Array`,
`SoA`, `Dict`, `Optional` and `Fn` patterns. Repeated variables must
agree on canonical type identity. Type parameters may occur in local type
annotations and existing typed constructors. They do not escape the defining
function or become runtime values. Named generic functions may infer their
result. Direct calls can supply all named parameters explicitly, in declaration
order, including through an import alias (`Utility.pair[i64](1, 2)`). Parameters
used only in the result or body require an explicit list. Explicit types must
agree with argument patterns and provide context for array/record literals and
function references. Omitted annotations are still allowed independently;
unannotated structural access, e.g. `def tail_length(animal) -> f64`, works with
distinct record layouts containing a suitable field. Partial explicit lists,
explicit type arguments on method syntax or standalone function references,
result-context inference, generic records and inference of empty untyped array
arguments from other arguments are not implemented. See
[`tests/test_rewrite_named_generics.py`](../tests/test_rewrite_named_generics.py).

For functions without a return annotation, the concrete checker infers the
result from the first checked return expression. Later returns must be
compatible with that type and receive its contextual typing. An untyped empty
array in the first return still requires an annotation or a typed constructor.
The result can depend on multiple independent argument types, local
computation, aggregate construction, indexing and other function calls.
Concrete ordinary functions have their results resolved before module body
checking and export, even if they are unused. This includes functions used
as first-class values. Generic bodies are checked in their defining module,
including private helpers and types. Unused templates are parsed and their
declarations validated, but their bodies need not be type-correct until
instantiated. An inferred call is resolved even if its enclosing branch will
subsequently be pruned from MIR.

Concrete results are cached by defining declaration and canonical argument
types. An unresolved recursive inference cycle requires an explicit return
annotation; annotated calls can be used as recursion anchors. The result
resolver uses an explicit dependency worklist without a native checker nesting
limit. Deep acyclic forwarding chains do not require annotations. The inferred
generic result cache and reachable MIR specialization worklist each have a
128-instance limit; ordinary inferred signatures do not consume either limit.
The linker removes unused templates before IR verification and C emission.
Generated C is deterministic, and managed values retain ARC and CoW semantics.
See [`tests/test_rewrite_generics.py`](../tests/test_rewrite_generics.py) and
[`tests/test_rewrite_inferred_generics.py`](../tests/test_rewrite_inferred_generics.py).
The standalone semantic interface uses the same concrete result resolver.
`main` has the entry signature described below. Generic specialization in the two-argument single-file CLI,
source-to-source re-exports and some constructor/type forms remain deferred.
Modules must form an acyclic graph. See
[`tests/test_rewrite_modules.py`](../tests/test_rewrite_modules.py),
[`tests/test_rewrite_linked_modules.py`](../tests/test_rewrite_linked_modules.py),
and [`tests/test_rewrite_imported_unions.py`](../tests/test_rewrite_imported_unions.py).

## Lexer and executable subset

The lexer uses compact integer kinds derived from
`TokenKind.index(label)`. These indices are internal to the rewrite, not
compatible with the removed compiler's serialized codes. Token positions are
byte offsets. Test with `python tests/test_rewrite_lexer.py`.
For paired native lexer timings run `python tools/benchmark_rewrite_lexer.py`;
this does not measure end-to-end compilation.

The current compiler requires one entry `def main() -> i64`, `def main(args) -> i64`,
or `def main(args: Array[string]) -> i64`. Function bodies accept integer
expressions (`+`, `-`, `*`, `/`, `%`, `&`, `|`, `<<`, `>>`, unary `-`, and parentheses), `let` and `var`
bindings, assignments (`=`, `+=`, `-=`, `*=`, `/=`), integer `print`,
`if`/`elif`/`else`, `while`, early `return`,
`break`, `continue`, `condition else return value` (also `break`/`continue`),
and `for i in start..end`. Guards evaluate the condition once and evaluate the
exit only when it is false. They reuse ordinary branch and exit nodes.

## Scalar floating point

`f64` is IEEE binary64. Decimal and exponent literals (for example `0.1`, `.5`,
`2e-10`) are rounded to nearest, ties to even, by the compiler using integer
arithmetic. Unary minus is separate and preserves negative zero. Overflow
rounds to infinity; underflow rounds to subnormal values or zero.

Scalar `+`, `-`, `*`, `/`, unary `-` and comparisons support two `f64` operands
where applicable; `%` and bitwise operators do not. Division is IEEE division,
including infinities and NaNs on zero divisors. Signed zeros compare equal and
NaN is unequal to every value, including itself. The same comparison rules
apply to floating values inside records, optionals, unions and collection
contents (including nested arrays and dictionaries with supported key types).

`f64(i64)` rounds to nearest, ties to even; `i64(f64)` truncates toward zero
and traps on NaN, infinity or values outside `[-2^63, 2^63)`. There is no
implicit numeric promotion; contextual integer-to-float literal adoption is
not implemented. `print`, `eprint`, `str` and interpolation use 17 significant
digits for finite floats (not necessarily the shortest representation), and
`nan`, `inf`, `-inf` for nonfinite values. NaN payload/sign is not a portable
semantic guarantee. The native backend requires binary64 evaluation with the
normal round-to-nearest environment and disables implicit contraction; build
both generated C and the runtime without fast-math or unsafe floating-point
flags; explicitly use `-ffp-contract=off` (Clang `-ffp-contract=fast` can
override source pragmas).

Arrays and SoA columns of `f64` use ordinary generic contiguous `double`
cells; scalar element access, updates and elementwise arithmetic are supported.
`fma(a, b, c)` computes a single-rounding binary64 multiply-add; ordinary
`a * b + c` remains two separate operations. Each argument must be `f64` or
`Array[f64]`, with no implicit promotions. With all scalar arguments the
result is scalar, otherwise it is an ordinary array. Typed signatures can
infer this result; independently untyped operands may require a return
annotation. Strict floating addition, subtraction, multiplication, negation
and explicit FMA can fuse and use guarded buffer reuse. Floating module
constants, floating dictionary keys, other numeric widths and deterministic
reductions are pending.

## Enums, unions, matching and equality

Payload-free enums support ordered labels and a dedicated scalar tag type:

```sirius
enum Color
	Red
	Green
	Blue

def main() -> i64
	let red = Red()                  # Color.Red() also works
	let green = Color.Green()
	let index = Color.index(green)   # 1: declaration order
	let fixed = Color.index(Red)     # 0: label without construction
	print(index)
	print(fixed)
	return 0
```

Enums have canonical structural types based on their *ordered* label sequences.
Matching sequences are compatible; reordering labels changes the type. Bare
constructors must identify an unambiguous label. Equality (`==`, `!=`), function
parameters/results, record fields, arrays, dictionaries, optionals and CoW
snapshots are supported. Unlike integers, enums cannot be used in arithmetic
or printed implicitly; use `.index` for an explicit integer representation.
The rewrite compiler sources use direct label calls with typed contexts,
including typed local bindings before enum reassignment for compatibility
with the original bootstrap. This does not change payload-bearing union
construction.

`len(Color)` produces a compile-time `i64` constant (3 above), while
`Color.values()` returns an ordinary `Array[Color]` in declaration order.
For example, `for c in Color.values()` visits each tag once. The result is
constructed using the normal array path and supports CoW snapshots; static
array backing is not implemented. `len(Distance)` similarly counts the
alternatives of a payload-bearing union, but `Distance.values()` is invalid.
Exported types support `len(Alias.Color)` and `Alias.Color.values()`.
An in-scope value shadows a type name in `len`, including a local record
that shadows an import alias. A concrete generic type parameter may also
be used as the direct operand of `len`. Type names are not general runtime
values, and enum instances are not valid length operands. `values` is
reserved as an enum label. Module-level integer constant declarations
still accept only their existing restricted initializers, not `len(Type)`.
Derived enum types can select qualified labels and combine or subtract sets
from a single canonical parent enum:

```sirius
enum Royals
	King
	Queen
	Prince
	Princess
let Children = Royals.Princess | Royals.Prince
let Adults = Royals - Children
let KingOnly = Adults - Adults.Queen
let Everyone = Children | Adults
```

The result uses the parent's declaration order, with fresh dense zero-based
tags. Repeated selections of the same label are deduplicated. Subtraction is
binary; an absent label or an empty result is an error. Singleton derived
enums are valid. Subsets may refer to earlier aliases, including exported
aliases through imports. They do not introduce new unqualified constructors:
use `Children.Prince()`, not `Prince()` (which still constructs `Royals`).
Ordinary enum operations (`len`, `index`, `values`, individual-label `match`,
aggregates and generic specialization) apply unchanged. Runtime type identity
remains the ordered label sequence. A declaration-only root map preserves the
parent across imported aliases, even when structurally identical subsets come
from different parents. Set operands with different canonical parents are
rejected, even if they have disjoint labels. The syntax requires a set
operator; a lone qualified name still denotes a module constant reference.
The same set operators work on subsets of a canonical payload-bearing union,
including singleton derived unions. Each selected alternative retains its
parent's exact payload descriptor and declared binding order. Imported and
re-exported union subsets retain pattern metadata without exposing private
record constructors. Subsets sharing one parent may contain different payload
shapes, but a given label's payload type cannot change.

Whole-subset patterns match the intersection with the subject's alternatives:

```sirius
def classify(value: Royals) -> i64
	match value
		Children(child)
			return Children.index(child)
		Adults
			return -1
```

A subset arm without a binder tests only membership. `Children(child)` binds
an immutable value with the named subset's type and local tags. For a union,
the corresponding payload is preserved (ordinary value/CoW semantics). Use
nested matching to destructure that value. Subset arms can be combined with
`|` for tag-only matching; a narrowed-value binder requires a single subset
pattern. Duplicate coverage, non-exhaustive matches, disjoint patterns and
unrelated or ambiguous parent origins are rejected. Qualified alternatives can
refer to a parent-sharing type that contains the label. Unqualified label names
retain precedence over whole type names. If several visible aliases associate
a subject's structural descriptor with different roots, the compiler rejects
whole-subset patterns rather than inferring an origin. Tag-only subset matching
uses ordinary `TagTest`/`TagAny` MIR; bound subset values use existing branches,
constants, field reads, record construction and union construction.

Named generic type parameters can be used as whole-subset patterns. A
parameter used in an unqualified pattern takes precedence over an alternative
with the same spelling. A tag-only `S-T` (including repeated subtraction)
resolves at specialization using the declaration set rules, rejecting empty
sets and subtraction of absent labels. Tag-only `|` groups composed of type
operands and containing a type parameter resolve as set unions, deduplicating
labels within that arm. Ordinary grouped constructor patterns retain their
existing duplicate and binding rules. No temporary type or runtime set is
created for a tag-only expression. For example, the standard library provides
[`Std.Types.narrow`](../stdlib/Std/Types.sirius):

```sirius
export def narrow[S, T](value: S) -> Optional[T]
	match value
		T(narrowed)
			return T?(narrowed)
		S-T
			return T?()
```

Call `N.narrow[Royals, Children](royal)` after importing `Std.Types alias N`.
The target must be a nonempty proper subset of the source with the same parent
and exact corresponding payload types. For generic patterns, parent origins
are tracked by canonical type ID across the entire linked source graph, so
conflicting origins for a structural descriptor are conservatively rejected
even if the aliases are private to distinct modules. This permits specialization
in a module that cannot name the concrete types without changing structural
identity. Mixed operator expressions, compound set-expression bindings,
qualified generic constructor patterns outside set expressions remain unsupported.
Cross-parent set operations and implicit subset widening are excluded by design.
Explicit reconstruction through matching is available; integer-to-enum
conversion is not implemented.

Record-based labeled unions support ordered alternatives and explicit
`Union.Label(record)` construction:

```sirius
rec Meters(value: i64)
rec Feet(value: i64)
let Distance = Meters | Feet

def main() -> i64
	let first: Distance = Distance.Meters(Meters(7))
	let second = Distance.Feet(Feet(8))
	print(Distance.index(first))   # 0
	print(Distance.index(second))  # 1
	return 0
```

The stored tag is the label's **declaration-order index**, even when record
payloads have identical structural types. Payloads are owned inline with the
tagged value, with retain/release for managed fields. Unions work as function
parameters/results, optional payloads, array elements and dictionary values;
copying preserves value semantics and CoW. Union descriptors are canonical for
the same ordered sequence of label names and payload types. Record-to-union injection is contextual: typed bindings, function arguments,
returns, optional construction, array literals/append/indexed updates,
dictionary inserts, and record fields accept a matching payload. A direct
constructor such as `Feet(5)` chooses its declared label even when another
variant has the same structural payload type; a stored record can be injected
only when **exactly one** alternative has its shape. Ambiguous stored records
produce an error instead of arbitrarily choosing a tag. Already-tagged unions
cannot be relabeled by an implicit or explicit conversion.

Record and union aliases resolve in declaration order, so records may contain
previously declared union aliases (`rec Holder(value: Distance)`). Forward or
cyclic references remain invalid. Contextually typed array literals accept
mixed union variants, including nested literals, while untyped literals stay
homogeneous. Converted records are copied into explicit typed union slots;
ARC, branch targets and CoW snapshots are preserved in native output.
Direct `.index` calls also accept contextually injected constructor expressions,
but not stored untagged records (even when their shape uniquely matches).
`tests/test_rewrite_contextual_unions.py` covers success and failure cases.
Already-constructed `Array[T]`, `Optional[T]`, and `Dict[K,T]` values can be
contextually rewrapped to the corresponding union-containing aggregate when
every recursively mapped record type has **exactly one** compatible union
alternative. For example:

```sirius
rec Number(value: i64)
rec Word(value: string)
let Item = Number | Word

def main() -> i64
	let raw = [Word("first"), Word("second")]
	let tagged: Array[Item] = raw
	print(Item.index(tagged[!0]))  # 1
	return 0
```

For a changed array/dictionary element type, conversion allocates a **new**
collection and recursively converts its elements; it is not a constant-time
CoW pointer cast. Optionals recursively convert their present payload and
preserve absence. Live or borrowed sources are copied; last-use owned sources
may move children without changing any observable snapshot. Nested arrays, dictionaries, and optionals may be rewrapped, but
structurally ambiguous stored records and already-tagged unions cannot be
relabeled. Distinct dictionary key types cannot be coerced. The typed
`RewrapValue` IR instruction is checked before code emission and uses
generated C helpers with owned results. Setting `take_input = true` requires
a distinct, managed, owned source with no surviving uses or loans. The runtime
uniqueness check applies at each nested collection; the private whole-buffer
release helpers require all stored credits to have moved and are never used on
shared storage. `tests/test_rewrite_aggregate_rewrap.py` and
`tests/test_rewrite_rewrap_take.py` cover these operations with ARC and
invalid-program checks.
`==` and `!=` compare records, optionals, enums and unions structurally:
records compare corresponding canonical fields, unions compare both their
label and payload, and optionals distinguish absent from present values.
Nested arrays and direct or nested dictionaries compare their contents (dictionary
insertion order is irrelevant), without copying or consuming owned payloads.
Direct array comparison remains disallowed. Ordered comparisons of these
aggregate types are rejected. `tests/test_rewrite_equality.py` exercises
native semantics, invalid programs and ARC; `tests/drivers/equality_ir_test_driver.sirius`
checks typed instruction verification.

Exhaustive `match` is supported for enums and record-based unions:

```sirius
rec Meters(value: i64)
rec Feet(value: i64)
let Distance = Meters | Feet

def length(value: Distance) -> i64
	match value
		Meters(n)
			return n
		Feet(n)
			return n * 2
```

Arms are checked by **label**, not by structural record shape, and every
alternative must appear exactly once. Positional binders follow each record's
constructor field order (the compiler maps them to canonical field storage),
are immutable and local to their arm, and own managed payload snapshots.
A bare tag ignores the payload. The scrutinee is evaluated once; unmatched
runtime tags trap rather than falling through. `match` also supports enum
labels without payload binders. A tag-only group, `Meters | Feet`, shares one
body even when the payload shapes differ. To bind fields across alternatives,
use a parenthesized group: `(Meters | Feet)(n)`. The checker verifies the
binding count for **each** alternative, requires corresponding binder types to
be identical, and resolves canonical field offsets separately for each label.
The shared body runs once for the selected tag and its managed binders own
CoW-safe snapshots. `(Meters)(n)` and `(Red | Green)()` are also accepted;
`Meters(n) | Feet(n)` is not a supported grouped pattern spelling.
Patterns may qualify alternatives with an existing type name, for example
`Distance.Meters(n)` or `(Distance.Meters | Distance.Feet)(n)`. The checker
requires that the qualifier describe the scrutinee's canonical enum/union
type; structurally equivalent type aliases are accepted. Qualified and bare
references to the same tag count as duplicates, including across grouped arms.
Shared binders retain the same positional and ownership rules. Imported
`Alias.Union.Label` and `Alias.Enum.Label` work with linked source modules,
including shared bindings for qualified union alternatives. Only exported type
aliases are accessible; a public union can nevertheless be destructured when
its underlying record declarations are private. Nested field patterns and
wildcard/default arms remain unsupported.
`python tests/test_rewrite_unions.py` covers the native subset and ARC;
`tests/drivers/union_ir_test_driver.sirius` checks type/IR verification.
`python tests/test_rewrite_enums.py` checks enum native execution, invalid
sources and ARC; `tests/drivers/enum_ir_test_driver.sirius` checks enum typed IR invariants.

## Functions, optionals and records

The compiler supports multiple functions with annotated parameters
and results, including scalars, records, enums, unions, function values and
supported collection and optional types. It collects all signatures
before checking bodies, so direct calls, forward calls and mutual recursion work
natively. Parameters are immutable locals; functions have
separate scopes and typed slot storage. Checked calls retain resolved function
IDs and result types. The verifier checks call signatures, returns and definite
initialization in every function, including unused helpers. Arguments evaluate
once in source order. C declarations precede definitions. The default ownership pipeline infers borrowed and consuming managed parameters.
Borrowed arguments do not add a credit; ordinary consuming calls retain an
argument or transfer an eligible dead argument, at most once per slot. The
callee initializes its parameter slots directly. Call results transfer
ownership to the caller. Duplicate declarations, invalid arguments and mismatched
returns fail during checking.
Definitions of the builtins `len`, `str`,
`print` and `eprint` are reserved. Calls are currently expressions; standalone
call statements are not yet supported. Checked IR carries a shared `Types.TypeTable`:
type IDs index canonical descriptors, and an `Optional` descriptor contains its
payload type ID. Interning reuses equivalent types, including nested optionals;
there is no separate `OptionalI64` kind or optional bit in a type ID. Verification
checks descriptor/cache consistency and rejects invalid or cyclic payload links.
The compiler consults descriptors to select type-specific optional storage.
Executable optionals can contain scalars, strings, records, arrays, dictionaries
and nested optionals. Present optional values own their payload: copying, calls,
returns, unwrapping and defaults retain managed contents, while overwrites and
returns release them. Explicit optional constructors use `T?(value)` for a present
`Optional[T]` and `T?()` for an absent one, where `T` is a supported type
expression: `i64?(5)`, `Binding?()`, `Array[string]?(names)` or
`Optional[i64]?(i64?())` for `Some(None)`. They evaluate the payload exactly
once, require its type to match `T`, and preserve ownership across calls and
aggregate updates. `Optional[T]` remains the type annotation syntax; `T?`
without a constructor call is not yet valid in annotations. `items[?index]` and `dict[?key]`
return `Optional[T]` without trapping; `items[!index]` and `dict[!key]`
remain checked and trap when missing. Optional values can also be stored
inside records, arrays and dictionaries, including as nested optionals. Record
descriptors contain canonical fields; `Array[i64]` and `Array[string]`
have canonical element descriptors. Dictionary descriptors are canonical for `i64` or `string` keys and any supported acyclic value type.
Run `python tests/test_rewrite_frontend.py` and
`python tests/test_rewrite_functions.py` from the repository root for checking,
native execution, string snapshots and ARC coverage.
`python tests/test_rewrite_types.py` covers canonicalization, malformed tables,
type-table snapshots and optional IDs that differ from the default table,
including native execution, C emission and ARC auditing.

`rec` declarations support scalar and previously declared composite field types,
including records, enums, unions, optionals, arrays, dictionaries, SoA and
function values. Records support positional construction, field reads, local
bindings/assignment, and function parameters and results. Record declarations may
appear after function uses, but record and union field types must be declared
earlier. Constructors evaluate
arguments in declaration order; canonical layouts sort fields by name. Different
record names and declaration orders share a type when their field names and types
match. Concrete annotations require matching field sets, as in the original
compiler. A `var` record binding supports direct field assignment (`p.field = x`)
and compound field updates (`+=`, `-=`, `*=`, `/=`) for the existing field
types. The root must be a mutable local, not a function parameter or `let`.
Field/index paths such as `outer.inner.text`, `outer.inner.values[!i]` and
`records[!i].inner.text` update copied intermediate values and write them back
to the root. Index expressions are evaluated once; compound assignments read
the selected element before evaluating the right-hand side. Compound dot-call
assignment (`target .= method(args).other()`) uses the same path machinery.
It supports built-in collection/string methods and ordinary functions in the
same module whose first parameter is named `this`, including generic functions
in module compilation. Ordinary value-receiver dot calls use the same call
resolution; built-in method spellings retain priority. The final result must
have exactly the target's canonical type, without implicit injection or
rewrapping. Destructuring targets, imported extension-method lookup and direct
function-valued field calls are not supported. An ordinary extension call
conflicting with a function-valued field is rejected. Run
`python tests/test_rewrite_dot_assignment.py` for evaluation order, types,
checked paths, ownership and CoW regressions. Fields are updated in the
binding's owned record slot, with retain/release for replaced strings, arrays, and
nested record values. Other copies retain their previous values. Nested
records, strings and arrays preserve snapshots across copies, calls,
reassignment, loops and early returns. C emission uses typed structs and the
existing string/array retain/release operations. IR verification checks constructors, field indices,
copy and update types and initialization. Nested records must refer to earlier
declarations (cycles and forward references are not supported).
Explicit structural record literals (`{z = "text", a = [1, 2]}`) infer their
canonical field types without a `rec` declaration. Fields evaluate left to right
in source order, regardless of canonical layout; `{}` is the empty record.
Comma-separated explicit field names must be distinct. Literals share the same
type and value semantics as structurally matching named constructors, including
across modules and in inferred function results. Known record contexts propagate
field types to nested literals and permit ordinary conversions, e.g.
`let item: Item = {z = "text", a = []}` when `Item.a` is `Array[i64]`.
Without a known context, empty array fields require an explicit element type.
A literal has no constructor label: injection into a union requires an
unambiguous matching alternative. See
[`test_rewrite_record_literals.py`](../tests/test_rewrite_record_literals.py).
Spreading, field deletion, duplicate-field override syntax, destructuring,
recursive or forward record references, constructor bodies, and direct record
formatting remain unimplemented.
`python tests/test_rewrite_records.py` covers native behavior,
canonical aliases, constructor order, invalid records and managed-field ARC.

## Structural equality

Direct `==`/`!=` on records, unions, optionals and dictionaries compare
contents, recursively including nested array and dictionary values. Function
values have no equality operation: a composite containing `Fn` at any nesting
depth is rejected at compile time, rather than comparing internal function
handles. Direct array `==`/`!=` remains rejected pending D15, even though
arrays can be compared when nested in a comparable composite. See
[`test_rewrite_equality.py`](../tests/test_rewrite_equality.py).

## Arrays and dictionaries

`SoA[T]()` constructs a distinct, experimental column-oriented collection. `T`
must be a nonempty record with supported acyclic runtime field types (including strings, arrays, dictionaries, records, optionals, unions and explicit nested SoA). Each top-level field is stored as an ordinary array of its type; record-valued columns are not recursively transposed. `len`, row
append, checked/optional row indexing, row replacement and snapshots use the
existing collection operations; extracting a row gathers its fields and writing
one scatters them. `rows.field[!i]` reads a single column cell directly. On a
mutable root, `rows.field[!i] = value` and integer compound assignments
(`+=`, `-=`, `*=`, `/=`) write a single cell, including through nested value
paths. Negative indices work as for checked row access. A shared column is copied on write, while untouched columns remain shared;
row updates and appends touch all columns. `rows.field` returns an ordinary
`Array[FieldType]` sharing the column buffer; subsequent updates to either value
use independent CoW. The projection can be returned from functions, passed to
ordinary array operations, or stored in other collections. Optional column
indexing (`rows.field[?i]`) follows the ordinary array rules, including negative
indices. Whole-column assignment (`rows.field = values`) on a mutable root requires an ordinary array of the matching element type and exactly the same length as `rows`; a mismatch traps before replacing the column. The incoming buffer is retained or transferred, not copied. Use a typed empty array constructor such as `Array[i64]()` when replacing an empty column.
There is no implicit `Array`/`SoA` conversion or SoA array literal. Explicit SoA uses ordinary array backing storage and requires no special
native build flags. Ordinary arrays always retain row-oriented storage.

`Array[T]` supports arbitrary acyclic nesting of supported runtime element types,
including scalars, records, enums, unions, optionals, dictionaries, function
values and other arrays (for example, `Array[Array[Token]]`). Nonempty
literals (`[1, 2]`), `Array[T]()` for explicitly typed empty arrays, annotations, function
parameters and results, `Array[T].with_capacity(n)` for typed empty reservations, `len(array)`, `.append(value)`, checked `[!index]`
reads, `for item in array`, and mutable local indexed updates (`a[!i] = value`,
`a[!i] += value`, etc.) work through the native backend. Negative indices count
from the end for both checked `[!index]` and optional `[?index]` reads.
`with_capacity` accepts a nonnegative `i64` expression evaluated once. Its
result has length zero; append initializes cells, and unused capacity may be
lost when detaching shared storage. Explicit `SoA[T]` is not supported by this
constructor. No uninitialized element or writable span is exposed. See
`python tests/test_rewrite_array_capacity.py`.
Numerical operators `+`, `-`, `*`, `/`, `%` and unary `-` accept ordinary
`Array[i64]`. Binary operations accept another integer array or an `i64`
scalar in either order. Equal lengths are used directly; length one
broadcasts to the other length, including zero. Other length mismatches
trap before evaluating cells. Empty results perform no cell operations.
Integer wrapping and division/remainder traps match scalar operations.
`Array[f64]` accepts `+`, `-`, `*`, `/` and unary `-` with the same shape
rules, using `f64` scalars and IEEE binary64 division (including zero divisors).
Negation preserves signed zero; mixed integer/float operands and floating
remainder are rejected. `fma` accepts three compatible operands; all array
lengths must agree or be singleton (zero with singleton yields zero), and the
whole shape is checked before computing cells. Float results are ordinary
generic arrays.
Each kernel returns an owned array, preserving input snapshots. Unfused operations allocate a fresh result; fused integer and floating operations can reuse uniquely owned input storage when shape and alias checks permit. Eligible integer and floating-point array-field self-transformations in records and SoA also reuse uniquely owned arrays through ordinary consuming aggregate helpers. SoA replacement preserves the previous column extent; a closed numeric region with only one array operand proves this automatically, and other cases check it.
For example, `rows.mass = rows.mass * 3 + offset` computes an array result
then replaces the column after checking its length. Eligible straight-line
expressions can fuse two or more integer wrapping or strict binary64 operations
(`+`, `-`, `*`, unary `-`, plus explicit `fma` for floating values) into a single result, including direct column
replacement in larger functions. Floating kernels preserve operation order,
rounding and signed zeros; no implicit FMA or reassociation.

The optimizer requires a dependency-closed single-basic-block region with no
escaping intermediate definitions. Division, remainder, observable effects
and control-flow edges remain boundaries. Not all expressions are eligible;
nonselected operations retain ordinary evaluation.
Nested arrays and direct SoA arithmetic are not numeric operands. Use
`Array[i64]()` or `Array[f64]()` for an empty arithmetic operand without an expected type.
Result inference handles homogeneous numeric literals and parameter-derived
arrays; a generic result depending on two independent untyped operands
can still require an explicit return annotation.

An empty literal `[]` takes its element type from an expected array type in an
annotated binding, reassignment to a mutable array binding, typed return,
typed function argument, record constructor, nested contextually typed array
literal, explicit optional payload, or
collection method argument (`.append([])` on `Array[Array[T]]` and
`.insert(key, [])` on `Dict[K, Array[T]]`). The resolved receiver supplies
the argument context before checking its literal, including nested array
literals and contextual union elements. This works for chained calls and
specialized generic bodies, and the original contexts also work for imported
signatures and constructors. Unconstrained `[]` is rejected; there is no
default element type. Plain reassignment uses the existing binding type,
including in shadowed scopes and specialized generic bodies; this does not
yet propagate context from field or indexed assignment targets.
Out-of-range optional reads return `None` while checked reads and writes trap. Array iteration snapshots
its receiver once and binds an immutable element on each iteration. Copies and
function parameters preserve prior values through reference counting and CoW.
`Array[string]` supports inferred nonempty literals (`["a", "b"]`),
`Array[string]()` empty construction, annotations, function calls, iteration,
checked reads and value-preserving append/set operations. Generated C uses the
existing generic `S_Array` storage with copy/drop callbacks derived from the
canonical element descriptor; `Array[i64]` keeps its specialized `S_Array_i64`
representation. C emission derives managed element copy/drop and reads
from the canonical element descriptor instead of enumerating nesting depths.
Arrays of records use `S_Array` with layout-specific copy/drop callbacks. They support
records with supported nested and managed fields, positional construction,
`Array[RecordName]()` construction, snapshots, append, checked indexing,
assignment of whole elements, iteration, parameters and results. Record-array
reads return owned record values; CoW updates do not mutate other copies.
Mutable arrays also support `tokens[!index].field = value` and compound
field updates on record elements. The index is evaluated once; the element
is read as a value, updated, and written back through the array CoW path.
Generated C retains and releases array values across copies,
function calls and returns.

`Dict[K,V]` supports `i64` and `string` keys and supported acyclic value types,
including function values and recursively composed records, optionals, arrays,
SoA and dictionaries. It supports empty `Dict[K,V]()` construction, `.insert(key,
value)` returning a new dictionary, `len(dict)` and checked `dict[!key]` reads.
Checked reads trap on missing keys; `.get(key)` and `[?key]` instead return `Optional[V]`
for any supported dictionary value type, including managed records and nested
aggregates. Generic native dictionary storage retains/drops managed keys and
values and uses CoW when an earlier snapshot exists. Dictionaries can be passed
to functions and embedded in records or arrays. `for key in dict` iterates
over keys (not values), with owned string keys and a stable snapshot of the
source dictionary even if a mutable binding is subsequently reassigned.
Iteration order currently follows hash slots and is not specified; do not rely on
it for deterministic output. This conforms to the unordered `Dict` design
(§6.5, §7.6, §10). `OrderedDict` and dictionary literals are not implemented.
Run `python tests/test_rewrite_dictionaries.py`
and `python tests/test_rewrite_optionals.py` for ARC, snapshots, missing-key
behavior, invalid types and managed defaults.

An unconstrained empty literal `[]` is rejected; use `Array[T]()` or
a supported expected-type context described above. Array-valued fields in records can be constructed, read,
replaced and recursively updated, including paths such as
`state.nodes[!i].right = target` and `forest.trees[!i][!j].text = value`.
Generated C reuses generic array copy/drop callbacks. Direct array formatting and
general array methods remain unsupported. For array, nested-update and ownership
regressions, see the [testing guide](TESTING.md#focused-suites-by-affected-area).

## Program arguments and file I/O

An entry parameter receives an `Array[string]` containing the executable name at
index zero and the supplied arguments thereafter. It is an ordinary immutable parameter: local
updates preserve other snapshots. The interpreter supplies a source path or module
entry at index zero instead, as described above.

`read_text(path)` takes a string and returns `Optional[string]`: a successful
read includes empty files, while a failed read returns `None`. The current runtime
reads bytes without validating UTF-8. `write_text(path, text)` takes two strings,
creates or replaces the file and returns `bool` for success. It writes the
string's bytes, including embedded NULs; paths containing NUL are rejected.
File operations are excluded from function values and
scalar maps, including through their callees. See [`test_rewrite_io.py`](../tests/test_rewrite_io.py) for native
arguments, byte preservation, failure cases and Windows Unicode paths.

## Control flow, strings and arithmetic

Ranges are ascending and
half-open and bind an immutable local `i`. Bound expressions are evaluated
before iteration; for compatibility with the existing compiler, a bare mutable
upper-bound name remains live (use `end + 0` to snapshot its value).
`continue` advances the range counter before retesting. Every reachable exit
path must return a value matching the function's declared result.
String literals, `string` annotations, bindings, assignment, `+`/`+=`,
comparisons, `len(string)` (UTF-8 byte length), and printing are supported.
`str` formats integers (including minimum `i64`), floating-point values, booleans (`true`/`false`),
strings (unchanged), and `Optional[i64]` (`Some(value)`/`None`).
`eprint` writes integers, floating-point values, booleans and strings to stderr
with a newline, using the same ownership rules as `print`.
Both lower to `Output(input, type, stderr)`; the C emitter chooses the specialized
runtime function.
Single/double quotes and escapes `\n`, `\t`, `\r`, `\\`, `\"`, `\'`, `\0`
work; embedded NUL bytes retain their length. Native string slots own runtime
references, release overwritten values, and are cleaned up on every return.
IR verification rejects mixing string and scalar storage. String `.slice(start,
end)`, `.starts_with(prefix)` and `.ends_with(suffix)` support chaining on any
string expression. Slice offsets are bytes and must satisfy
`0 <= start <= end <= len(text)`. Both offsets must fall on UTF-8 code-point
boundaries, including for empty slices. Empty prefixes and suffixes work.
String construction and input validation remain partial (§9, D22).
`separator.join(Array[string])` assembles strings in one runtime operation,
preserving UTF-8 bytes and embedded NULs; an empty array produces an empty
string. The separator is inserted only between elements.
`python tests/test_rewrite_join.py` covers native execution, managed
argument ownership, CoW, malformed calls and byte behavior.
String `.byte_at(index)` and `.find(needle)` return `Optional[i64]`; inferred
or annotated optional bindings support copying and assignment. `optional or fallback`
evaluates its fallback only on absence, including when a present payload is zero
or false; fallback must have the optional payload's type.
Byte indices outside the string return absence. Search returns the byte offset
of the first match whose start and end are both UTF-8 code-point boundaries.
An empty needle returns zero. Postfix `optional!` unwraps or traps on absence.
`let value = optional else return expression` (also `var`) unwraps
on success and evaluates the return expression only on absence. The new binding
is visible after the statement; its annotation describes the unwrapped payload type.
`f"...${expression}..."` and `f'...${expression}...'` evaluate embedded
expressions once from left to right and insert their `str` representation.
Nested interpolation, quoted strings and ordinary expressions work inside `${}`;
`\${` escapes the marker in both ordinary and interpolated strings. Other
braces/dollars stay literal. Unescaped `${` in an ordinary string stays literal
but emits a compile-time warning with its source location, including inside an
interpolation expression. Pass `--warnings-as-errors` before other
compiler flags to reject such markers (also in module checking and dependencies).
Comments and raw native blocks are unaffected.
Expressions retain the surrounding scope and original source positions. Strings
remain single-line, without inline format specifiers. Interpolation lowers to
formatting and ordinary string concatenation, with the same ownership rules.
The typed lowering pass fuses nested string additions within a single expression
(including interpolation) into `StringConcatMany` with at least three operands.
Leaf expressions still run left to right, and optional defaults remain lazy.
The runtime borrows the evaluated strings and allocates one result byte buffer;
no managed operand array is allocated. Two-operand additions retain their
binary implementation, and separate statements are not fused.
Direct optional printing remains unsupported.
`str(Optional[T])` is currently available for `T = i64`, `bool`, and `f64`. The general
recursive formatting contract in §9 is a target, not implemented yet.
Scalar-only C
programs need no string slots.
Boolean literals, bindings, `not`, printing, and scalar comparisons can
supply conditions. Nested blocks have local scopes.
Integer addition, subtraction, multiplication and negation wrap modulo 2^64.
Division truncates toward zero; remainder has the numerator's sign. Both trap
on a zero divisor or minimum `i64` divided by `-1`, including remainder.
Shifts require counts from 0 through 63; left shifts wrap and right shifts
zero-fill, including for negative integers. Generated C uses unsigned shifts.
Compound assignments to local names reuse variable reads, arithmetic and
ordinary assignment; mutability checks and arithmetic traps apply unchanged.
`%=` and bitwise compound assignments remain unsupported.
Field/index paths through supported types accept `=`, `+=`,
`-=`, `*=`, and `/=`.
Integer literals must fit in the positive `i64` range; in particular, a literal spelling of the
minimum `i64` is not yet supported. The compiler checks names, duplicate
bindings and mutability.
