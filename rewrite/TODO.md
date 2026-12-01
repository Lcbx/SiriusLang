# Rewrite development plan

The goal is for the rewrite to compile its own Sirius sources to C11 and rebuild
itself reproducibly. A system C compiler and the rewrite-owned C runtime remain build
dependencies. Python handles test/build orchestration only.

[LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) defines the intended language. This
plan orders work for the active rewrite, not compatibility with the original
compiler. [README.md](README.md) records current behavior; completed checklist
items describe implemented subsets, not necessarily full design conformance.
The original compiler and its [roadmap](../ROADMAP.md) are historical references.
The design’s general M0–M6 milestones are not a requirement to build an
interpreter before the rewrite can self-compile.

## Baseline and completion criteria

Today the original compiler builds the rewrite. The executable subset accepts
typed functions with one `main() -> i64`, scalar/string expressions,
`Optional[T]` for executable payloads, interpolation and local control flow. Forward and mutually
recursive calls execute natively.
Per-function flat IR carries checked types and call targets; the verifier checks
all bodies, including unused functions. Records with scalar/string fields
now support constructors, field reads, direct updates on mutable bindings,
copies and calls in native C. `Array[i64]` and `Array[string]` now support literals, iteration,
checked reads and CoW updates, including arrays of records with managed
fields; recursive field/index updates now work for supported aggregate types,
including recursive `Array[T]` layouts for supported scalars and records.
Acyclic source-module linking is implemented for exported functions, records,
enums and tagged unions, including qualified constructors and match arms;
generic specialization supports explicit results and a bounded subset of inferred
results for linked modules; general result inference and re-exports remain unimplemented.
Previously declared record types are accepted as record fields. Array-valued
record fields (`Array[i64]`, `Array[string]`, `Array[Record]`) are supported,
including records stored in arrays.
See [README.md](README.md) for the subset;
[FEATURES.md](FEATURES.md) inventories the original compiler, not prerequisites
that must all be implemented before self-compilation.

Self-compilation is complete when:

- The rewrite compiles the complete source graph rooted at [main.sirius](src/main.sirius),
  without using the original compiler for any module.
- Successive rewrite-built compilers emit identical C for that graph under the
  same options. Generated C compiles with the project's strict C11 checks.
- Rewrite-built compilers pass the rewrite tests, including native execution, invalid programs, ARC auditing and CoW snapshots.
- A separate rewrite C seed can reproduce that fixed point without the original
  compiler or its MIR runner.

## Current priority order (2026-12-01 audit)

Independent self-compilation remains the immediate goal, but do not postpone
ownership architecture until after bootstrap. The numbered milestones below
retain their history; execute remaining work in this order:

1. **Done (Linux):** dense generated C slot layout (milestones 6A and 7).
   One cell per typed slot, no untyped arena holes, shared layout for references,
   initialization and cleanup. R2 reproduces its C at the default 8 MiB stack
   limit; verify on other platforms during independent bootstrap validation.
2. **Ownership elaboration in progress:** [accumulation benchmarks](benchmarks/ownership/README.md)
   and explicit buffer `Dup`/consuming append and insert operations are
   implemented. General typed `Dup`, `Move` and `Drop` cover all managed and
   inline aggregate types; copies elaborate to `Dup`. All 27 counters match
   the baseline in all 21 configurations. Return ownership and function-exit
   cleanup are explicit via `ReturnTake` and a verified conservative frame
   cleanup list. Next, elaborate initialization/overwrite cleanup and borrowed
   operands incrementally. Verify
   ownership across calls, branches, loops, overwrites, early exits and returns
   before optimizing transfers (milestone 6A).
3. Implement liveness/last-use transfers and deterministic scope drops;
   measure retain/release, clone and copied-element counts plus native time and
   memory. Preserve shared snapshots and runtime CoW fallback. Infer borrowed
   and consumed parameter conventions after ownership verification is stable.
4. Extend ARC auditing to compiler workloads and physical ownership roots,
   recursively including managed fields in inline aggregates. Simplify the
   rewrite runtime only after its ownership contracts and tests establish which
   helpers are needed. Keep non-atomic RC on shared buffers, inline aggregates
   and typed copy/drop helpers; do not restore refcounted record/union wrappers.
5. Complete any specialization/inference fixes needed by the graph (milestone
   5), and correct dictionary iteration order (milestone 6B) before the
   independent seed. Fix UTF-8 and equality discrepancies in focused changes;
   if deferred, retain explicit conformance failures rather than bless them.
6. Establish independent self-compilation, audited generations and a fixed
   point (milestone 7).
7. Generalize descriptors, method/operation resolution and array layout
   boundaries (milestone 8). Replace the transitional intrinsic dictionary
   with the Sirius library design over safe arrays/buffers when prerequisites
   exist; avoid optimizing its temporary representation without evidence.
8. Complete the remaining design workstreams below, including ranked arrays,
   SoA, pure callbacks, fusion and SIMD. Do not introduce atomic RC for ordinary
   buffers; `Shared[T]` is a distinct deferred workstream.

Audit evidence: the original compiler successfully emitted R1 C (7,430,412 bytes),
which built as native C11. R1 failed compiling the rewrite graph with
`ERROR main:5: expected union alternative` at `let EXIT_COMPILE_ERROR = 1`.
The parser then treated every module-level `let` as a union alias. R2 was not produced.
Separate probes rejected `arguments()`, floating literals, explicit rank-one
annotations, ordinary literal indexing and user-defined methods; these are not
all bootstrap blockers. Array snapshot preservation passed. See the focused
ownership and semantic findings in milestones 6A–6B. The audit was not a full
regression run or an end-to-end performance benchmark.

