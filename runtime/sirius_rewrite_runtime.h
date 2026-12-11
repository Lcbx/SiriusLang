#ifndef SIRIUS_REWRITE_RUNTIME_H
#define SIRIUS_REWRITE_RUNTIME_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef int64_t S_i64;
typedef double S_f64;
typedef bool S_bool;

typedef struct { bool has_value; int64_t value; } S_Optional_i64;

typedef struct S_Array_i64 {
    size_t refcount;
    size_t length;
    size_t capacity;
    int64_t data[];
} S_Array_i64;

typedef struct S_String {
    size_t refcount;
    size_t length;
#ifdef SIRIUS_STATIC_STRINGS
    /* Experimental ABI: static and heap strings share a real C descriptor.
       Heap payloads still occupy the same allocation as the header. */
    const char *data;
#else
    char data[];
#endif
} S_String;

#ifdef SIRIUS_STATIC_STRINGS
#define S_STRING_STATIC_RC SIZE_MAX
/* Also serves as a link-time guard against the ordinary runtime ABI. */
void s_string_register_literals(const S_String *pool, size_t count);
#endif

S_Array_i64 *s_array_i64_make(size_t n, const int64_t *values);
S_Array_i64 *s_array_i64_with_capacity(int64_t capacity);
/* Shared rank-one shape rule (a scalar has length one). */
size_t s_array_i64_broadcast_length(size_t a, size_t b);
/* Borrow both inputs; NULL denotes a scalar operand. Return one owned array.
   At least one operand is an array; rank-one lengths must match or be one. */
S_Array_i64 *s_array_i64_add(const S_Array_i64 *left, int64_t lhs, const S_Array_i64 *right, int64_t rhs);
S_Array_i64 *s_array_i64_sub(const S_Array_i64 *left, int64_t lhs, const S_Array_i64 *right, int64_t rhs);
S_Array_i64 *s_array_i64_mul(const S_Array_i64 *left, int64_t lhs, const S_Array_i64 *right, int64_t rhs);
S_Array_i64 *s_array_i64_div(const S_Array_i64 *left, int64_t lhs, const S_Array_i64 *right, int64_t rhs);
S_Array_i64 *s_array_i64_rem(const S_Array_i64 *left, int64_t lhs, const S_Array_i64 *right, int64_t rhs);
S_Array_i64 *s_array_i64_retain(S_Array_i64 *arr);
void s_array_i64_release(S_Array_i64 *arr);
S_Optional_i64 s_array_i64_get(const S_Array_i64 *arr, int64_t index);
int64_t s_array_i64_get_checked(const S_Array_i64 *arr, int64_t index);
void s_array_i64_set(S_Array_i64 **arr, int64_t index, int64_t value);
S_Array_i64 *s_array_i64_append_take(S_Array_i64 *owned, int64_t item);
int64_t s_array_i64_length_take(S_Array_i64 *owned);
int64_t s_array_i64_get_checked_take(S_Array_i64 *owned, int64_t index);

typedef struct { bool has_value; S_String *value; } S_Optional_string;

typedef struct S_Dict_i64_i64 S_Dict_i64_i64;
S_Dict_i64_i64 *s_dict_i64_i64_new(void);
S_Dict_i64_i64 *s_dict_i64_i64_retain(S_Dict_i64_i64 *dict);
void s_dict_i64_i64_release(S_Dict_i64_i64 *dict);
S_Dict_i64_i64 *s_dict_i64_i64_insert(S_Dict_i64_i64 *dict, int64_t key, int64_t value);
S_Optional_i64 s_dict_i64_i64_get(const S_Dict_i64_i64 *dict, int64_t key);

/* list_dir returns NULL when the directory cannot be enumerated.
   Entries are immediate, sorted UTF-8 names, excluding . and ... */
typedef struct S_Array S_Array;
S_Array *s_list_dir(const S_String *path);
bool s_is_dir(const S_String *path);
/* lstat-like, does not follow symlinks / reparse points: 0=error,
   1=regular file, 2=directory, 3=other entry. Failure updates the
   per-thread filesystem error snapshot, success clears it. */
