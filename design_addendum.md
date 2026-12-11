## `len(enum or union)`
This is cheap: it's a compile-time `i64` constant. I'd define it for any union, so `len(Result)` counts alternatives, and for subenums. Dense tags are what make it useful as an array size. A companion `Color.values()` returning a constant `Array[Color]` would let you write `for c in Color.values()`. `len` currently takes values, so this relies on the name resolution that D26 already proposes (type vs. value), which should be fine.

## Subenums
Your doc already has most of the machinery. `let Result = Success | Failure` is a union alias, so a subenum is mostly `let RoyalChildren = Royals.Prince | Royals.Princess`. I'd add no new declaration form (your indented `enum` body doesn't fit, since body lines declare new labels). The compiler would classify an alias made only of enum labels as an enum, so it gets `len`, `index`, `values` and `match` integration.

- **Tags.** §6.3 says a union's identity is its ordered (label, payload) sequence, so `RoyalChildren` gets its own dense tags (0, 1). I'd also fix the order as the parent's declaration order, not the order you write the alternatives. That makes parent↔child conversion a monotone tag remap, and keeps `len` and `index` meaningful for indexing arrays.
- **Widening** (child → parent) would be an implicit coercion, like the existing union injection. It costs a remap, which is O(n) for `Array[RoyalChildren]` or an SoA tag column. Per your "make costs visible" principle, it should show up in diagnostics.
- **Narrowing** (parent → child) is never implicit. I'd use `RoyalChildren.from(r) -> Optional[RoyalChildren]`, mirroring `string.from_utf8`.
- **Matching.** An arm naming a subenum expands to its labels, so your existing exhaustiveness and duplicate checks apply unchanged. `RoyalChildren(child)` would additionally bind `child` with the narrowed type. That's explicit, so you don't need flow-sensitive typing.
- **Generality.** The rule is really "union A coerces to union B when A's alternatives are a subset of B's." I'd define it at the union level, since enums are just the empty-payload case.

## Set operations
The doc already has `|` as type-level union, so `enum + enum` overlaps with it, which cuts against your "minimize overlapping constructs" principle. I'd add only `-`. Rules for overlaps and misses:

| Situation | Suggested result |
|---|---|
| `A \| B` where both include the same constructor | Allowed, deduplicated by origin |
| Two *different* constructors with the same label name | Error (labels must be unique) |
| `A - B` where B has labels not in A | Error, almost certainly a typo |
| `A - B` leaves nothing | Error (empty enum is uninhabited) |
| Two match arms overlap | Error (already your rule) |
| Missing alternative in `match` | Error (already your rule) |
| `else` arm when everything is already covered | Warning (unreachable) |

`-` pairs well with `else`: the remainder type is `Royals - RoyalChildren`, which is spelled out and checked.

## f-strings
Section 9 already specifies `f"...${expr}"`, `\${`, left-to-right evaluation, and desugaring to `str` calls, so what's new is the warning:

- **Warn on `${` in plain strings.** I'd do it as a lint, promotable to an error, in keeping with "lenient by default". To silence it, `\${` should also be valid in plain strings and yield a literal `${`. Today it's defined only for f-strings.
- **Desugaring.** It should be one n-ary concat over the parts, not chained `+`, to avoid quadratic intermediate allocations.
- **Non-formattable types.** §9 says `str()` is defined for every type, but functions have no equality or hashing, so decide what `${fn}` does. A compile error pointing at the `${}` is my suggestion.
- **Lexer.** The lexer rules are "settled", so nail down nested quotes (`f"${d["k"]}"`), `}` inside record literals in an interpolation, and newlines inside `${}`.
- **Format specs.** Users will ask for `${x:.2f}`. Your current answer is "use ordinary functions", which is consistent, but worth stating.

## `.=`
I read `p .= move(1.0, 2.0)` as `p = p.move(1.0, 2.0)`. That fits your state-in, state-out principle, since the reassignment stays visible on the line like `+=`. Rules I'd write down:

- The target is evaluated once, as in compound assignment, so `a[!i] .= f()` evaluates `i` once.
- The call resolves exactly like dot-call (first parameter named `this`).
- The result type must equal the target's type, which is your existing rule against type changes on `var`.
- `xs .= filter(f).sorted()` means `xs = xs.filter(f).sorted()`; the target is the receiver of the first call.
- Destructuring targets such as `{memo, let value} .= eval(42)` are ambiguous about which target is the receiver. I'd exclude them in v1.
- PHP and Perl use `.=` for string append, so some readers will misparse it at first.
- Lexing is safe: `0..n` and `.=` don't collide.