Follow-up: R1 now parses all eight rewrite modules and compiles the actual
lexer with a small native driver that avoids compiler I/O (strict C11 and ARC
checks). The original lexer test driver still fails at `arguments()`.
The enum-wrapper blocker (`TypeKind.I64(I64())`) is resolved by using direct
label constructors in `ir.sirius` and `parser.sirius`. The original bootstrap
compiler requires explicit typed bindings before reassigning enum locals;
those sites use a short-lived typed `let`. No new enum syntax or payload-bearing
union behavior was added. R1 builds successfully from the migrated sources.
Contextual empty array literals now use the expected `Array[T]` descriptor,
resolving the `src/ir.sirius:25` blocker. Full-graph compilation advances to
`src/parser.sirius:205`: `unknown or private constant: Lex.InvalidChar` in
`Lex.TokenKind.index(Lex.InvalidChar)`. Both that blocker and the subsequent
`Parser.Call()` constructor blocker are resolved. R1 rebuilds from the current
sources. Direct module-qualified match alternatives are now resolved as well;
R1 builds (8,768,091 bytes of C with the original compiler). The latest full-graph
attempt advanced past `match_coverage.insert(node.left, [])` after adding
receiver-derived collection argument contexts. R1 builds from the new sources
(8,907,720 bytes of C with the original compiler). The latest full-graph
attempt stops at `src/semantic.sirius:962`, `parameters = []`, with
`empty array literal requires an array context or Array[T]()`. Plain
reassignment now supplies the binding type before checking its literal; the
next full-graph attempt reaches `src/modules.sirius:95` (`read_text`) with
`unknown or ambiguous function/enum label: read_text`.

Follow-up: the runtime now has an independent fork under `rewrite/runtime/`.
Typed compiler I/O (`arguments`, `read_text`, `write_text`) resolves the last
observed source-graph blocker. R1 emits the full eight-module graph, and its
2,805,910-byte C output builds as R2 using strict C11 and the new runtime. R2
with `ulimit -s unlimited` produces byte-identical R3 C (SHA-256
`4c2f47bc61192549512fb35a61edc61a53aab00a529bfd933354b416ab486fce`).
The ordinary lexer driver now builds and runs via the rewrite. At the default
8 MiB Linux stack limit, R2 fails on linked compilation; raising the limit
allows the I/O and linked suites to pass. ASan locates the failing stack
write in a generated checker function with 6,484 slots replicated across
multiple type-specific arrays. This is a C frame-layout problem, not an I/O
error. A fixed point with a raised limit is not yet the independent seed exit
check: stack layout, full suite and compiler-process ARC validation remain.

Follow-up: dense C storage now assigns one cell per typed slot, omitting
untyped arena holes; it preserves IR IDs, control flow and conservative
ownership. Compared on the same updated compiler source graph using Clang
`-O0 -fstack-usage`, the largest generated function frame falls from 6,431,080
bytes to 218,168 bytes (96.6% reduction); the former largest function falls to
197,032 bytes. R1 builds the complete graph, Clang-built R2 emits identical
R3 C, and GCC-built R3 emits identical R4 C (2,730,044 bytes, SHA-256
`11fe8513d64b1605cc5e031335df88efc85a0812eaec4ca7c5efa8f540810402`)
at the default Linux 8 MiB stack limit. The stack-layout blocker is resolved
on Linux. An ARC-audited R2 passes a linked-module smoke test, but its full
self-compilation exceeds a 140-second timeout; that check is still open. The
independent seed still requires the remaining milestone 7 checks.

## Ordered milestones

### 1. Functions and a shared type model

- [x] Parse multiple declarations and function bodies; collect signatures before
  checking bodies so forward calls and mutual recursion type-check. Checked calls
  carry resolved function IDs, and signatures carry the existing scalar type IDs.
  Covered natively by `tests/test_rewrite_frontend.py`.
- [x] Introduce canonical type IDs for scalars and composed types. Carry checked
  types, resolved names and call targets into per-function IR; do not recover
  types from syntax during C emission. `IR.TypeTable` interns `Optional` descriptors
  by payload type ID, including nested types; three scalar IDs are reserved.
  The checker, verifier and native emitter share the table. Noncanonical caches,
  duplicate descriptors and invalid/cyclic payload links fail verification.
  `tests/test_rewrite_types.py` covers interning, table snapshots and different optional
  IDs across native execution and C emission, with ARC checks. Managed optional
  payloads were subsequently implemented in milestone 3.
- [x] Add typed parameters, results, direct calls and per-call local frames.
  Preserve source-order argument evaluation and verify each function's inputs,
  returns, control flow and slot types.
- [x] Define argument borrowing, owned results and cleanup on every return,
  initially for strings. Generate C declarations before function definitions.

`tests/test_rewrite_functions.py` covers recursive and mutually recursive scalar/string
calls, mixed argument types, source order, lazy defaults, early exits, string
snapshots, invalid calls, missing returns and callee traps. Generated programs
run with ARC auditing; direct IR tests verify function ownership contracts.
The pre-call compiler baseline already fails ARC credit checks when linked to an
audited runtime: C emission fails even for `return 0`. Full compiler-process auditing remains a blocker for the stage 7
audited bootstrap checks; these failures are separate from generated-program
ownership.

Exit check: recursive and mutually recursive scalar/string functions run natively
with audited generated C; wrong arity/types and missing returns fail.
Keep the existing flat control-flow representation until a concrete requirement
justifies replacing it.

### 2. Records, arrays and value-preserving updates