int64_t s_path_kind(const S_String *path);
S_Optional_string s_read_text(const S_String *path);
bool s_write_text(const S_String *path, const S_String *text);
/* Last filesystem I/O outcome in this thread: 0 on success, otherwise a
   portable category and the native errno/Win32 code. Read immediately after
   a filesystem operation; any subsequent filesystem call overwrites it. */
int64_t s_filesystem_error_kind(void);
int64_t s_filesystem_error_code(void);


S_String *s_string_from_utf8(const char *str);
S_String *s_string_from_bytes(const char *bytes, size_t n);
S_String *s_string_retain(S_String *str);
void s_string_release(S_String *str);
S_String *s_string_concat(const S_String *a, const S_String *b);
/* Borrow all parts, including repeated pointers; return one owned buffer. */
S_String *s_string_concat_many(size_t count, const S_String *const *parts);
void s_print_string(const S_String *str);
S_String *s_string_concat_take(S_String *a, S_String *b);
int s_string_compare_take(S_String *a, S_String *b);
int64_t s_string_length_take(S_String *s);
void s_print_string_take(S_String *s);
void s_print_i64(int64_t v);
void s_print_f64(double v);
double s_f64_from_bits(uint64_t bits);
double s_f64_from_i64(int64_t value);
int64_t s_i64_from_f64(double value);
void s_print_bool(bool v);
void s_eprint_string(const S_String *str);
void s_eprint_string_take(S_String *str);
void s_eprint_i64(int64_t v);
void s_eprint_f64(double v);
void s_eprint_bool(bool v);
_Noreturn void s_panic(const char *reason);

typedef struct S_Dict S_Dict;

/* Opt-in native ARC checker. Compile both generated C and the runtime with
   -DSIRIUS_ARC_AUDIT. Hooks are compiled away in regular builds. */
#ifdef SIRIUS_ARC_AUDIT
void s_arc_audit_begin(void);
/* Register the offset of the physical size_t refcount field. The offset
   remains valid when the object is relocated; no common header is required. */
void s_arc_audit_new(const void *object, size_t refcount_offset);
void s_arc_audit_retain(const void *object, size_t actual);
void s_arc_audit_release(const void *object, size_t actual);
void s_arc_audit_relocate(uintptr_t previous, const void *object);
/* A scan is independent of retain/release bookkeeping. It enumerates each
   owned child reference, including duplicates, at a stable CFG boundary. */
typedef void (*S_ArcAuditVisit)(const void *child, void *context);
typedef void (*S_ArcAuditScan)(const void *object, S_ArcAuditVisit visit, void *context);
void s_arc_audit_watch(const void *object, S_ArcAuditScan scan);
/* Zero for null or unregistered addresses; never dereferences object. */
uint64_t s_arc_audit_identity(const void *object);
void s_arc_audit_check_edges(void);
void s_arc_audit_check_roots(const void *const *roots, size_t count);
/* Typed ranges describe initialized, owning physical cells. Scanners inspect
   the actual cells; borrowed cells must not appear. Storage and descriptors
   must outlive the registered frame. */
typedef struct S_ArcAuditRootRange {
    const void *cells;
    size_t count, stride;
    S_ArcAuditScan scan;
} S_ArcAuditRootRange;
typedef struct S_ArcAuditFrame {
    struct S_ArcAuditFrame *previous;
    const S_ArcAuditRootRange *ranges;
    size_t count;
} S_ArcAuditFrame;
bool s_arc_audit_roots_enabled(void);
void s_arc_audit_frame_enter(S_ArcAuditFrame *frame, const S_ArcAuditRootRange *ranges, size_t count);
void s_arc_audit_frame_leave(S_ArcAuditFrame *frame);
void s_arc_audit_check_frames(void);
void s_arc_audit_global_root(const void *slot);
/* Scan inline cells, not the backing buffer itself. NULL means no children. */
void s_array_arc_audit_elements(S_Array *array, S_ArcAuditScan scan);
void s_dict_arc_audit_entries(S_Dict *dict, S_ArcAuditScan key, S_ArcAuditScan value);
void s_arc_audit_edge_checkpoint(void);
void s_arc_audit_mir_checkpoint(size_t function, size_t instruction);
/* A function ID is constant within its generated function. Keep one ID
   declaration per function and combine the label with its checkpoint. */