- [x] Add flat annotated records, positional constructors, field reads and
  structural identity, including managed string fields and record parameters/
  results. Canonical fields are sorted by name; constructor arguments retain
  declaration order. Concrete annotations require matching field names/types.
  Native C uses typed value structs and existing string ARC; typed value
  copies retain snapshots.
- [x] Support `Array[i64]` and `Array[string]` record fields in native C,
  with owned snapshots and recursive field-level array retain/release in native
  C, including arrays of records containing arrays. Covered by
  `tests/test_rewrite_composed_records.py` and direct record IR tests.
- [x] Allow fields containing previously declared record types, retaining/releasing
  their contents recursively. Tests cover multi-level reads, replacement,
  calls and snapshots in
  `tests/test_rewrite_nested_records.py`. Forward/cyclic record definitions remain unsupported.
- [x] Support record fields of type `Array[Array[i64]]`, including recursive
  updates, owned inner-element snapshots, and audited native C checks.
- [x] Support `Array[Array[string]]` record fields through managed element callbacks.
- [x] Extend record fields to nested arrays of records and deeper array layouts.
  Resolve `Array[T]` recursively from canonical type descriptors, including
  arrays of booleans. Optional payloads now support managed values in bindings,
  signatures and aggregate fields/elements, including nested optionals.
- [x] Add the `Array[i64]` subset: nonempty literals, `Array[i64]()`, `len`,
  `.append`, `for item in array`, checked `[!index]` reads (including Python-style
  negative indices), bounds traps and indexed mutable updates. Use the existing
  reference-counted `S_Array_i64` runtime with CoW; native results,
  the existing `tests/test_rewrite_arrays.py` covers integer-array regressions,
  and `tests/test_rewrite_managed_arrays.py` adds managed string-array ARC/parity checks.
  `tests/drivers/array_ir_test_driver.sirius` verifies both element types.
- [x] Extend arrays to `string` elements using generic `S_Array` storage and
  string copy/drop callbacks; test CoW overwrite, append, function calls,
  iteration, UTF-8, embedded NUL, invalid types and bounds in native C.
- [x] Extend array elements to flat records with `i64`, `bool` and `string`
  fields. Reuse generic `S_Array` with per-record retain/release callbacks;
  cover construction, calls, iteration, overwrite, self-assignment, snapshots,
  invalid programs and bounds traps in `tests/test_rewrite_record_arrays.py`.
- [x] Support `Array[Array[i64]]`: nested literals and empty construction,
  annotations, calls, iteration, append/set, negative checked indexing and
  recursive CoW updates. Generic `S_Array` owns `S_Array_i64 *` elements via
  retain/release callbacks; see `tests/test_rewrite_nested_arrays.py`.
- [x] Support `Array[Array[string]]` with generic outer `S_Array` storage and retain/release callbacks for inner managed arrays; `tests/test_rewrite_nested_text_arrays.py` covers native ARC, CoW, calls, record fields and errors.
- [x] Derive generic native array element copy/drop/get operations from type
  descriptors instead of separate nested-string, nested-integer and record
  array emitters. Keep `Array[i64]` specialized.
- [x] Extend array elements to nested record arrays and arbitrary acyclic
  array depth. Descriptor-driven element copy/drop callbacks recursively own
  managed record and array elements. Tests cover snapshots and update paths
  through multiple arrays, record fields and function boundaries;
  see `tests/test_rewrite_arbitrary_nesting.py`.
- [x] Support direct field updates on mutable record bindings (`p.index += 1`,
  `p.text = new_text`) for flat scalar/string fields. Typed `SetField` updates
  the owned slot, retaining new strings and releasing overwritten ones. Source
  `FieldTarget` references the actual binding, avoiding a redundant full-record
  copy. Tested with ARC-audited generated C.
- [x] Support one-level indexed record-field updates (`tokens[!i].text = value`,
  `tokens[!i].kind += 1`). Read the record into a value slot, update the field,
  then write the record back via `ArraySet`. Evaluate the index once, enforce
  mutable array bindings, and preserve snapshots in audited C.
- [x] Extend field/index updates to arbitrary paths through supported
  record and array types (`outer.inner.name`, `outer.inner.data[!i]`,
  `rows[!i].inner.name`). Intermediate reads own values and are written back in
  reverse order through `SetField`/`ArraySet`; CoW preserves snapshots and
  indices are evaluated once. Covered by `tests/test_rewrite_recursive_updates.py`.
  `p.nodes[!id].right` is now covered with record-array-valued fields.
  See `tests/test_rewrite_record_array_fields.py` for owned record elements,
  function boundaries and audited CoW updates.
- [x] Extend native IR verification and C ownership through supported nested
  array/record layouts, reusing `S_Array`, typed callbacks and the specialized
  `S_Array_i64` storage. This implementation was subsequently forked into the rewrite runtime.

Exit check: arrays of token-like records, nested arrays of initialization facts,
and parser-state-style updates preserve aliases and pass ARC auditing, including
overwrites, loop exits and early returns.

### 3. Optionals, dictionaries and string assembly

- [x] Generalize `Optional[T]`, unwrapping, lazy defaults and `else return` to
  records, strings, arrays, dictionaries and other executable payloads, with
  type-specific ARC ownership (`tests/test_rewrite_optionals.py`).
- [x] Support `Optional[T]` in record fields, array elements and dictionary
  values, including nested optionals and CoW/ARC snapshots.
- [x] Add optional `[?index]` reads for arrays and dictionaries, including
  negative array indices and ARC-owned aggregate payloads.
- [x] Add explicit `T?(value)` and `T?()` optional construction, including nested
  optionals, managed payload ownership, type verification and native ARC tests.
  Retain `Optional[T]` for annotations; `T?` annotation sugar is not in scope.
- [x] Add canonical `Dict[K,V]` descriptors, `Dict[K,V]()`, `.insert`, `len`,
  and checked `[!key]` reads for `i64` and `string` keys with supported
  acyclic values. Native C uses generic dictionary copy/drop callbacks; CoW
  and ARC snapshots are covered by `tests/test_rewrite_dictionaries.py`.
- [x] Add `.get(key) -> Optional[V]` to dictionaries, including managed record,
  array and dictionary payloads; checked reads continue to trap on absence.
- [x] Support `for key in dict` with a read-only snapshot and no mandated
  key order; native lowering uses the existing dictionary cursor runtime.
  Cover `i64` and `string` keys, nested loops, CoW and managed symbol-table
  values with ARC-audited native tests.
  Current hash-slot iteration is transitional; deterministic insertion order
  is a pre-bootstrap conformance task (milestone 6B; §7.6, §10).
- [ ] Migrate the rewrite's symbol-table operations to rewrite-built native
  code as later source features become available.
- [x] Add separator `.join(Array[string])`, reusing the existing runtime
  implementation with UTF-8 byte and embedded-NUL behavior. Cover empty and
  singleton arrays, nested calls, ARC and invalid operand types.

Exit check: the scoped binding dictionary patterns in [semantic.sirius](src/semantic.sirius)
and chunk assembly in [lower.sirius](src/lower.sirius) run in small standalone programs;
missing lookups, managed defaults and shared updates are covered.

### 4. Enums, labeled unions and matching

- [x] Introduce payload-free `enum` declarations and ordered labels. Native enum
  values have an unowned scalar tag; `Label()` and `Enum.Label()` construct
  values, `Enum.index(value_or_label)` returns a stable declaration-order index,
  and equality and aggregate storage use canonical enum descriptors. Covered by
  `tests/test_rewrite_enums.py` and `tests/drivers/enum_ir_test_driver.sirius`.
- [x] Add record-based labeled union aliases (`let U = A | B`) and explicit
  `U.A(record)` construction. Canonical descriptors retain ordered labels and
  structural record payloads; native values store an inline tagged payload with
  type-specific ARC. Arrays, dictionaries, optionals and functions carry union
  values with owned copies. `tests/test_rewrite_unions.py` covers the subset.
- [x] Extend declaration-order `.index(label_or_value)` to labeled unions.
- [x] Add contextual union injection for direct record constructors and
  structurally unique stored records in typed bindings, calls, returns,
  `Array[Union]` literals/append/indexed updates, `Dict[K,Union]` inserts,
  optional payloads, record fields and explicit union `.index` calls. Direct
  constructors select their label even if payloads have the same shape;
  ambiguous stored records are rejected. Lowering emits verified `MakeUnion`
  instructions with owned temporary slots, preserving CoW and branch targets.
  Resolve record/union declarations in source order so later records can hold
  earlier union types. Tests: `tests/test_rewrite_contextual_unions.py`.
  Tagged unions are never implicitly relabeled.
- [x] Extend contextual coercion to **already constructed** arrays,
  optionals and dictionaries, recursively rewrapping stored payload values
  when their record type maps to one unique union alternative. Typed
  `RewrapValue` checks both source and destination, and C helpers allocate
  separate array/dictionary storage (rather than aliasing incompatible
  element layouts) with ARC-safe copies. CoW snapshots and malformed IR are
  covered in `tests/test_rewrite_aggregate_rewrap.py` and its IR driver.
- [x] Support qualified imported record constructors (`Alias.Record(...)`)
  through a module-specific public interface and shared canonical descriptors.
  Imported enum/union label constructors are covered separately below.
- [x] Add exhaustive `match` over enums and labeled unions with bare tags,
  positional record-field bindings, duplicate/missing-label checks and native
  tag tests/field extraction. Matched fields are owned copies with ARC/CoW;
  unreachable unmatched-tag paths trap. Covered by `tests/test_rewrite_match.py` and
  `tests/drivers/union_ir_test_driver.sirius`.
- [x] Add tag-only groups (`A | B`) and shared positional payload binders
  (`(A | B)(x)`). The checker resolves each alternative's canonical field
  indices and verifies identical binder types before lowering; native tagged
  dispatch preserves managed ARC/CoW snapshots. Covered by
  [test_rewrite_match.py](tests/test_rewrite_match.py) and IR verifier tests.
- [x] Add local `Type.Label` match patterns for enums and unions, including
  mixed qualified/bare groups and shared payload binders. Check qualifier
  compatibility against the scrutinee's canonical type, and reject duplicate
  alternatives regardless of spelling. The same native + ARC fixture suite
  checks valid patterns and invalid qualifiers.
- [x] Extend enum/union label constructors, `.index` and qualified matches to
  imported modules (`Alias.Type.Label`). Shared positional binders use the
  defining module's constructor field order, even for private record variants
  of public unions. Public type access is enforced without exporting private
  constructors. Native ARC and invalid-source cases are covered by
  `tests/test_rewrite_imported_unions.py`. Nested field patterns and
  wildcard/default arms are deferred.
- [x] Implement `==` and `!=` for enums, records, tagged unions and optionals
  using typed descriptors, without nominalizing records. Recursive record
  fields compare arrays and dictionaries by value; direct collection comparison
  remains reserved. Nested dictionary equality is existing behavior beyond
  the design’s stated dictionary equality policy (§6.5); clarify it before
  extending it. Cover malformed typed IR, ARC and CoW snapshots in
  `tests/test_rewrite_equality.py` and its IR driver.

Exit check: the token/node enums and instruction union shapes can be declared,
constructed and matched. Same-shaped labels stay distinct; nonexhaustive matches,
invalid payloads and incompatible grouped binders fail.