#define S_MIR_FUNCTION(function) enum { s_mir_function_id = (function) };
#define S_MIR_LABEL(instruction) L##instruction:; s_arc_audit_mir_checkpoint(s_mir_function_id, instruction)
#else
#define s_arc_audit_begin() ((void)0)
#define s_arc_audit_new(object, refcount_offset) ((void)0)
#define s_arc_audit_retain(object, actual) ((void)0)
#define s_arc_audit_release(object, actual) ((void)0)
#define s_arc_audit_relocate(previous, object) ((void)(previous))
#define s_arc_audit_watch(object, scan) ((void)0)
#define s_arc_audit_check_edges() ((void)0)
#define s_arc_audit_check_roots(roots, count) ((void)0)
#define s_arc_audit_check_frames() ((void)0)
#define s_array_arc_audit_elements(array, scan) ((void)0)
#define s_dict_arc_audit_entries(dict, key, value) ((void)0)
#define s_arc_audit_edge_checkpoint() ((void)0)
#define s_arc_audit_mir_checkpoint(function, instruction) ((void)0)
#define S_MIR_FUNCTION(function)
#define S_MIR_LABEL(instruction) L##instruction:
#endif

/* Generic, type-specialized-by-the-compiler bootstrap collections.  The
   callbacks retain/drop embedded managed values; NULL denotes trivial data. */
typedef void (*S_CopyElem)(void *, const void *);
typedef void (*S_DropElem)(void *);
typedef uint64_t (*S_HashKey)(const void *);
typedef bool (*S_EqualKey)(const void *, const void *);
/* Ordinary trivial-cell Array[f64] numerical kernels. Same shape and
   ownership contract as the integer kernels; division follows IEEE binary64. */
/* Internal fused-kernel ABI: read span borrows its live input; make returns
   a fresh owned trivial array and writable cells for initializing it.
   unique_data requires an owned unique ordinary trivial array. Both spans
   remain valid only while their array storage remains live and unchanged in size. */
/* Trivial ordinary cells only; caller supplies the compiler-checked width. */
const void *s_array_trivial_data(const S_Array *a, size_t size);
S_Array *s_array_trivial_make(size_t n, size_t size, void **cells);
const double *s_array_f64_data(const S_Array *a);
double *s_array_f64_unique_data(S_Array *a);
S_Array *s_array_f64_make(size_t n, double **cells);
S_Array *s_array_f64_add(const S_Array *left, double lhs, const S_Array *right, double rhs);
S_Array *s_array_f64_sub(const S_Array *left, double lhs, const S_Array *right, double rhs);
S_Array *s_array_f64_mul(const S_Array *left, double lhs, const S_Array *right, double rhs);
S_Array *s_array_f64_div(const S_Array *left, double lhs, const S_Array *right, double rhs);
S_Array *s_array_f64_neg(const S_Array *input);
S_Array *s_array_new(size_t size, S_CopyElem copy, S_DropElem drop);
S_Array *s_array_with_capacity(int64_t capacity, size_t size, S_CopyElem copy, S_DropElem drop);
S_Array *s_array_make(size_t n, const void *data, size_t size, S_CopyElem copy, S_DropElem drop);
/* Each initial element already owns its credit; callbacks remain active. */
S_Array *s_array_make_take(size_t n, const void *data, size_t size, S_CopyElem copy, S_DropElem drop);
#ifdef SIRIUS_ARRAY_SITE_PROFILE
void s_array_profile_init(size_t count);
S_Array *s_array_profile_new(size_t site, size_t size, S_CopyElem copy, S_DropElem drop);
S_Array *s_array_profile_with_capacity(size_t site, int64_t capacity, size_t size, S_CopyElem copy, S_DropElem drop);
S_Array *s_array_profile_make(size_t site, size_t n, const void *data, size_t size, S_CopyElem copy, S_DropElem drop);
S_Array *s_array_profile_make_take(size_t site, size_t n, const void *data, size_t size, S_CopyElem copy, S_DropElem drop);
#endif
/* Experimental independently counted primitive columns. Descriptors must have static
   lifetime; offsets and sizes are emitted using the target C ABI. */
#ifdef SIRIUS_EXPERIMENTAL_SOA
typedef struct { size_t offset, size; } S_SoaField;
typedef struct { size_t row_size, count; const S_SoaField *fields; } S_SoaLayout;
S_Array *s_array_make_soa(size_t n, const void *rows, const S_SoaLayout *layout);
S_Array *s_array_soa_with_capacity(int64_t capacity, const S_SoaLayout *layout);
/* Gather a trivial record into an independent C cell. No borrowed row exists. */
bool s_array_read_soa(const S_Array *a, int64_t i, void *out);
/* Compiler-validated column index and field width (not row offset).
   Copies exactly one cell; no addressable row or borrowed pointer escapes. */
bool s_array_read_soa_field(const S_Array *a, int64_t i, size_t field, size_t width, void *out);
/* Internal read-only borrow of a contiguous column. The compiler supplies
   an actual field index/width. The owner must stay live and unchanged
   (no growth, replacement, consumption or release) throughout the borrow.
   No alignment or typed-lvalue guarantee; use fixed-size memcpy loads.
   Empty spans have NULL data; never perform pointer arithmetic on them. */
typedef struct { const unsigned char *data; size_t length; } S_SoaColumn;
S_SoaColumn s_array_soa_field(const S_Array *a, size_t field, size_t width);
/* Checked signed index; RHS is an independent scalar cell. May replace *owned. */
void s_array_set_soa_field(S_Array **owned, int64_t i, size_t field, size_t width, const void *value);
static inline size_t s_soa_column_index(S_SoaColumn column, int64_t i) {
    if (i < 0 && column.length <= INT64_MAX && i >= -(int64_t)column.length)
        i += (int64_t)column.length;
    if (i < 0 || (uint64_t)i >= column.length) s_panic("index out of bounds");
    return (size_t)i;
}
#endif
S_Array *s_array_retain(S_Array *a);
void s_array_release(S_Array *a);
/* For a private consuming rewrap: test once, transfer every stored credit,
   then free the original storage without invoking element drop callbacks. */
/* Uniqueness of the handle, not necessarily its SoA child buffers. */
bool s_array_is_unique(const S_Array *owned);
void s_array_release_moved(S_Array *owned);
size_t s_array_length(const S_Array *a);
const void *s_array_at(const S_Array *a, int64_t i);
/* Consume receiver on hit or miss. On hit initialize independent output;
   transfer from unique storage, copy from shared storage. On miss leave it untouched. */
bool s_array_get_take(S_Array *owned, int64_t i, void *out);
S_Array *s_array_append(S_Array *owned, const void *item);
/* Taking operands are independent owned cells, never interior pointers.
   The caller clears the moved cells without dropping them after the call. */
S_Array *s_array_append_item_take(S_Array *owned, const void *item);
void s_array_set(S_Array **owned, int64_t index, const void *item);
void s_array_set_item_take(S_Array **owned, int64_t index, const void *item);

/* Internal generated-C ABI. The trivial-cell fast paths need the same physical
   layout as the runtime; keep the definition single-source. Other callers
   should continue to use the ordinary collection API. */
struct S_Array {
    size_t refcount, length, capacity, size;
    S_CopyElem copy;
    S_DropElem drop;
    void *data;
#ifdef SIRIUS_EXPERIMENTAL_SOA
    const S_SoaLayout *soa;
#endif
#ifdef SIRIUS_ARRAY_SITE_PROFILE
    size_t profile_site;
#endif
#ifdef SIRIUS_ARC_AUDIT
    S_ArcAuditScan audit_element;
    bool audit_configured;
#endif
};