### 5. Specialization required by the compiler

- [x] Specialize omitted parameter types at concrete call sites of linked
  modules and cache by defining function ID and concrete argument types.
  Support imported and transitive calls, recursive reuse, deterministic output,
  ARC and CoW, with a bounded expansion for polymorphic recursion.
  `tests/test_rewrite_generics.py` covers native execution and invalid cases.
- [x] Infer returned-parameter and fixed-result rules for linked generic
  functions, including transitive imported forwarding, forward local calls,
  arithmetic, and multiple-return validation at instantiation. Checked
  index/field projection paths and compositions through imported calls are also
  supported. Inference also follows unannotated immutable local bindings,
  respecting shadowing and lexical scopes. Cyclic dependencies, mutable aliases,
  and annotated locals still require explicit results.
  Covered by `tests/test_rewrite_inferred_generics.py`
  with native ARC/CoW checks.
- [ ] Compile actual generic usages in the rewrite source graph, extending
  result inference only where needed for that graph. Templates currently
  instantiate only through the source-module linker. The current `ResultRule`
  mechanism approximates result types (including fixed `i64` arithmetic and
  projection paths). Do not grow it into a second type checker. Infer results
  by checking the specialized body with concrete argument types and the normal
  expression checker; require annotations for unresolved recursive results
  initially. Preserve specialization caching, deterministic output and checks
  for inconsistent return types. Standalone single-file specialization can
  follow independently.
- [ ] Implement the generic comparison and output operations required by
  compiler sources, specializing native C operations by checked type.
  Reject unsupported operations during checking.

Exit check: repeated calls reuse one specialization; integer, Boolean and string
specializations execute correctly in audited native C. First-class
functions, lambdas and general callback inference are not needed by today's graph.

### 6. Source modules and compiler I/O

- [x] Parse source `import Path.Module alias Local` and `export` declarations;
  build a deterministic, cycle-checked graph with source-local aliases and
  public/private member visibility queries. Expose a parse-only CLI
  `--check-modules root Entry`; `tests/test_rewrite_modules.py` covers missing
  imports, alias conflicts, cycles and repeatable dependency order.
- [x] Link acyclic source imports with explicit aliases, private/public
  boundaries, exported typed function calls, record types and constructors;
  share canonical descriptors, and assign stable function IDs in source order.
  Cover transitive calls, managed record payloads, invalid imports and ARC
  with `tests/test_rewrite_linked_modules.py`.
- [x] Resolve imported enum/union constructors, index operations, and match
  qualifiers through the importing module's own aliases, without importing
  private declarations as unqualified names.
- [x] Implement cross-module specialization of explicitly result-typed
  generic functions with omitted parameter annotations and source-local
  visibility. Intern concrete type descriptors and eliminate unused templates.
- [x] Build R1 and attempt to compile the full rewrite source graph with it.
  The initial audit stops at `src/main.sirius:5` (module-level integer constant).
- [x] Distinguish constant declarations from union aliases and evaluate the
  bootstrap `i64` subset in the defining module: signed decimal literals,
  references to earlier local constants, and qualified exported constants.
  Resolve lexical shadowing and specialization in the defining module; lower
  uses to typed IR constants without runtime initialization. Native and invalid
  cases in `tests/test_rewrite_linked_modules.py` exercise visibility, overflow,
  shadowing, generic calls and single-file compilation. Union regressions pass.
  General compile-time expressions, annotations, forward constant references
  and other payload types remain deferred (§11).
- [x] Compile and run the actual lexer via R1 with a minimal no-I/O driver,
  including strict C11 and ARC auditing.
- [x] Reconcile the compiler's explicit enum wrappers with the target semantics.
  Replace 44 wrappers with direct label calls and explicitly typed locals for
  reassignment, preserving payload-bearing union wrappers. R1 rebuilds and
  native enum, union, match and linked-module regression cases pass.
- [x] Resolve contextual empty array literals (`ir.sirius:25`,
  `TypeDescriptor(..., [], ...)`) using the existing expected-type propagation
  for annotated bindings, typed returns/calls, record constructors, nested
  literals and explicit optional payloads. Keep unconstrained `[]` invalid;
  no default element type or new inference pass. Reuse typed `MakeArray` IR.
  Reassignment remains deferred; receiver-derived contexts are implemented
  below.
- [x] Resolve same-module qualified enum/union labels in `.index(...)`:
  `Lex.TokenKind.index(Lex.InvalidChar)` and
  `IR.Instruction.index(IR.StringEnds)` use the receiver descriptor's label
  order. The checker preserves local binding shadowing, accepts distinct aliases
  of the same defining module, and checks exported type/constructor visibility.
  Lower to the existing integer constant IR; no runtime construction. The
  imported-union suite covers native ARC, invalid names/visibility, and
  deterministic C. General cross-module label resolution and three-part bare
  labels remain outside this subset.
- [x] Resolve direct module-qualified enum constructors (`Parser.Call()`):
  derive alias-scoped label maps from exported enum declarations, preserve
  ambiguity for duplicate labels (even identical descriptors), and pass the
  maps into generic specialization. Reuse existing scalar enum-tag lowering.
  The imported-union suite passes 8 native ARC-audited and 27 invalid cases;
  R1 builds and advances to the next blocker.
- [x] Resolve direct module-qualified match alternatives (`Parser.MatchCase`,
  `IR.Call(dst, target, arguments)`). Distinguish import aliases from local
  sum-type qualifiers; reuse the exported label and constructor maps. Check
  enum ambiguity and scrutinee compatibility, record payload compatibility,
  visibility, declaration-order bindings, grouped alternatives and exhaustiveness.
  The imported-union suite passes 10 native ARC-audited and 37 invalid cases;
  R1 builds and reaches the next blocker.