/* Checked trivial cells, never an escaping borrowed span. Normalize a negative index
   without signed overflow; check before detaching a shared receiver. The
   compiler supplies an independent RHS of the exact storage type.
   No ownership/profile work is skipped on the shared-buffer slow path. */
static inline int64_t s_array_cell_index(size_t n, int64_t i) {
    if (i < 0 && n <= INT64_MAX && i >= -(int64_t)n) i += (int64_t)n;
    if (i < 0 || (uint64_t)i >= n) s_panic("index out of bounds");
    return i;
}
static inline int64_t s_array_i64_read_cell(const S_Array_i64 *a, int64_t i) {
    if (!a) s_panic("null array");
    i = s_array_cell_index(a->length, i);
#ifdef SIRIUS_ARRAY_CELL_SLOW
    return s_array_i64_get_checked(a, i);
#else
    return a->data[i];
#endif
}
static inline void s_array_i64_write_cell(S_Array_i64 **owned, int64_t i, int64_t value) {
    S_Array_i64 *a = *owned;
    if (!a) s_panic("null array");
    i = s_array_cell_index(a->length, i);
#ifndef SIRIUS_ARRAY_CELL_SLOW
    if (a->refcount == 1) { a->data[i] = value; return; }
#endif
    s_array_i64_set(owned, i, value);
}
/* Only emitted after a verified nonnegative range proof. Keep the
   uniqueness test and the ordinary CoW fallback; the differential flag
   executes all original checked cell operations instead. */
static inline int64_t s_array_i64_read_proven(const S_Array_i64 *a, int64_t i) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED)
    return s_array_i64_read_cell(a, i);
#else
    return a->data[i];
#endif
}
static inline void s_array_i64_write_proven(S_Array_i64 **owned, int64_t i, int64_t value) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED)
    s_array_i64_write_cell(owned, i, value);
#else
    S_Array_i64 *a = *owned;
    if (a->refcount == 1) { a->data[i] = value; return; }
    s_array_i64_set(owned, i, value);
#endif
}
/* A loop guard is observational only: never detach at entry. The emitter
   proves that a true guard cannot be invalidated before the next write.
   A false guard keeps the original per-write CoW path. */
static inline bool s_array_i64_loop_unique(const S_Array_i64 *a) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED) || defined(SIRIUS_ARRAY_LOOP_UNGUARDED)
    (void)a;
    return false;
#else
    return a && a->refcount == 1;
#endif
}
static inline void s_array_i64_write_guarded(S_Array_i64 **owned, int64_t i, int64_t value, bool unique) {
    if (unique) {
#ifdef SIRIUS_ARC_AUDIT
        if (!*owned || (*owned)->refcount != 1 || i < 0 || (uint64_t)i >= (*owned)->length)
            s_panic("invalid loop uniqueness proof");
#endif
        (*owned)->data[i] = value;
        return;
    }
    s_array_i64_write_proven(owned, i, value);
}
/* The proven region cannot acquire another owner. A successful indexed
   replacement makes the selected storage unique, even after CoW. Refresh
   only after the actual write, never eagerly in the loop preheader. */
static inline void s_array_i64_write_guarded_update(S_Array_i64 **owned, int64_t i, int64_t value, bool *unique) {
    if (*unique) {
        s_array_i64_write_guarded(owned, i, value, true);
        return;
    }
    s_array_i64_write_proven(owned, i, value);
#if !defined(SIRIUS_ARRAY_CELL_SLOW) && !defined(SIRIUS_ARRAY_RANGE_CHECKED) && !defined(SIRIUS_ARRAY_LOOP_UNGUARDED)
    *unique = true;
#endif
}
/* A verified same-extent read group has already normalized and checked
   the index. The emitter immediately loads and retains the typed cell. */
static inline const void *s_array_at_proven(const S_Array *a, int64_t i) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED)
    const void *item = s_array_at(a, i);
    if (!item) s_panic("index out of bounds");
    return item;
#else
    return (const char *)a->data + (size_t)i * a->size;