- [x] Propagate receiver-derived expected types in `.append()` and `.insert()`,
  including nested literals, contextual union labels and specialized generic
  bodies. Index the collection method by receiver node, then seed contexts
  when the receiver type is known in the existing evaluation-order pass.
  Retain ordinary type checks, explicit constructor types and rejection of
  unconstrained `[]`. R1 advances beyond the `match_coverage.insert` blocker.
- [x] Propagate the known mutable binding type to array literals on the
  right-hand side of plain reassignment, including `parameters = []`. Record
  the first RHS node in the assignment AST and seed context from the live
  lexical binding before checking the literal. Respect mutability, shadowing
  and incompatible assignments. R1 advances to compiler I/O.
- [x] Compile the lexer and then the full graph with the rewrite itself;
  rerun after each fix, inventory remaining unsupported constructs and address
  actual source requirements rather than guessing at the complete blocker list.
- [x] Fork the C runtime into `rewrite/runtime/` and separate native linking
  from legacy seed-built drivers. Use a distinct header and startup symbol;
  changes to the rewrite ABI need not preserve legacy compatibility.
- [x] Support `arguments()`, `read_text` and `write_text`, including failure
  results, argument arrays, and `Optional[string]` early exits used by the CLI.
- [x] Add `--compile-modules root Entry output.c`, rooted at the entry
  module's `main` and keeping the original single-file CLI unchanged. The
  compile path verifies one linked IR module before C emission.

Exit checks: compile [lexer.sirius](src/lexer.sirius) with its test driver first, then
the parser, checker, IR verifier and full compiler graph. Test missing/private
imports, cycles, colliding names and I/O errors. Track each remaining source
construct as a concrete blocker rather than flattening modules or stripping types
to get a one-off build.

### 6A. Explicit MIR ownership and last-use transfers (pre-bootstrap)

The emitter still inserts retains/releases around managed calls, returns,
constructors and other container operations. Borrowed append/insert receivers
and typed copies are explicit in MIR, and strict `Move` and `Drop` operations
are available. Return ownership and exit cleanup are explicit; overwrite
cleanup remains implicit. Typed IR verification checks definite availability,
including consumed slots, and complete conservative exit cleanup coverage,
but does not yet establish complete ownership balance for general lifetimes. Retaining a
container just before a consuming runtime operation defeats uniqueness even
when its old value is dead. A focused runtime probe with ten dictionary inserts
measured ten clones and 45 existing entries copied with retain-before-insert,
versus zero clones with direct ownership transfer. This is a runtime call-pattern
measurement, not an end-to-end compiler speedup. Repeated array accumulation
has the same structural risk; measure it independently.

- [x] Compact C slot storage by physical storage class, keeping one cell per
  typed logical slot and no cell for untyped holes. Measure compiler stack
  frames and verify native and ARC-audited generated programs and fixed points
  at the default Linux stack limit. `tests/test_rewrite_slots.py` checks exact
  storage counts on sparse typed IR. This is not lifetime-based slot reuse.
- [x] Establish baseline native accumulation fixtures for arrays, dictionaries
  and managed aggregate updates. [Seven native workloads](benchmarks/ownership/README.md)
  cover both array layouts, scalar/managed dictionary values, inline aggregate
  updates and shared snapshots. At 2,048 updates, all cases clone 2,048 times
  and copy 2,096,128 elements/entries. Preserve the recorded pre-MIR profile
  when evaluating ownership elaboration and subsequent transfers.
- [x] Elaborate borrowed `ArrayAppend`/`DictInsert` into `Dup` plus
  `ArrayAppendTake`/`DictInsertTake` with a fresh typed temporary; remap all
  branch targets, verify the result and clear consumed slots before storing
  the result in C. The definite-initialization worklist kills consumed slots
  on outgoing edges, then marks the result available. Direct malformed IR
  covers use after transfer, repeated consumption, branch joins, loop backedges
  and packed state bit 63. Native ARC and exact baseline counter tests preserve
  conservative behavior; direct Take on unique buffers produces zero clones.
  The pass runs after raw IR verification at the emitter entry; both raw and
  elaborated IR are currently verified. General scope/overwrite cleanup is
  still implicit. R1 and R2 emitted byte-identical full-graph C (2,839,053
  bytes) at the default Linux 8 MiB stack limit. See
  `rewrite/tests/test_rewrite_ownership_ir.py`.
- [x] Generalize `Dup`, add strict `Move` and `Drop` for managed strings, both
  array layouts, dictionaries, records, unions and optionals. All six typed
  copy instructions elaborate to descriptor-driven `Dup`; explicit moves and
  drops invalidate source slots (self-move preserves the slot), and cleared
  storage is safe to clean up. Direct IR tests exercise consumption, invalid
  uses, destination overwrites, nonzero union tags, present/absent optionals
  and exact ARC counts. No last-use moves or early drops are synthesized yet.
- [x] Elaborate explicit return ownership and function-exit cleanup. Managed
  results conservatively `Dup` into a shared result slot; `ReturnTake` moves
  the result out and conditionally drops a canonical list of all ownership
  slots (including the now-empty result slot). Verify full coverage, slot
  types and definite availability of the result. The zero representation
  of uninitialized/consumed cells makes the conservative cleanup valid on
  all paths, without runtime ownership flags or a separate may-live matrix.
  Emit grouped C cleanup loops from the MIR list; no runtime record RC.
  Preserve exact baseline counters in all 21 accumulation configurations.
- [ ] Distinguish initialization, overwrite, borrowed reads and owned results
  for other instructions. Move remaining cleanup policy out of C emission
  incrementally (§8, §13.1). Generalize verification to track may-owned slots
  for selective drops and earlier cleanup rather than requiring full-frame
  exit lists. Then optimize return `Dup` into a transfer where justified.
- [ ] Add control-flow ownership verification: valid use of live slots, balanced
  ownership across joins and loops, correct overwrites, early exits and returns,
  no double drops or use after transfer. Add malformed-IR tests. Account for
  borrowed values and their owners, including nested aggregate operations.
- [ ] Compute liveness/last use and replace unnecessary duplicates with
  transfers to consuming runtime operations. Handle `a = a.append(x)`,
  dictionary insertion, string construction and nested updates; preserve old
  values whenever aliases or later uses require them. Keep runtime CoW fallback
  when uniqueness is unproven. Elaborate deterministic scope drops and add
  earlier drops where justified by the analysis. Keep cleanup valid across
  all exits.
- [ ] Infer borrowed/consumed parameter conventions incrementally (§8.3), with
  owned results and consistent recursive-call contracts. Do not conflate source
  binding immutability with a calling convention. Record conventions for
  eventual module interfaces, without introducing a portable ABI yet.
- [ ] Extend ARC auditing to actual physical ownership roots, recursively
  traversing managed fields of inline aggregates; resolve existing compiler-
  process audit failures and run audited compiler workloads in addition to
  generated-program tests. Measure before/after accumulation counts and actual
  self-compilation time/memory where feasible;
  revert optimizations that do not improve their intended workload.

Exit check: emitter ownership policy is represented and checked in MIR for the
supported subset; unshared accumulation no longer clones on every update;
shared snapshots, nested updates, branches, loops, recursion and early returns
remain correct under ARC auditing. No SSA conversion is required. Consult the
original compiler's ownership and verifier passes for reusable algorithms, not
as authoritative semantics. Copy diagnostics and more advanced uniqueness
optimization remain follow-up work. Simplify unused inherited runtime helpers
only after their replacement contracts and ownership tests are in place.

### 6B. Observable semantic corrections

- [ ] Implement insertion-order dictionary iteration (§7.6, §10). A native
  probe inserting keys 1–10 yielded `3,4,1,7,9,8,10,2,5,6` instead of insertion
  order. Keep the native runtime during bootstrap. Prefer dense key/value
  columns with a hash index into them if a focused runtime change suffices;
  a smaller order-tracking change is acceptable. Test growth/rehashing,
  replacement without reordering, CoW and iteration snapshots, managed keys and
  values. Migration to the Sirius library can wait for generic infrastructure.
- [ ] Enforce valid UTF-8 strings (§9). A native probe accepted `"é".slice(0, 1)`
  and returned byte 195 as an invalid string. Check literal/input boundaries
  and slice/find boundaries; distinguish raw bytes from strings and retain
  byte-oriented lexing and `byte_at`. Test multibyte text, NUL, malformed input
  and I/O failure behavior. Keep unresolved raw-byte/API details (D22) open.
- [ ] Centralize recursive equality eligibility (§6.5). Direct dictionary and
  function equality are prohibited; reject composite equality requiring such
  comparisons (interpretation of the recursive rules; clarify if needed).
  Keep nested array equality distinct from prohibited direct array equality.
  Audit existing pointer-identity shortcuts before enabling floating-point
  elements: shared storage must not make NaN compare equal to itself.
  Test checked IR as well as native behavior; preserve separate key equivalence.

### 7. Self-compilation and a separate seed

- [ ] Add a rewrite-specific build/fixed-point test under `rewrite/`. Pin the
  source graph, entry module, runtime, compiler options and deterministic output;
  bypass stale caches when checking generations.
- [x] Build native rewrite compiler R1 using the original compiler (audit).
- [x] Rebuild R1 after source changes. R1 compiles the same rewrite sources
  to R2 C; build R2. R2 emits R3 C; build R3. R3 emits R4 C. R2, R3 and R4
  C match byte-for-byte at the default Linux stack limit (Clang-built R2,
  GCC-built R3). Repeat after subsequent source changes; investigate rather
  than hide differences.
- [ ] Extend the existing `SIRIUS_REWRITE_COMPILER` override (currently present
  in only some suites) to the remaining applicable suites. Build compiler and
  IR drivers with the new generations where feasible; avoid silently falling
  back to the original compiler. Run rewrite tests with R2/R3 as the compilers
  under test. Add a standalone
  path that needs only the rewrite seed, runtime and system C compiler; include
  ARC-audited compiler executions as well as generated programs.
- [ ] After those checks pass, commit a separate rewrite C seed and document its
  regeneration/check procedure. Leave the original `bootstrap/compiler.c` and
  its tooling unchanged until a separately reviewed compiler cutover.

### 8. Architectural preparation for the full design

Keep these changes incremental; no new IR framework or storage rewrite solely
for future flexibility. The existing typed flat IR and canonical IDs are useful.

- [ ] Generalize `TypeDescriptor` and its interning/verification in
  [ir.sirius](src/ir.sirius) to carry kind-specific information: scalar category,
  width/signedness; array element and rank; record fields; ordered union labels
  and payloads; optional payload; function signature and relevant guarantees;
  dictionary key/value types while intrinsic. Distinguish `Array[T, 2]` from
  `Array[Array[T]]`; `Array[T]` and `Array[T, 1]` must intern identically.
  Rank-one execution can remain the initial subset. Keep physical layout and
  inferred borrow/consume conventions separate from logical type identity;
  portable interfaces must not depend on process-local IDs.