#endif
}
static inline void s_array_check_trivial(const S_Array *a, size_t width) {
    if (a->size != width || a->copy || a->drop) s_panic("invalid trivial array storage");
}
/* The emitter loads the typed value immediately; the pointer cannot survive
   a MIR instruction, let alone a mutation or a callback. */
static inline const void *s_array_trivial_at(const S_Array *a, int64_t i, size_t width) {
    if (!a) s_panic("index out of bounds");
    i = s_array_cell_index(a->length, i);
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) s_panic("SoA array has no addressable row");
#endif
    s_array_check_trivial(a, width);
#ifdef SIRIUS_ARRAY_CELL_SLOW
    return s_array_at(a, i);
#else
    return (const char *)a->data + (size_t)i * width;
#endif
}
static inline void s_array_trivial_set(S_Array **owned, int64_t i, const void *value, size_t width) {
    S_Array *a = *owned;
    if (!a) s_panic("index out of bounds");
    i = s_array_cell_index(a->length, i);
#ifdef SIRIUS_EXPERIMENTAL_SOA
    /* Legacy automatic SoA stores the packed column width in size, not
       the padded C row width. Scatter through the existing runtime path. */
    if (a->soa) {
        if (a->soa->row_size != width || a->copy || a->drop) s_panic("invalid trivial array storage");
        s_array_set(owned, i, value);
        return;
    }
#endif
    s_array_check_trivial(a, width);
#ifndef SIRIUS_ARRAY_CELL_SLOW
    if (a->refcount == 1) {
        memcpy((char *)a->data + (size_t)i * width, value, width);
        return;
    }
#endif
    s_array_set(owned, i, value);
}

/* Proven ordinary f64 cells have no element ownership callbacks. Keep the
   exact checked helpers for differential execution and shared-buffer writes. */
static inline double s_array_f64_read_proven(const S_Array *a, int64_t i) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED)
    return *(const double *)s_array_trivial_at(a, i, sizeof(double));
#else
    return ((const double *)a->data)[i];
#endif
}
static inline void s_array_f64_write_proven(S_Array **owned, int64_t i, double value) {
#if !defined(SIRIUS_ARRAY_CELL_SLOW) && !defined(SIRIUS_ARRAY_RANGE_CHECKED)
    if ((*owned)->refcount == 1) {
        memcpy((char *)(*owned)->data + (size_t)i * sizeof(value), &value, sizeof(value));
        return;
    }
#endif
    s_array_trivial_set(owned, i, &value, sizeof(value));
}
static inline bool s_array_f64_loop_unique(const S_Array *a) {
#if defined(SIRIUS_ARRAY_CELL_SLOW) || defined(SIRIUS_ARRAY_RANGE_CHECKED) || defined(SIRIUS_ARRAY_LOOP_UNGUARDED)
    (void)a;
    return false;
#else
    return a && a->refcount == 1;
#endif
}
static inline void s_array_f64_write_guarded(S_Array **owned, int64_t i, double value, bool unique) {
    if (unique) {
#ifdef SIRIUS_ARC_AUDIT
        if (!*owned || (*owned)->refcount != 1 || i < 0 || (uint64_t)i >= (*owned)->length)
            s_panic("invalid loop uniqueness proof");
        s_array_check_trivial(*owned, sizeof(value));
#endif
        memcpy((char *)(*owned)->data + (size_t)i * sizeof(value), &value, sizeof(value));
        return;
    }
    s_array_f64_write_proven(owned, i, value);
}

/* Consuming append of an independent, compiler-typed trivial cell. Fast
   only when no relocation, retain/drop, or CoW is required. Instrumented
   capacity/site builds take the accounting-aware runtime path even for a
   unique buffer. The original APIs remain available for arbitrary C callers. */