- [ ] Parse member calls generally in [parser.sirius](src/parser.sirius) and
  resolve them in [semantic.sirius](src/semantic.sirius), rather than reserving
  built-in method names in syntax. Resolve ordinary methods with a `this`
  parameter (§5.3), intrinsic operations and eventually callable fields where
  supported by the design. Keep existing typed IR operations as lowering
  targets; check unknown, ambiguous and inaccessible methods semantically.
  Extend the same approach to operators and generic type applications as needed.
- [ ] Separate logical array operations from C runtime layout selection in
  [emit_c.sirius](src/emit_c.sirius). Add layout-independent indexing, updates,
  construction and projection operations before changing storage. Preserve AoS
  fallback and managed-element copy/drop behavior while introducing SoA.
- [ ] Parse ordinary indexing; require a static bounds proof for `[i]` while
  retaining `[!i]` and `[?i]`. Start with literals and simple loop bounds (§7.1).
- [ ] Review enum identity against empty-record unions (§6.3). Preserve compact
  integer layout while investigating a unified logical sum-type representation;
  do not change constructor visibility or label identity by accident.

Exit check: canonical descriptor tests distinguish nested and ranked arrays,
rank-one aliases share an ID, general member-call tests cover valid and invalid
resolution, and existing generated-program ARC/CoW and fixed-point checks pass.
Do not require all future scalar, callable or array kinds to execute at once.

## Working rules and deferred work

For each milestone, keep focused valid/invalid fixtures and native C
checks. Shared features can use the original compiler as a reference; interpolation
and other rewrite-only behavior need independent expectations from the design.
Add ARC/CoW tests with each managed type, rather than deferring ownership until
the end. Keep the rewrite buildable by the original compiler during the transition.

Use the current arena IDs, dictionary lookup and bitset facts where suitable.
Separate semantic checking, lowering and ownership elaboration as types grow,
but avoid speculative frameworks or storage rewrites. Broad profiling can wait
until independent self-compilation; targeted measurement of ownership changes
is required now because the audit identified a concrete accumulation problem.
Use comparable workloads, record regressions and revert unsuccessful experiments.

Compatibility with the original compiler is **not** a separate language goal.
Restore only features that serve the authoritative design. Floating-point
computing, broader collections, first-class functions, portable packages,
optimization passes, MIR interpretation and parallel execution do not block
self-compilation unless the active source graph needs them.

## After independent self-compilation

The following are design-conformance workstreams, not an exhaustive backlog or
fixed order. Validate behavior first, then improve representation and costs.
Preserve the self-compilation fixed point throughout.

- **Core semantics (§4–6, §9, §11):** audit tab indentation and continuation,
  record literals/spread/delete, computed constructor fields, named destructuring,
  methods, guaranteed self-tail recursion, numeric conversions, full union
  coercion (including record fields), pattern binder ordering, and source
  re-exports and compile-time module constants. Extend `str` to all types and
  implement the UTF-8 invariants. Multiple assignment, recursive types and
  generic syntax retain their open-decision status (D8, D9, D14, D26).
- **Deterministic collections and numerics (§6.1, §6.5, §7.6, §10):** implement
  the additional integer widths and floating types, exact decimal parsing and
  strict explicit conversions; preserve wrapping and traps. Implement structural
  hashing/key equivalence, including NaNs and signed zeros; use fixed-seed,
  insertion-ordered dictionaries. Revisit nested dictionary equality against
  the design rather than extending it by precedent. Grow library collections
  over safe buffer primitives. Implement integer widths and `f32`/`f64` after
  scalar descriptors support them; no implicit promotions or `-ffast-math`.
  Disable implicit floating-point contraction (`-ffp-contract=off` or equivalent)
  when floating-point execution is introduced; only explicit FMA may fuse.
- **IR and execution (§13, D29):** build on the explicit ownership MIR from
  milestone 6A; separate checked HIR and lowering further where justified.
  The reference interpreter executes unoptimized MIR and serves as a semantic
  oracle; compile-time effects are permitted, and staging remains open (D28).
  Portable MIR and mixed execution are later requirements, not a commitment
  to preserve old opcodes or ABI. The interpreter is not in the current rewrite
  self-compilation scope.
- **Array model and functional operations (§5.5, §7):** add static rank and
  dynamic shape, array projections and default SoA for records. Build on
  milestone 8: start with flat primitive record columns, then column projection
  and CoW, then nested columns and gathering escaped elements. Keep AoS fallback;
  defer segment flattening, complex union layouts and general strided views until
  justified. Implement first-class noncapturing functions and transitive callback
  purity together with functional array operations; add broadcasting and library
  numerics. Establish correct unfused behavior before fusion, SIMD or parallel
  lowering. Fixed-shape reduction trees and explicit FMA preserve deterministic
  results; virtual lane width and `@fast` scope remain open (D16, D17).
- **Memory and diagnostics (§8):** extend the ownership groundwork in 6A with
  more precise uniqueness analysis, buffer reuse and copy tracing. Keep CoW
  fallback correct without analysis; copy warnings and opt-in strictness are
  the target. Handles, arenas, frozen `Shared[T]`, auto-boxing and layout
  annotations require their own design/validation where unresolved.
- **Tooling and interfaces (§11–13):** carry layout and ownership conventions
  across module interfaces, establish portable artifact formats and FFI rules
  after D29–D33 are resolved, and add benchmarks/dogfooding. Use source-level
  conformance tests instead of requiring binary compatibility with the original
  compiler.

Do not add dynamic `Any`, user-facing reflection, a tracing GC, general pointer
semantics, GPU support or v1 escaping closures. Keep D1–D33 in the design as
open decisions; do not silently settle them in an implementation checklist.

Current regression command: `python tools/test_all.py --group rewrite`.