static inline S_Array_i64 *s_array_i64_append_cell(S_Array_i64 *a, int64_t value) {
#if !defined(SIRIUS_ARRAY_APPEND_SLOW) && !defined(SIRIUS_MEMORY_PROFILE) && !defined(SIRIUS_ARRAY_SITE_PROFILE)
    if (a && a->refcount == 1 && a->length < a->capacity) {
        a->data[a->length++] = value;
        return a;
    }
#endif
    return s_array_i64_append_take(a, value);
}
static inline S_Array *s_array_trivial_append(S_Array *a, const void *value, size_t width) {
    if (!a) s_panic("null array");
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) {
        if (a->soa->row_size != width || a->copy || a->drop) s_panic("invalid trivial array storage");
        return s_array_append(a, value);
    }
#endif
    s_array_check_trivial(a, width);
#if !defined(SIRIUS_ARRAY_APPEND_SLOW) && !defined(SIRIUS_MEMORY_PROFILE) && !defined(SIRIUS_ARRAY_SITE_PROFILE)
    if (a->refcount == 1 && a->length < a->capacity) {
        memcpy((char *)a->data + a->length * width, value, width);
        a->length++;
        return a;
    }
#endif
    return s_array_append(a, value);
}

S_Dict *s_dict_new(size_t ksize, size_t vsize, S_CopyElem kcopy, S_DropElem kdrop,
                   S_CopyElem vcopy, S_DropElem vdrop, S_HashKey hash, S_EqualKey eq);
S_Dict *s_dict_retain(S_Dict *d);
void s_dict_release(S_Dict *d);
/* For a private consuming rewrap: test once, transfer every stored credit,
   then free the original storage without invoking element drop callbacks. */
bool s_dict_is_unique(const S_Dict *owned);
void s_dict_release_moved(S_Dict *owned);
S_Dict *s_dict_insert(S_Dict *owned, const void *key, const void *value);
/* Each true flag transfers one credit, including on equal-key overwrite.
   Non-taking operands retain the usual borrowed contract. */
S_Dict *s_dict_insert_entries_take(S_Dict *owned, const void *key, const void *value, bool take_key, bool take_value);
const void *s_dict_get(const S_Dict *d, const void *key);
/* Same consuming contract; key is borrowed through lookup only. */
bool s_dict_get_take(S_Dict *owned, const void *key, void *out);
size_t s_dict_length(const S_Dict *d);
/* Read-only traversal cursors are stable while the dictionary is unmodified. */
int64_t s_dict_next_slot(const S_Dict *d, int64_t after);
const void *s_dict_key_slot(const S_Dict *d, int64_t slot);
const void *s_dict_value_slot(const S_Dict *d, int64_t slot);
uint64_t s_hash_i64_key(const void *key);
bool s_eq_i64_key(const void *a, const void *b);
uint64_t s_hash_string_key(const void *key);
bool s_eq_string_key(const void *a, const void *b);
int s_string_compare(const S_String *a, const S_String *b);
size_t s_string_length(const S_String *s);
S_Optional_i64 s_string_byte_at(const S_String *s, int64_t i);
S_String *s_string_slice(const S_String *s, int64_t start, int64_t end);
S_Optional_i64 s_string_find(const S_String *s, const S_String *needle);
bool s_string_starts_with(const S_String *s, const S_String *prefix);
bool s_string_ends_with(const S_String *s, const S_String *suffix);
S_String *s_string_from_i64(int64_t value);
S_String *s_string_from_f64(double value);
S_String *s_string_join(const S_String *separator, const S_Array *parts);
/* Take ownership of arguments passed by the Sirius C emitter. */
S_Optional_i64 s_string_byte_at_take(S_String *s, int64_t index);
S_String *s_string_slice_take(S_String *s, int64_t start, int64_t end);
S_Optional_i64 s_string_find_take(S_String *s, S_String *needle);
bool s_string_starts_with_take(S_String *s, S_String *prefix);
bool s_string_ends_with_take(S_String *s, S_String *suffix);
S_String *s_string_join_take(S_String *separator, S_Array *parts);
S_Optional_string s_read_text_take(S_String *path);
bool s_write_text_take(S_String *path, S_String *text);
void s_rewrite_init(int argc, char **argv);
S_Array *s_arguments(void);

#endif /* SIRIUS_REWRITE_RUNTIME_H */
