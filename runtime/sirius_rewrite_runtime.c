#if !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#endif
#include "sirius_rewrite_runtime.h"
#include <inttypes.h>
#include <float.h>
#include <math.h>
#include <limits.h>
#include <wchar.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <dirent.h>
#include <sys/stat.h>
#endif

/* The typed header is a real object, not NULL (an absent owner).
   No append may mutate or relocate it. */
#ifdef SIRIUS_EMPTY_I64_SENTINEL
static S_Array_i64 s_empty_i64 = { .refcount = SIZE_MAX, .length = 0, .capacity = 0 };
#endif

#ifdef SIRIUS_ARC_AUDIT
/* Debug-only shadow credits for all ARC-managed native objects. Each owned
   child edge counts via the real retain/release hooks, not via pointer identity.
   This also detects objects leaked from unreachable cycles or dropped frames. */
typedef struct S_ArcAuditNode {
    uintptr_t address;
    size_t credits, incoming, refcount_offset;
    uint64_t identity;
    bool immortal;
    S_ArcAuditScan scan;
    struct S_ArcAuditNode *next, *previous, *hash_next;
} S_ArcAuditNode;
static S_ArcAuditNode *s_arc_audit_objects;
static S_ArcAuditNode **s_arc_audit_buckets;
static size_t s_arc_audit_capacity, s_arc_audit_count;
static uint64_t s_arc_audit_next_identity;
static S_ArcAuditFrame *s_arc_audit_frames;
typedef struct S_ArcAuditGlobalRoot {
    const void *slot;
    struct S_ArcAuditGlobalRoot *next;
} S_ArcAuditGlobalRoot;
static S_ArcAuditGlobalRoot *s_arc_audit_globals;
static bool s_arc_audit_started;
static bool s_arc_audit_terminating;
typedef struct S_ArcAuditSampling {
    size_t interval, remaining, checks;
} S_ArcAuditSampling;
static S_ArcAuditSampling s_arc_audit_edge, s_arc_audit_root, s_arc_audit_mir;
static bool s_arc_audit_in_mir_check;
static size_t s_arc_audit_mir_function, s_arc_audit_mir_instruction;
static void s_arc_audit_fail(const char *problem) {
    if (s_arc_audit_in_mir_check)
        fprintf(stderr, "Sirius ARC audit: at f%zu L%zu (prepared MIR)\n",
                s_arc_audit_mir_function, s_arc_audit_mir_instruction);
    fprintf(stderr, "Sirius ARC audit: %s\n", problem);
    fflush(stderr);
    _Exit(86);
}
/* Keep the iterable live-object list, but index it by address. Compiler
   processes have many thousands of simultaneous buffers. Linear searches
   on every retain/release made whole-process auditing impractical. */
static size_t s_arc_audit_hash(uintptr_t address, size_t capacity) {
    address ^= address >> 4;
    address *= (uintptr_t)0x9e3779b1u;
    address ^= address >> 16;
    return (size_t)address & (capacity - 1);
}
static S_ArcAuditNode **s_arc_audit_find_address(uintptr_t address) {
    S_ArcAuditNode **slot = &s_arc_audit_buckets[s_arc_audit_hash(address, s_arc_audit_capacity)];
    while (*slot && (*slot)->address != address) slot = &(*slot)->hash_next;
    return slot;
}
static S_ArcAuditNode **s_arc_audit_find(const void *object) {
    if (!s_arc_audit_capacity) s_arc_audit_fail("untracked object");
    return s_arc_audit_find_address((uintptr_t)object);
}
static void s_arc_audit_reserve(void) {
    if (s_arc_audit_count < s_arc_audit_capacity / 2) return;
    if (s_arc_audit_capacity > SIZE_MAX / 2 / sizeof(*s_arc_audit_buckets))
        s_arc_audit_fail("audit table overflow");
    size_t capacity = s_arc_audit_capacity ? s_arc_audit_capacity * 2 : 256;
    S_ArcAuditNode **buckets = calloc(capacity, sizeof(*buckets));
    if (!buckets) s_arc_audit_fail("out of memory");
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next) {
        size_t index = s_arc_audit_hash(node->address, capacity);
        node->hash_next = buckets[index];
        buckets[index] = node;
    }
    free(s_arc_audit_buckets);
    s_arc_audit_buckets = buckets;
    s_arc_audit_capacity = capacity;
}
static size_t s_arc_audit_read_refcount(const void *object, size_t offset) {
    size_t actual;
    memcpy(&actual, (const unsigned char *)object + offset, sizeof(actual));
    return actual;
}
static void s_arc_audit_check_immortal(const S_ArcAuditNode *node) {
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    if (node->address == (uintptr_t)&s_empty_i64) {
        if (s_empty_i64.refcount != SIZE_MAX)
            s_arc_audit_fail("empty i64 sentinel refcount changed");
        if (s_empty_i64.length || s_empty_i64.capacity)
            s_arc_audit_fail("empty i64 sentinel extent changed");
        return;
    }
#endif
    if (s_arc_audit_read_refcount((const void *)node->address, node->refcount_offset) != SIZE_MAX)
        s_arc_audit_fail("static string refcount changed");
}
static void s_arc_audit_report(void) {
    /* A fatal process exit has no live caller to return ownership to. */
    if (s_arc_audit_terminating) return;
    if (s_arc_audit_frames) s_arc_audit_fail("ARC frames left on normal exit");
    if (s_arc_audit_edge.interval && !s_arc_audit_edge.checks)
        s_arc_audit_fail("no edge checkpoints");
    if (s_arc_audit_root.interval && !s_arc_audit_root.checks)
        s_arc_audit_fail("no exact root checkpoints");
    if (s_arc_audit_mir.interval && !s_arc_audit_mir.checks)
        s_arc_audit_fail("no MIR root checkpoints");
    size_t objects = 0, credits = 0;
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next) {
        if (node->immortal) {
            s_arc_audit_check_immortal(node);
            continue;
        }
        objects++;
        credits += node->credits;
    }
    if (objects) {
        fprintf(stderr, "Sirius ARC audit: %zu live objects, %zu outstanding credits\n", objects, credits);
        fflush(stderr);
        _Exit(86);
    }
    while (s_arc_audit_objects) {
        S_ArcAuditNode *node = s_arc_audit_objects;
        s_arc_audit_objects = node->next;
        free(node);
    }
    free(s_arc_audit_buckets);
    if (getenv("SIRIUS_ARC_AUDIT_EDGE_REPORT"))
        fprintf(stderr, "Sirius ARC audit: %zu edge checkpoints\n", s_arc_audit_edge.checks);
    if (getenv("SIRIUS_ARC_AUDIT_ROOT_REPORT"))
        fprintf(stderr, "Sirius ARC audit: %zu exact root checkpoints\n", s_arc_audit_root.checks);
    if (getenv("SIRIUS_ARC_AUDIT_MIR_REPORT"))
        fprintf(stderr, "Sirius ARC audit: %zu MIR root checkpoints\n", s_arc_audit_mir.checks);
    if (getenv("SIRIUS_ARC_AUDIT_REPORT")) fputs("Sirius ARC audit: clean exit\n", stderr);
}
static size_t s_arc_audit_interval(const char *name) {
    const char *interval = getenv(name);
    if (!interval || !*interval) return 0;
    char *end;
    errno = 0;
    uintmax_t value = strtoumax(interval, &end, 10);
    if (*interval < '0' || *interval > '9' || *end || errno || value > SIZE_MAX)
        s_arc_audit_fail("invalid ARC checkpoint interval");
    return (size_t)value;
}
void s_arc_audit_begin(void) {
    if (s_arc_audit_started) return;
    if (atexit(s_arc_audit_report)) s_arc_audit_fail("cannot register final report");
    s_arc_audit_started = true;
    s_arc_audit_edge.interval = s_arc_audit_interval("SIRIUS_ARC_AUDIT_EDGE_INTERVAL");
    s_arc_audit_root.interval = s_arc_audit_interval("SIRIUS_ARC_AUDIT_ROOT_INTERVAL");
    s_arc_audit_mir.interval = s_arc_audit_interval("SIRIUS_ARC_AUDIT_MIR_INTERVAL");
    s_arc_audit_edge.remaining = s_arc_audit_root.remaining = s_arc_audit_mir.remaining = 1;
}
bool s_arc_audit_roots_enabled(void) { return s_arc_audit_root.interval != 0 || s_arc_audit_mir.interval != 0; }
static void s_arc_audit_register(const void *object, size_t refcount_offset, bool immortal) {
    s_arc_audit_begin();
    s_arc_audit_reserve();
    if (!object || *s_arc_audit_find(object) ||
        s_arc_audit_read_refcount(object, refcount_offset) != (immortal ? SIZE_MAX : 1))
        s_arc_audit_fail("invalid allocation credit");
    S_ArcAuditNode *node = malloc(sizeof(*node));
    if (!node) s_arc_audit_fail("out of memory");
    if (s_arc_audit_next_identity == UINT64_MAX) s_arc_audit_fail("allocation identity overflow");
    *node = (S_ArcAuditNode){.address = (uintptr_t)object, .credits = immortal ? 0 : 1,
        .identity = ++s_arc_audit_next_identity,
        .refcount_offset = refcount_offset, .immortal = immortal, .next = s_arc_audit_objects};
    if (s_arc_audit_objects) s_arc_audit_objects->previous = node;
    s_arc_audit_objects = node;
    *s_arc_audit_find(object) = node;
    s_arc_audit_count++;
}
void s_arc_audit_new(const void *object, size_t refcount_offset) {
    s_arc_audit_register(object, refcount_offset, false);
}
#ifdef SIRIUS_STATIC_STRINGS
static void s_string_register_static(const S_String *str) {
    if (!str || str->refcount != S_STRING_STATIC_RC || !str->data || str->data[str->length] != '\0')
        s_arc_audit_fail("invalid static string");
    s_arc_audit_register(str, offsetof(S_String, refcount), true);
}
static void s_arc_audit_static_use(const S_String *str) {
    S_ArcAuditNode *node = *s_arc_audit_find(str);
    if (!node || !node->immortal) s_arc_audit_fail("unregistered static string");
}
#endif
/* Observational only: a loan never acquires an ARC credit. Allocation
   identity survives relocation, but not release and reuse of an address. */
uint64_t s_arc_audit_identity(const void *object) {
    if (!object) return 0;
    S_ArcAuditNode *node = s_arc_audit_capacity ? *s_arc_audit_find(object) : NULL;
    return node ? node->identity : 0;
}
void s_arc_audit_retain(const void *object, size_t actual) {
    if (!object) return;
    S_ArcAuditNode *node = *s_arc_audit_find(object);
    if (!node || node->immortal || node->credits == SIZE_MAX || actual != node->credits + 1) {
        s_arc_audit_fail("retain credit mismatch");
    }
    node->credits++;
}
void s_arc_audit_release(const void *object, size_t actual) {
    if (!object) return;
    S_ArcAuditNode **slot = s_arc_audit_find(object);
    S_ArcAuditNode *node = *slot;
    if (!node || node->immortal || !node->credits || actual != node->credits - 1)
        s_arc_audit_fail("release credit mismatch");
    if (actual) node->credits--;
    else {
        *slot = node->hash_next;
        if (node->previous) node->previous->next = node->next;
        else s_arc_audit_objects = node->next;
        if (node->next) node->next->previous = node->previous;
        s_arc_audit_count--;
        free(node);
    }
}
void s_arc_audit_watch(const void *object, S_ArcAuditScan scan) {
    S_ArcAuditNode *node = *s_arc_audit_find(object);
    if (!node || node->immortal || !scan) s_arc_audit_fail("invalid edge scanner");
    node->scan = scan;
}
static void s_arc_audit_visit(const void *child, void *context) {
    (void)context;
    if (!child) return;
    S_ArcAuditNode *node = *s_arc_audit_find(child);
    if (!node) s_arc_audit_fail("untracked heap child edge");
    if (node->immortal) return;
    if (node->incoming == SIZE_MAX) s_arc_audit_fail("heap child edge overflow");
    node->incoming++;
}
void s_arc_audit_check_edges(void) {
    /* Scan a stable heap state; no callbacks may retain/release/allocate. */
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next) {
        /* Re-read physical storage, independently of transition arguments.
           Resolve the offset against the current address after relocation. */
        if (node->immortal) {
            s_arc_audit_check_immortal(node);
            continue;
        }
        size_t actual = s_arc_audit_read_refcount((const void *)node->address, node->refcount_offset);
        if (actual != node->credits) {
            fprintf(stderr, "Sirius ARC audit: physical refcount %zu, shadow credits %zu\n", actual, node->credits);
            s_arc_audit_fail("physical refcount mismatch");
        }
        node->incoming = 0;
    }
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next)
        if (node->scan) node->scan((const void *)node->address, s_arc_audit_visit, NULL);
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next)
        if (!node->immortal && node->credits < node->incoming) s_arc_audit_fail("heap child credits missing");
}
/* The first boundary is due immediately, then every interval boundaries.
   Count a checkpoint only after its scan completed successfully. */
static bool s_arc_audit_due(S_ArcAuditSampling *sampling) {
    return sampling->interval && !--sampling->remaining;
}
static void s_arc_audit_checked(S_ArcAuditSampling *sampling) {
    sampling->checks++;
    sampling->remaining = sampling->interval;
}
static void s_arc_audit_check_generated_frames(void) {
    if (!s_arc_audit_frames) s_arc_audit_fail("missing generated ARC frame");
    s_arc_audit_check_frames();
}
void s_arc_audit_edge_checkpoint(void) {
    bool roots = s_arc_audit_due(&s_arc_audit_root);
    bool edges = s_arc_audit_due(&s_arc_audit_edge);
    if (roots) {
        s_arc_audit_check_generated_frames();
        s_arc_audit_checked(&s_arc_audit_root);
    }
    if (edges) {
        if (!roots) s_arc_audit_check_edges();
        s_arc_audit_checked(&s_arc_audit_edge);
    }
}
/* The label precedes a complete prepared-MIR instruction. All predecessor
   transfers, clears and edge drops have completed, including call results.
   Never enter this checker in the middle of a multi-step C instruction. */
void s_arc_audit_mir_checkpoint(size_t function, size_t instruction) {
    if (!s_arc_audit_due(&s_arc_audit_mir)) return;
    s_arc_audit_mir_function = function;
    s_arc_audit_mir_instruction = instruction;
    s_arc_audit_in_mir_check = true;
    s_arc_audit_check_generated_frames();
    s_arc_audit_in_mir_check = false;
    s_arc_audit_checked(&s_arc_audit_mir);
}
static void s_arc_audit_check_exact(void) {
    for (S_ArcAuditNode *node = s_arc_audit_objects; node; node = node->next)
        if (!node->immortal && node->credits != node->incoming) s_arc_audit_fail("heap root/child credit mismatch");
}
void s_arc_audit_check_roots(const void *const *roots, size_t count) {
    if (!roots && count) s_arc_audit_fail("invalid root list");
    s_arc_audit_check_edges();
    for (size_t i = 0; i < count; ++i) s_arc_audit_visit(roots[i], NULL);
    s_arc_audit_check_exact();
}
void s_arc_audit_frame_enter(S_ArcAuditFrame *frame, const S_ArcAuditRootRange *ranges, size_t count) {
    if (!frame || (!ranges && count)) s_arc_audit_fail("invalid ARC frame");
    for (size_t i = 0; i < count; ++i) {
        const S_ArcAuditRootRange *range = &ranges[i];
        if (!range->cells || !range->scan || !range->stride || !range->count ||
            range->count > SIZE_MAX / range->stride)
            s_arc_audit_fail("invalid ARC root range");
    }
    frame->previous = s_arc_audit_frames;
    frame->ranges = ranges;
    frame->count = count;
    s_arc_audit_frames = frame;
}
void s_arc_audit_frame_leave(S_ArcAuditFrame *frame) {
    if (s_arc_audit_frames != frame) s_arc_audit_fail("ARC frame stack mismatch");
    s_arc_audit_frames = frame->previous;
}
void s_arc_audit_global_root(const void *slot) {
    if (!slot) s_arc_audit_fail("invalid global root");
    for (S_ArcAuditGlobalRoot *root = s_arc_audit_globals; root; root = root->next)
        if (root->slot == slot) return;
    S_ArcAuditGlobalRoot *root = malloc(sizeof(*root));
    if (!root) s_arc_audit_fail("out of memory");
    *root = (S_ArcAuditGlobalRoot){slot, s_arc_audit_globals};
    s_arc_audit_globals = root;
}
void s_arc_audit_check_frames(void) {
    s_arc_audit_check_edges();
    for (const S_ArcAuditFrame *frame = s_arc_audit_frames; frame; frame = frame->previous) {
        for (size_t i = 0; i < frame->count; ++i) {
            const S_ArcAuditRootRange *range = &frame->ranges[i];
            const unsigned char *cells = range->cells;
            for (size_t j = 0; j < range->count; ++j)
                range->scan(cells + j * range->stride, s_arc_audit_visit, NULL);
        }
    }
    for (const S_ArcAuditGlobalRoot *root = s_arc_audit_globals; root; root = root->next) {
        const void *object = NULL;
        memcpy(&object, root->slot, sizeof(object));
        s_arc_audit_visit(object, NULL);
    }
    s_arc_audit_check_exact();
}
void s_arc_audit_relocate(uintptr_t previous, const void *object) {
    if (!s_arc_audit_capacity || !object) s_arc_audit_fail("invalid relocated object");
    S_ArcAuditNode **slot = s_arc_audit_find_address(previous);
    S_ArcAuditNode *node = *slot;
    if (!node || node->immortal) s_arc_audit_fail("invalid relocated object");
    if ((uintptr_t)object == previous) return;
    if (*s_arc_audit_find(object)) s_arc_audit_fail("duplicate relocated object");
    *slot = node->hash_next;
    node->address = (uintptr_t)object;
    node->hash_next = NULL;
    *s_arc_audit_find(object) = node;
}
#endif

_Noreturn void s_panic(const char *reason) {
#ifdef SIRIUS_ARC_AUDIT
    /* Preserve the fatal diagnostic; check credit transitions up to the
       panic, but do not mistake un-unwound process frames for leaks. */
    s_arc_audit_terminating = true;
#endif
    fprintf(stderr, "Sirius panic: %s\n", reason);
    exit(1);
}

/* Optional whole-process ownership measurements for the rewrite's active ABI.
   No layout changes or counter operations in ordinary builds. */
#if defined(SIRIUS_OWNERSHIP_PEAK) && !defined(SIRIUS_OWNERSHIP_PROFILE)
#error SIRIUS_OWNERSHIP_PEAK requires SIRIUS_OWNERSHIP_PROFILE
#endif
#ifdef SIRIUS_OWNERSHIP_PROFILE
#ifdef SIRIUS_EXPERIMENTAL_SOA
#define OWN_SOA_FIELDS(X) X(soa_new) X(soa_retain) X(soa_release) X(soa_free) \
    X(soa_clone) X(soa_copied) X(soa_copied_bytes) X(soa_grow)
#else
#define OWN_SOA_FIELDS(X)
#endif
#define OWN_FIELDS(X) \
    X(alloc_calls) X(realloc_calls) X(i64_new) X(i64_retain) \
    X(i64_release) X(i64_free) X(i64_clone) X(i64_copied) \
    X(i64_grow) X(array_new) X(array_retain) X(array_release) \
    X(array_free) X(array_clone) X(array_copied) X(array_grow) \
    X(dict_new) X(dict_retain) X(dict_release) X(dict_free) \
    X(dict_clone) X(dict_copied) X(dict_grow) X(string_new) \
    X(string_retain) X(string_release) X(string_free) OWN_SOA_FIELDS(X)
#define OWN_DECLARE(field) uint64_t field;
static struct { OWN_FIELDS(OWN_DECLARE) } s_ownership;
#undef OWN_DECLARE
#ifdef SIRIUS_OWNERSHIP_PEAK
/* Count live ARC buffers, not capacity bytes or allocator RSS. The original
   counter report remains unchanged when this extra measurement is disabled. */
static uint64_t s_ownership_peak;
static void s_ownership_sample(void) {
    uint64_t live = (s_ownership.i64_new - s_ownership.i64_free)
                  + (s_ownership.array_new - s_ownership.array_free)
                  + (s_ownership.dict_new - s_ownership.dict_free)
                  + (s_ownership.string_new - s_ownership.string_free);
#ifdef SIRIUS_EXPERIMENTAL_SOA
    live += s_ownership.soa_new - s_ownership.soa_free;
#endif
    if (live > s_ownership_peak) s_ownership_peak = live;
}
#endif
static void s_ownership_report(void) {
    fputs("S_OWNERSHIP_PROFILE", stderr);
#define OWN_PRINT(field) fprintf(stderr, " " #field "=%" PRIu64, s_ownership.field);
    OWN_FIELDS(OWN_PRINT)
#undef OWN_PRINT
    fputc('\n', stderr);
#ifdef SIRIUS_OWNERSHIP_PEAK
    fprintf(stderr, "S_OWNERSHIP_PEAK live_buffers=%" PRIu64 "\n", s_ownership_peak);
#endif
}
#ifdef SIRIUS_OWNERSHIP_PEAK
#define OWN(statement) do { statement; s_ownership_sample(); } while (0)
#else
#define OWN(statement) do { statement; } while (0)
#endif
#else
#define OWN(statement) ((void)0)
#endif

/* Requested heap bytes, not allocator usable size/RSS. Separate from ARC
   instrumentation and ownership event counts. No allocation headers, pointer
   table or extra work in ordinary builds. Categories describe the allocation
   itself (nested backing objects are charged independently). */
#ifdef SIRIUS_MEMORY_PROFILE
#ifdef SIRIUS_EXPERIMENTAL_SOA
#define MEM_SOA_KINDS(X) X(soa_header) X(soa_data)
#else
#define MEM_SOA_KINDS(X)
#endif
#define MEM_KINDS(X) \
    X(string) X(i64_array) X(array_header) X(array_data) \
    X(dict_header) X(dict_table) X(dict_entry) X(map_header) X(map_table) X(element_temp) MEM_SOA_KINDS(X)
#define MEM_ENUM(kind) MEM_##kind,
typedef enum { MEM_KINDS(MEM_ENUM) MEM_COUNT } S_MemKind;
#undef MEM_ENUM
#define MEM_NAME(kind) #kind,
static const char *const s_mem_names[] = { MEM_KINDS(MEM_NAME) };
#undef MEM_NAME
typedef struct {
    uint64_t live, peak, allocated, freed, resize_in, resize_out, allocs, resizes, frees;
    uint64_t reserved, used, peak_reserved, peak_used, peak_slack, used_at_peak_reserved, at_heap_peak;
} S_MemStats;
static S_MemStats s_mem[MEM_COUNT];
static uint64_t s_mem_live, s_mem_peak;
static void s_mem_add(uint64_t *value, uint64_t n) {
    if (n > UINT64_MAX - *value) s_panic("memory profile counter overflow");
    *value += n;
}
static void s_mem_sub(uint64_t *value, uint64_t n) {
    if (n > *value) s_panic("memory profile counter underflow");
    *value -= n;
}
static void s_mem_change(S_MemKind kind, size_t old, size_t n) {
    S_MemStats *m = &s_mem[kind];
    s_mem_sub(&m->live, old); s_mem_sub(&s_mem_live, old);
    s_mem_add(&m->live, n); s_mem_add(&s_mem_live, n);
    if (m->live > m->peak) m->peak = m->live;
    if (s_mem_live > s_mem_peak) {
        s_mem_peak = s_mem_live;
        for (size_t i = 0; i < MEM_COUNT; ++i) s_mem[i].at_heap_peak = s_mem[i].live;
    }
}
static void s_mem_alloc(S_MemKind kind, size_t n) {
    S_MemStats *m = &s_mem[kind];
    s_mem_add(&m->allocated, n); s_mem_add(&m->allocs, 1);
    s_mem_change(kind, 0, n);
}
static void s_mem_free(S_MemKind kind, size_t n) {
    S_MemStats *m = &s_mem[kind];
    s_mem_add(&m->freed, n); s_mem_add(&m->frees, 1);
    s_mem_change(kind, n, 0);
}
static void s_mem_resize(S_MemKind kind, size_t old, size_t n) {
    S_MemStats *m = &s_mem[kind];
    s_mem_add(&m->resize_out, old); s_mem_add(&m->resize_in, n);
    s_mem_add(&m->resizes, 1); s_mem_change(kind, old, n);
}
/* Capacity counters describe logical collection slots at mutation boundaries,
   not heap allocation events. Rehash overlap and empty calloc placeholders
   affect requested bytes but not logical capacity. */
static void s_mem_capacity(S_MemKind kind, size_t old_cap, size_t old_used,
                           size_t cap, size_t used) {
    S_MemStats *m = &s_mem[kind];
    if (old_used > old_cap || used > cap) s_panic("invalid memory profile capacity");
    s_mem_sub(&m->reserved, old_cap); s_mem_sub(&m->used, old_used);
    s_mem_add(&m->reserved, cap); s_mem_add(&m->used, used);
    if (m->reserved > m->peak_reserved) {
        m->peak_reserved = m->reserved;
        m->used_at_peak_reserved = m->used;
    }
    if (m->used > m->peak_used) m->peak_used = m->used;
    if (m->reserved - m->used > m->peak_slack) m->peak_slack = m->reserved - m->used;
}
static void s_mem_report(void) {
    fprintf(stderr, "S_MEMORY_PROFILE live=%" PRIu64 " peak=%" PRIu64 "\n", s_mem_live, s_mem_peak);
    for (size_t i = 0; i < MEM_COUNT; ++i) {
        const S_MemStats *m = &s_mem[i];
        fprintf(stderr, "S_MEMORY_KIND %s", s_mem_names[i]);
#define MEM_PRINT(field) fprintf(stderr, " " #field "=%" PRIu64, m->field);
        MEM_PRINT(live) MEM_PRINT(peak) MEM_PRINT(allocated) MEM_PRINT(freed)
        MEM_PRINT(resize_in) MEM_PRINT(resize_out) MEM_PRINT(allocs) MEM_PRINT(resizes) MEM_PRINT(frees)
        MEM_PRINT(reserved) MEM_PRINT(used) MEM_PRINT(peak_reserved) MEM_PRINT(peak_used)
        MEM_PRINT(peak_slack) MEM_PRINT(used_at_peak_reserved) MEM_PRINT(at_heap_peak)
#undef MEM_PRINT
        fputc('\n', stderr);
    }
}
#define MEM_ALLOC(kind, n) s_mem_alloc(MEM_##kind, (n))
#define MEM_FREE(kind, n) s_mem_free(MEM_##kind, (n))
#define MEM_FREE_IF(kind, ptr, n) do { if (ptr) MEM_FREE(kind, n); } while (0)
#define MEM_RESIZE(kind, old, n) s_mem_resize(MEM_##kind, (old), (n))
#define MEM_CAP(kind, old_cap, old_used, cap, used) s_mem_capacity(MEM_##kind, (old_cap), (old_used), (cap), (used))
#else
#define MEM_ALLOC(kind, n) ((void)0)
#define MEM_FREE(kind, n) ((void)0)
#define MEM_FREE_IF(kind, ptr, n) ((void)0)
#define MEM_RESIZE(kind, old, n) ((void)0)
#define MEM_CAP(kind, old_cap, old_used, cap, used) ((void)0)
#endif

/* Private typed credit transitions. The argument is a non-NULL local
   pointer (no side effects); each managed type keeps its own layout.
   Keep the counter update paired with the audit hook even in -O0 builds,
   without adding another call to the hot retain/release paths. Destruction
   and type-specific profiling are the caller's responsibility. */
#define ARC_RETAIN(object) do { \
    ++(object)->refcount; \
    s_arc_audit_retain((object), (object)->refcount); \
} while (0)
#define ARC_RELEASE_LAST(object) ( \
    --(object)->refcount, \
    s_arc_audit_release((object), (object)->refcount), \
    (object)->refcount == 0)

/* Experimental: an empty i64 array has no element-specific metadata. */
#ifdef SIRIUS_EMPTY_I64_SENTINEL
static inline bool s_i64_is_empty_sentinel(const S_Array_i64 *a) {
    if (a != &s_empty_i64) return false;
#ifdef SIRIUS_ARC_AUDIT
    S_ArcAuditNode *node = *s_arc_audit_find(a);
    if (!node || !node->immortal) s_arc_audit_fail("invalid empty i64 sentinel");
    s_arc_audit_check_immortal(node);
#endif
    return true;
}
static S_Array_i64 *s_i64_empty(void) {
#ifdef SIRIUS_ARC_AUDIT
    if (!s_arc_audit_capacity || !*s_arc_audit_find(&s_empty_i64))
        s_arc_audit_register(&s_empty_i64, offsetof(S_Array_i64, refcount), true);
    (void)s_i64_is_empty_sentinel(&s_empty_i64);
#endif
    return &s_empty_i64;
}
#endif
static S_Array_i64 *s_array_i64_allocate(size_t length, size_t capacity, const int64_t *values) {
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    if (!capacity) return s_i64_empty();
#endif
    if (capacity > (SIZE_MAX - sizeof(S_Array_i64)) / sizeof(int64_t)) s_panic("array too large");
    OWN(s_ownership.alloc_calls++; s_ownership.i64_new++);
    S_Array_i64 *a = malloc(sizeof(*a) + capacity * sizeof(int64_t));
    if (!a) s_panic("out of memory");
    a->refcount = 1;
    s_arc_audit_new(a, offsetof(S_Array_i64, refcount));
    a->length = length; a->capacity = capacity;
    MEM_ALLOC(i64_array, sizeof(*a) + capacity * sizeof(int64_t));
    MEM_CAP(i64_array, 0, 0, capacity * sizeof(int64_t), length * sizeof(int64_t));
    if (length && values) memcpy(a->data, values, length * sizeof(int64_t));
    return a;
}
S_Array_i64 *s_array_i64_make(size_t n, const int64_t *values) {
    return s_array_i64_allocate(n, n, values);
}
/* Signed source capacity: validate before narrowing to size_t. */
static size_t s_array_checked_capacity(int64_t capacity, size_t width, size_t overhead) {
    if (capacity < 0) s_panic("negative array capacity");
    if (!width || (uint64_t)capacity > (SIZE_MAX - overhead) / width) s_panic("array too large");
    return (size_t)capacity;
}
S_Array_i64 *s_array_i64_with_capacity(int64_t capacity) {
    size_t n = s_array_checked_capacity(capacity, sizeof(int64_t), sizeof(S_Array_i64));
    return s_array_i64_allocate(0, n, NULL);
}
/* Shape validation precedes allocation and element evaluation. In particular,
   broadcasting length 1 against length 0 produces length 0. */
size_t s_array_i64_broadcast_length(size_t a, size_t b) {
    if (a == b || b == 1) return a;
    if (a == 1) return b;
    s_panic("array shape mismatch");
}
static inline int64_t s_i64_bits(uint64_t bits) {
    int64_t value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}
static inline int64_t s_i64_add_cell(int64_t a, int64_t b) {
    return s_i64_bits((uint64_t)a + (uint64_t)b);
}
static inline int64_t s_i64_sub_cell(int64_t a, int64_t b) {
    return s_i64_bits((uint64_t)a - (uint64_t)b);
}
static inline int64_t s_i64_mul_cell(int64_t a, int64_t b) {
    return s_i64_bits((uint64_t)a * (uint64_t)b);
}
static inline void s_i64_check_divisor(int64_t a, int64_t b) {
    if (b == 0) s_panic("division by zero");
    if (a == INT64_MIN && b == -1) s_panic("integer overflow");
}
static inline int64_t s_i64_div_cell(int64_t a, int64_t b) {
    s_i64_check_divisor(a, b);
    return a / b;
}
static inline int64_t s_i64_rem_cell(int64_t a, int64_t b) {
    s_i64_check_divisor(a, b);
    return a % b;
}
/* Select the broadcast case once, not once per element. The result is a
   fresh allocation; input arrays may alias each other. No mutable view or
   ownership credit escapes from an input. Empty results evaluate no cells. */
/* Both physical array ABIs use this rank-one traversal. Callers establish
   the result length before touching input cells or allocating output. */
#define ARRAY_BINARY_CELLS(cell, dst, left, right) do { \
    if (!a || (a->length == 1 && n != 1)) { \
        if (a) lhs = (left)[0]; \
        for (size_t i = 0; i < n; ++i) (dst)[i] = cell(lhs, (right)[i]); \
    } else if (!b || (b->length == 1 && n != 1)) { \
        if (b) rhs = (right)[0]; \
        for (size_t i = 0; i < n; ++i) (dst)[i] = cell((left)[i], rhs); \
    } else { \
        for (size_t i = 0; i < n; ++i) (dst)[i] = cell((left)[i], (right)[i]); \
    } \
} while (0)

#define ARRAY_BINARY_LENGTH(a, b) \
    s_array_i64_broadcast_length((a) ? (a)->length : 1, (b) ? (b)->length : 1)
#define I64_BINARY_KERNEL(op) \
S_Array_i64 *s_array_i64_##op(const S_Array_i64 *a, int64_t lhs, \
                             const S_Array_i64 *b, int64_t rhs) { \
    if (!a && !b) s_panic("array arithmetic requires an array"); \
    size_t n = ARRAY_BINARY_LENGTH(a, b); \
    S_Array_i64 *out = s_array_i64_make(n, NULL); \
    if (n) ARRAY_BINARY_CELLS(s_i64_##op##_cell, out->data, a->data, b->data); \
    return out; \
}
I64_BINARY_KERNEL(add)
I64_BINARY_KERNEL(sub)
I64_BINARY_KERNEL(mul)
I64_BINARY_KERNEL(div)
I64_BINARY_KERNEL(rem)
#undef I64_BINARY_KERNEL

S_Array_i64 *s_array_i64_retain(S_Array_i64 *a) {
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    if (s_i64_is_empty_sentinel(a)) return a;
#endif
    if (a) { OWN(s_ownership.i64_retain++); ARC_RETAIN(a); }
    return a;
}
void s_array_i64_release(S_Array_i64 *a) {
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    if (s_i64_is_empty_sentinel(a)) return;
#endif
    if (a) {
        OWN(s_ownership.i64_release++);
        if (ARC_RELEASE_LAST(a)) {
            OWN(s_ownership.i64_free++);
            MEM_CAP(i64_array, a->capacity * sizeof(int64_t), a->length * sizeof(int64_t), 0, 0);
            MEM_FREE(i64_array, sizeof(*a) + a->capacity * sizeof(int64_t));
            free(a);
        }
    }
}
S_Optional_i64 s_array_i64_get(const S_Array_i64 *a, int64_t i) {
    if (!a || i < 0 || (uint64_t)i >= a->length) return (S_Optional_i64){false, 0};
    return (S_Optional_i64){true, a->data[i]};
}
int64_t s_array_i64_get_checked(const S_Array_i64 *a, int64_t i) {
    S_Optional_i64 result = s_array_i64_get(a, i);
    if (!result.has_value) s_panic("index out of bounds");
    return result.value;
}
void s_array_i64_set(S_Array_i64 **a, int64_t i, int64_t value) {
    if (!*a || i < 0 || (uint64_t)i >= (*a)->length) s_panic("index out of bounds");
    if ((*a)->refcount != 1) {
        OWN(s_ownership.i64_clone++; s_ownership.i64_copied += (*a)->length);
        S_Array_i64 *replacement = s_array_i64_make((*a)->length, (*a)->data);
        s_array_i64_release(*a);
        *a = replacement;
    }
    (*a)->data[i] = value;
}
S_Array_i64 *s_array_i64_append_take(S_Array_i64 *a, int64_t value) {
    if (!a || a->length == SIZE_MAX) s_panic("array too large");
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    if (s_i64_is_empty_sentinel(a)) return s_array_i64_make(1, &value);
#endif
    size_t n = a->length + 1;
    if (n > (SIZE_MAX - sizeof(*a)) / sizeof(int64_t)) s_panic("array too large");
    if (a->refcount != 1) {
        OWN(s_ownership.i64_clone++; s_ownership.i64_copied += a->length);
        S_Array_i64 *copy = s_array_i64_make(n, NULL);
        memcpy(copy->data, a->data, a->length * sizeof(int64_t));
        MEM_CAP(i64_array, n * sizeof(int64_t), n * sizeof(int64_t), n * sizeof(int64_t), a->length * sizeof(int64_t));
        copy->length = a->length;
        s_array_i64_release(a);
        a = copy;
    } else if (n > a->capacity) {
        size_t capacity = a->capacity ? a->capacity : 1;
        while (capacity < n && capacity <= (SIZE_MAX - sizeof(*a)) / sizeof(int64_t) / 2)
            capacity *= 2;
        if (capacity < n) capacity = n;
        uintptr_t previous = (uintptr_t)a;
#ifdef SIRIUS_MEMORY_PROFILE
        size_t old_capacity = a->capacity;
#endif
        OWN(s_ownership.realloc_calls++; s_ownership.i64_grow++);
        a = realloc(a, sizeof(*a) + capacity * sizeof(int64_t));
        if (!a) s_panic("out of memory");
        s_arc_audit_relocate(previous, a);
        MEM_RESIZE(i64_array, sizeof(*a) + old_capacity * sizeof(int64_t), sizeof(*a) + capacity * sizeof(int64_t));
        MEM_CAP(i64_array, old_capacity * sizeof(int64_t), a->length * sizeof(int64_t), capacity * sizeof(int64_t), a->length * sizeof(int64_t));
        a->capacity = capacity;
    }
    MEM_CAP(i64_array, a->capacity * sizeof(int64_t), a->length * sizeof(int64_t), a->capacity * sizeof(int64_t), n * sizeof(int64_t));
    a->data[a->length++] = value;
    return a;
}
int64_t s_array_i64_length_take(S_Array_i64 *a) {
    int64_t result = (int64_t)a->length;
    s_array_i64_release(a);
    return result;
}
int64_t s_array_i64_get_checked_take(S_Array_i64 *a, int64_t index) {
    int64_t value = s_array_i64_get_checked(a, index);
    s_array_i64_release(a);
    return value;
}
static inline char *s_string_init(S_String *s, size_t n) {
    s->refcount = 1;
    s->length = n;
    MEM_ALLOC(string, sizeof(*s) + n + 1);
    s_arc_audit_new(s, offsetof(S_String, refcount));
#ifdef SIRIUS_STATIC_STRINGS
    char *data = (char *)s + sizeof(*s);
    s->data = data;
    return data;
#else
    return s->data;
#endif
}
#ifdef SIRIUS_STATIC_STRINGS
void s_string_register_literals(const S_String *pool, size_t count) {
#ifdef SIRIUS_ARC_AUDIT
    if (!pool && count) s_arc_audit_fail("missing static string pool");
    for (size_t i = 0; i < count; ++i) s_string_register_static(&pool[i]);
#else
    (void)pool; (void)count;
#endif
}
static inline bool s_string_is_static(const S_String *s) {
    if (s->refcount != S_STRING_STATIC_RC) return false;
#ifdef SIRIUS_ARC_AUDIT
    s_arc_audit_static_use(s);
#endif
    return true;
}
#endif
S_String *s_string_from_utf8(const char *str) {
    return s_string_from_bytes(str, strlen(str));
}
S_String *s_string_retain(S_String *s) {
    if (s) {
#ifdef SIRIUS_STATIC_STRINGS
        if (s_string_is_static(s)) return s;
        if (s->refcount == S_STRING_STATIC_RC - 1) s_panic("string refcount overflow");
#endif
        OWN(s_ownership.string_retain++); ARC_RETAIN(s);
    }
    return s;
}
void s_string_release(S_String *s) {
    if (s) {
#ifdef SIRIUS_STATIC_STRINGS
        if (s_string_is_static(s)) return;
#endif
        OWN(s_ownership.string_release++);
        if (ARC_RELEASE_LAST(s)) {
            OWN(s_ownership.string_free++);
            MEM_FREE(string, sizeof(*s) + s->length + 1);
            free(s);
        }
    }
}
S_String *s_string_concat(const S_String *a, const S_String *b) {
    if (a->length > SIZE_MAX - b->length - sizeof(S_String) - 1) s_panic("string too large");
    size_t n = a->length + b->length;
    OWN(s_ownership.alloc_calls++; s_ownership.string_new++);
    S_String *s = malloc(sizeof(*s) + n + 1);
    if (!s) s_panic("out of memory");
    char *data = s_string_init(s, n);
    memcpy(data, a->data, a->length);
    memcpy(data + a->length, b->data, b->length);
    data[n] = '\0';
    return s;
}
S_String *s_string_concat_many(size_t count, const S_String *const *parts) {
    size_t total = 0;
    for (size_t i = 0; i < count; ++i) {
        if (parts[i]->length > SIZE_MAX - sizeof(S_String) - 1 - total)
            s_panic("string too large");
        total += parts[i]->length;
    }
    OWN(s_ownership.alloc_calls++; s_ownership.string_new++);
    S_String *out = malloc(sizeof(*out) + total + 1);
    if (!out) s_panic("out of memory");
    char *data = s_string_init(out, total);
    size_t offset = 0;
    for (size_t i = 0; i < count; ++i) {
        memcpy(data + offset, parts[i]->data, parts[i]->length);
        offset += parts[i]->length;
    }
    data[total] = '\0';
    return out;
}
S_String *s_string_concat_take(S_String *a, S_String *b) {
    S_String *result = s_string_concat(a, b);
    s_string_release(a);
    s_string_release(b);
    return result;
}
int s_string_compare_take(S_String *a, S_String *b) {
    int result = s_string_compare(a, b);
    s_string_release(a);
    s_string_release(b);
    return result;
}
int64_t s_string_length_take(S_String *s) {
    int64_t result = (int64_t)s_string_length(s);
    s_string_release(s);
    return result;
}
void s_print_string_take(S_String *s) {
    s_print_string(s);
    s_string_release(s);
}
void s_print_string(const S_String *s) { fwrite(s->data, 1, s->length, stdout); putchar('\n'); }
void s_print_i64(int64_t x) { printf("%" PRId64 "\n", x); }
/* Finite binary64 output uses enough significant digits for round-trip.
   Canonical nonfinite spellings do not expose NaN sign/payload. */
static int format_f64(char *buf, size_t size, double x) {
    if (isnan(x)) return snprintf(buf, size, "nan");
    if (isinf(x)) return snprintf(buf, size, signbit(x) ? "-inf" : "inf");
    return snprintf(buf, size, "%.17g", x);
}
void s_print_f64(double x) { char buf[64]; format_f64(buf, sizeof buf, x); puts(buf); }

double s_f64_from_bits(uint64_t bits) {
    _Static_assert(FLT_RADIX == 2 && DBL_MANT_DIG == 53 && DBL_MAX_EXP == 1024 && DBL_MIN_EXP == -1021 && sizeof(double) == sizeof(uint64_t), "binary64 required");
    double result;
    memcpy(&result, &bits, sizeof result);
    return result;
}
/* Round integers explicitly, including ties and INT64_MIN. */
double s_f64_from_i64(int64_t value) {
    uint64_t magnitude = (uint64_t)value;
    uint64_t sign = 0;
    if (value < 0) {
        sign = UINT64_C(1) << 63;
        magnitude = UINT64_C(0) - magnitude;
    }
    if (!magnitude) return 0.0;
    unsigned exponent = 0;
    for (uint64_t n = magnitude; n > 1; n >>= 1) ++exponent;
    uint64_t sig;
    if (exponent <= 52) {
        sig = magnitude << (52 - exponent);
    } else {
        unsigned shift = exponent - 52;
        sig = magnitude >> shift;
        uint64_t discarded = magnitude & ((UINT64_C(1) << shift) - 1);
        uint64_t half = UINT64_C(1) << (shift - 1);
        if (discarded > half || (discarded == half && (sig & 1))) ++sig;
    }
    /* Addition carries into the exponent if rounding reaches 2^53. */
    return s_f64_from_bits(sign | (((uint64_t)(exponent + 1023) << 52) + sig - (UINT64_C(1) << 52)));
}
int64_t s_i64_from_f64(double value) {
    /* Ordered comparisons reject NaN as well as both infinities. No
       out-of-range C floating-to-integer cast can be reached. */
    if (!(value >= -0x1p63 && value < 0x1p63)) s_panic("f64 to i64 out of range");
    return (int64_t)value;
}
void s_print_bool(bool x) { puts(x ? "true" : "false"); }
void s_eprint_string(const S_String *s) { fwrite(s->data, 1, s->length, stderr); fputc('\n', stderr); }
void s_eprint_string_take(S_String *s) { s_eprint_string(s); s_string_release(s); }
void s_eprint_i64(int64_t x) { fprintf(stderr, "%" PRId64 "\n", x); }
void s_eprint_f64(double x) { char buf[64]; format_f64(buf, sizeof buf, x); fprintf(stderr, "%s\n", buf); }
void s_eprint_bool(bool x) { fputs(x ? "true\n" : "false\n", stderr); }

/* Small, deterministic hash map used by the golden C examples. */
typedef struct { bool used; int64_t key; int64_t value; } S_DictEntry;
struct S_Dict_i64_i64 {
    size_t refcount;
    size_t count;
    size_t capacity;
    S_DictEntry *entries;
};
static uint64_t s_hash_i64(int64_t key) {
    uint64_t x = (uint64_t)key;
    x ^= x >> 30; x *= UINT64_C(0xbf58476d1ce4e5b9);
    x ^= x >> 27; x *= UINT64_C(0x94d049bb133111eb);
    return x ^ (x >> 31);
}
S_Dict_i64_i64 *s_dict_i64_i64_new(void) {
    S_Dict_i64_i64 *m = calloc(1, sizeof(*m));
    if (!m) s_panic("out of memory");
    MEM_ALLOC(map_header, sizeof(*m));
    m->capacity = 8;
    m->refcount = 1;
    s_arc_audit_new(m, offsetof(S_Dict_i64_i64, refcount));
    m->entries = calloc(m->capacity, sizeof(*m->entries));
    if (!m->entries) s_panic("out of memory");
    MEM_ALLOC(map_table, m->capacity * sizeof(*m->entries));
    MEM_CAP(map_table, 0, 0, m->capacity * sizeof(*m->entries), 0);
    return m;
}
S_Dict_i64_i64 *s_dict_i64_i64_retain(S_Dict_i64_i64 *m) { if (m) { ARC_RETAIN(m); } return m; }
void s_dict_i64_i64_release(S_Dict_i64_i64 *m) {
    if (m && ARC_RELEASE_LAST(m)) {
        MEM_CAP(map_table, m->capacity * sizeof(*m->entries), m->count * sizeof(*m->entries), 0, 0);
        MEM_FREE(map_table, m->capacity * sizeof(*m->entries));
        MEM_FREE(map_header, sizeof(*m));
        free(m->entries); free(m);
    }
}
static size_t s_map_slot(const S_Dict_i64_i64 *m, int64_t key) {
    size_t index = (size_t)s_hash_i64(key) & (m->capacity - 1);
    while (m->entries[index].used && m->entries[index].key != key)
        index = (index + 1) & (m->capacity - 1);
    return index;
}
static void s_map_put_raw(S_Dict_i64_i64 *m, int64_t key, int64_t value) {
    size_t index = s_map_slot(m, key);
    if (!m->entries[index].used) m->count++;
    m->entries[index].used = true;
    m->entries[index].key = key;
    m->entries[index].value = value;
}
static void s_map_grow(S_Dict_i64_i64 *m) {
    size_t old_capacity = m->capacity;
    if (old_capacity > SIZE_MAX / 2) s_panic("map too large");
    S_DictEntry *old_entries = m->entries;
#ifdef SIRIUS_MEMORY_PROFILE
    size_t old_count = m->count;
#endif
    m->capacity *= 2;
    m->count = 0;
    m->entries = calloc(m->capacity, sizeof(*m->entries));
    if (!m->entries) s_panic("out of memory");
    MEM_ALLOC(map_table, m->capacity * sizeof(*m->entries));
    for (size_t i = 0; i < old_capacity; i++) {
        S_DictEntry e = old_entries[i];
        if (e.used) s_map_put_raw(m, e.key, e.value);
    }
    MEM_FREE(map_table, old_capacity * sizeof(*m->entries));
    MEM_CAP(map_table, old_capacity * sizeof(*m->entries), old_count * sizeof(*m->entries), m->capacity * sizeof(*m->entries), m->count * sizeof(*m->entries));
    free(old_entries);
}
S_Dict_i64_i64 *s_dict_i64_i64_insert(S_Dict_i64_i64 *m, int64_t key, int64_t value) {
    if (!m) s_panic("invalid map");
    S_Dict_i64_i64 *result = m;
    if (m->refcount != 1) {
        /* Entries contain only scalars: preserve their table layout on CoW. */
        result = malloc(sizeof(*result));
        if (!result) s_panic("out of memory");
        MEM_ALLOC(map_header, sizeof(*result));
        *result = *m;
        result->refcount = 1;
        s_arc_audit_new(result, offsetof(S_Dict_i64_i64, refcount));
        if (m->capacity > SIZE_MAX / sizeof(*m->entries)) s_panic("map too large");
        result->entries = malloc(m->capacity * sizeof(*m->entries));
        if (!result->entries) s_panic("out of memory");
        MEM_ALLOC(map_table, m->capacity * sizeof(*m->entries));
        MEM_CAP(map_table, 0, 0, m->capacity * sizeof(*m->entries), m->count * sizeof(*m->entries));
        memcpy(result->entries, m->entries, m->capacity * sizeof(*m->entries));
        s_dict_i64_i64_release(m); /* consumes the variable's ownership */
    }
    size_t slot = s_map_slot(result, key);
    if (!result->entries[slot].used && result->count + 1 >= result->capacity - result->capacity / 4) {
        s_map_grow(result);
        slot = s_map_slot(result, key);
    }
    if (!result->entries[slot].used) {
        MEM_CAP(map_table, result->capacity * sizeof(*result->entries), result->count * sizeof(*result->entries), result->capacity * sizeof(*result->entries), (result->count + 1) * sizeof(*result->entries));
        result->count++;
    }
    result->entries[slot] = (S_DictEntry){true, key, value};
    return result;
}
S_Optional_i64 s_dict_i64_i64_get(const S_Dict_i64_i64 *m, int64_t key) {
    if (!m) return (S_Optional_i64){false, 0};
    size_t index = s_map_slot(m, key);
    if (m->entries[index].used) return (S_Optional_i64){true, m->entries[index].value};
    return (S_Optional_i64){false, 0};
}

/* Stable portable categories: 0=ok, 1=not found, 2=permission denied,
   3=not a directory, 4=is a directory, 5=invalid path, 6=other I/O. */
#ifdef _MSC_VER
#define S_FS_TLS __declspec(thread)
#else
#define S_FS_TLS _Thread_local
#endif
static S_FS_TLS int64_t s_fs_last_kind;
static S_FS_TLS int64_t s_fs_last_code;
int64_t s_filesystem_error_kind(void) { return s_fs_last_kind; }
int64_t s_filesystem_error_code(void) { return s_fs_last_code; }
static void s_fs_success(void) { s_fs_last_kind = 0; s_fs_last_code = 0; }
static void s_fs_errno(int code) {
    if (!code) code = EIO;
    s_fs_last_code = code;
    switch (code) {
        case ENOENT: s_fs_last_kind = 1; break;
        case EACCES: case EPERM: s_fs_last_kind = 2; break;
#ifdef ENOTDIR
        case ENOTDIR: s_fs_last_kind = 3; break;
#endif
#ifdef EISDIR
        case EISDIR: s_fs_last_kind = 4; break;
#endif
        case EINVAL: s_fs_last_kind = 5; break;
#ifdef ENAMETOOLONG
        case ENAMETOOLONG: s_fs_last_kind = 5; break;
#endif
        default: s_fs_last_kind = 6; break;
    }
}
#ifdef _WIN32
static void s_fs_win32(DWORD code) {
    s_fs_last_code = code ? (int64_t)code : ERROR_GEN_FAILURE;
    switch (code) {
        case ERROR_FILE_NOT_FOUND: case ERROR_PATH_NOT_FOUND: s_fs_last_kind = 1; break;
        case ERROR_ACCESS_DENIED: case ERROR_SHARING_VIOLATION: s_fs_last_kind = 2; break;
        case ERROR_DIRECTORY: s_fs_last_kind = 3; break;
        case ERROR_INVALID_NAME: case ERROR_BAD_PATHNAME: s_fs_last_kind = 5; break;
        default: s_fs_last_kind = 6; break;
    }
}
#endif

#ifdef _WIN32
static wchar_t *s_fs_wide(const S_String *path);
#endif
/* The Windows CRT uses wide paths for UTF-8 Sirius strings. MSVC warns about
   fopen/_wfopen; the secure variant is MSVC-specific, not portable C. */
static FILE *s_fs_open(const S_String *path, bool writing) {
#ifdef _WIN32
    wchar_t *wide = s_fs_wide(path);
    if (!wide) return NULL;
    FILE *file = NULL;
#ifdef _MSC_VER
    int status = _wfopen_s(&file, wide, writing ? L"wb" : L"rb");
    if (status) { errno = status; file = NULL; }
#else
    file = _wfopen(wide, writing ? L"wb" : L"rb");
#endif
    free(wide);
    return file;
#else
    if (memchr(path->data, 0, path->length)) { errno = EINVAL; return NULL; }
    return fopen(path->data, writing ? "wb" : "rb");
#endif
}

bool s_write_text(const S_String *path, const S_String *text) {
    FILE *f = s_fs_open(path, true);
    if (!f) { s_fs_errno(errno); return false; }
    errno = 0;
    size_t n = fwrite(text->data, 1, text->length, f);
    int write_error = n == text->length ? 0 : (errno ? errno : EIO);
    int closed = fclose(f);
    if (write_error || closed) { s_fs_errno(write_error ? write_error : errno); return false; }
    s_fs_success();
    return true;
}
S_Optional_string s_read_text(const S_String *path) {
    FILE *f = s_fs_open(path, false);
    if (!f) { s_fs_errno(errno); return (S_Optional_string){false, NULL}; }
    if (fseek(f, 0, SEEK_END)) {
        int code = errno; fclose(f); s_fs_errno(code);
        return (S_Optional_string){false, NULL};
    }
    long length = ftell(f);
    if (length < 0 || fseek(f, 0, SEEK_SET)) {
        int code = errno; fclose(f); s_fs_errno(code);
        return (S_Optional_string){false, NULL};
    }
    size_t n = (size_t)length;
    if (n > SIZE_MAX - sizeof(S_String) - 1) s_panic("file too large");
    OWN(s_ownership.alloc_calls++; s_ownership.string_new++);
    S_String *s = malloc(sizeof(*s) + n + 1);
    if (!s) s_panic("out of memory");
    char *data = s_string_init(s, n);
    errno = 0;
    size_t r = fread(data, 1, n, f);
    int read_error = r == n ? 0 : (errno ? errno : EIO);
    int closed = fclose(f);
    if (read_error || closed) {
        s_string_release(s);
        s_fs_errno(read_error ? read_error : errno);
        return (S_Optional_string){false, NULL};
    }
    data[n] = '\0';
    s_fs_success();
    return (S_Optional_string){true, s};
}

/* Generic homogeneous collection storage. Element buffers are allocated by
   malloc (adequately aligned for any C object), not as packed byte fields. */
#ifdef SIRIUS_EXPERIMENTAL_SOA
/* Each materialized primitive column has its own ARC credit and capacity.
   The group owns a pointer table; empty groups need no column buffers. */
typedef struct {
    size_t refcount, length, capacity, width;
    unsigned char *data;
} S_SoaBuffer;
#endif
/* Optional constructor-lineage attribution. The extra header word and
   diagnostic table are not part of ordinary builds. A clone inherits the
   source constructor site, even when it is produced in another function. */
#ifdef SIRIUS_ARRAY_SITE_PROFILE
#ifndef SIRIUS_MEMORY_PROFILE
#error SIRIUS_ARRAY_SITE_PROFILE requires SIRIUS_MEMORY_PROFILE
#endif
typedef struct {
    uint64_t births, clones, copied_elements, copied_bytes, empty_births, size_min, size_max;
    uint64_t live, peak, allocated, freed, resize_in, resize_out, allocs, resizes, frees;
    uint64_t reserved, used, at_peak, reserved_at_peak, used_at_peak;
    uint64_t max_length, max_capacity, first_grows;
} S_ArraySiteStats;
static S_ArraySiteStats *s_array_sites;
static size_t s_array_site_count, s_array_next_site;
static uint64_t s_array_site_peak;
static void s_array_site_report(void) {
    fprintf(stderr, "S_ARRAY_SITE_SUMMARY count=%zu peak=%" PRIu64 "\n", s_array_site_count, s_array_site_peak);
    for (size_t i = 0; i < s_array_site_count; ++i) {
        const S_ArraySiteStats *m = &s_array_sites[i];
        fprintf(stderr, "S_ARRAY_SITE %zu", i);
#define SITE_PRINT(field) fprintf(stderr, " " #field "=%" PRIu64, m->field);
        SITE_PRINT(births) SITE_PRINT(clones) SITE_PRINT(copied_elements) SITE_PRINT(copied_bytes)
        SITE_PRINT(empty_births) SITE_PRINT(size_min) SITE_PRINT(size_max)
        SITE_PRINT(live) SITE_PRINT(peak) SITE_PRINT(allocated) SITE_PRINT(freed)
        SITE_PRINT(resize_in) SITE_PRINT(resize_out) SITE_PRINT(allocs) SITE_PRINT(resizes) SITE_PRINT(frees)
        SITE_PRINT(reserved) SITE_PRINT(used) SITE_PRINT(at_peak) SITE_PRINT(reserved_at_peak) SITE_PRINT(used_at_peak)
        SITE_PRINT(max_length) SITE_PRINT(max_capacity) SITE_PRINT(first_grows)
#undef SITE_PRINT
        fputc('\n', stderr);
    }
    free(s_array_sites);
}
void s_array_profile_init(size_t count) {
    if (s_array_sites || !count || count > SIZE_MAX / sizeof(*s_array_sites)) s_panic("invalid array site profile initialization");
    s_array_sites = calloc(count, sizeof(*s_array_sites));
    if (!s_array_sites || atexit(s_array_site_report)) s_panic("cannot initialize array site profile");
    s_array_site_count = count;
}
static void s_array_site_select(size_t site) {
    if (!s_array_sites || site >= s_array_site_count || s_array_next_site) s_panic("invalid array site selection");
    s_array_next_site = site;
}
static S_ArraySiteStats *s_array_site(S_Array *a) { return &s_array_sites[a->profile_site]; }
static void s_array_site_birth(S_Array *a) {
    if (!s_array_sites) s_panic("missing array site profile initialization");
    a->profile_site = s_array_next_site;
    s_array_next_site = 0;
    S_ArraySiteStats *m = s_array_site(a);
    s_mem_add(&m->births, 1); s_mem_add(&m->empty_births, 1);
    if (!m->size_min || a->size < m->size_min) m->size_min = a->size;
    if (a->size > m->size_max) m->size_max = a->size;
}
/* Snapshot the simultaneous composition at the generic payload high-water
   mark, not a sum of independent per-site peaks. Called after the associated
   MEM_ALLOC/RESIZE and capacity changes, before another payload event. */
static void s_array_site_observe(S_Array *a) {
    S_ArraySiteStats *m = s_array_site(a);
    if (m->live > m->peak) m->peak = m->live;
    if (a->length > m->max_length) m->max_length = a->length;
    if (a->capacity > m->max_capacity) m->max_capacity = a->capacity;
    uint64_t live = s_mem[MEM_array_data].live;
    if (live > s_array_site_peak) {
        s_array_site_peak = live;
        for (size_t i = 0; i < s_array_site_count; ++i) {
            S_ArraySiteStats *v = &s_array_sites[i];
            v->at_peak = v->live; v->reserved_at_peak = v->reserved; v->used_at_peak = v->used;
        }
    }
}
static void s_array_site_initial(S_Array *a) {
    S_ArraySiteStats *m = s_array_site(a);
    size_t n = a->capacity * a->size;
    size_t bytes = a->data ? (a->capacity ? n : a->size) : 0;
    if (a->length) s_mem_sub(&m->empty_births, 1);
    if (a->data) { s_mem_add(&m->allocs, 1); s_mem_add(&m->allocated, bytes); }
    s_mem_add(&m->live, bytes); s_mem_add(&m->reserved, n); s_mem_add(&m->used, a->length * a->size);
    s_array_site_observe(a);
}
static void s_array_site_destroy(S_Array *a) {
    S_ArraySiteStats *m = s_array_site(a);
    size_t bytes = a->data ? (a->capacity ? a->capacity : 1) * a->size : 0;
    if (a->data) { s_mem_add(&m->frees, 1); s_mem_add(&m->freed, bytes); }
    s_mem_sub(&m->live, bytes); s_mem_sub(&m->reserved, a->capacity * a->size);
    s_mem_sub(&m->used, a->length * a->size);
}
static void s_array_site_resize(S_Array *a, size_t capacity, size_t old) {
    S_ArraySiteStats *m = s_array_site(a);
    size_t n = capacity * a->size;
    if (!a->capacity) s_mem_add(&m->first_grows, 1);
    s_mem_add(&m->resizes, 1); s_mem_add(&m->resize_in, n); s_mem_add(&m->resize_out, old);
    s_mem_sub(&m->live, old); s_mem_add(&m->live, n);
    s_mem_sub(&m->reserved, a->capacity * a->size); s_mem_add(&m->reserved, n);
}
static void s_array_site_append(S_Array *a) {
    s_mem_add(&s_array_site(a)->used, a->size);
    s_array_site_observe(a);
}
#define ARRAY_SITE(statement) do { statement; } while (0)
#else
#define ARRAY_SITE(statement) ((void)0)
#endif
#ifdef SIRIUS_ARC_AUDIT
static void s_array_arc_audit_scan(const void *object, S_ArcAuditVisit visit, void *context) {
    const S_Array *array = object;
    if (!array->audit_configured) s_arc_audit_fail("missing array edge scanner");
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (array->soa) {
        S_SoaBuffer *const *columns = array->data;
        if (array->audit_element || array->copy || array->drop)
            s_arc_audit_fail("unexpected managed SoA row");
        for (size_t j = 0; j < array->soa->count; ++j) {
            const S_SoaBuffer *column = columns[j];
            if (column) {
                /* Reconcile the edge, then independently check the shape. */
                visit(column, context);
                if (column->length != array->length || column->capacity < column->length ||
                    column->width != array->soa->fields[j].size || !column->data)
                    s_arc_audit_fail("invalid SoA column extent");
            } else if (array->length) s_arc_audit_fail("missing SoA column");
        }
        return;
    }
#endif
    if (array->audit_element)
        for (size_t i = 0; i < array->length; ++i)
            array->audit_element((const char *)array->data + i * array->size, visit, context);
}
void s_array_arc_audit_elements(S_Array *array, S_ArcAuditScan scan) {
    if (!array) s_arc_audit_fail("invalid array edge scanner");
    array->audit_element = scan;
    array->audit_configured = true;
}
static void s_arc_audit_string_cell(const void *cell, S_ArcAuditVisit visit, void *context) {
    visit(*(S_String *const *)cell, context);
}
#endif
static void *s_alloc(size_t count, size_t size) {
    if (size && count > SIZE_MAX / size) s_panic("allocation overflow");
    OWN(s_ownership.alloc_calls++);
    void *ptr = calloc(count ? count : 1, size ? size : 1);
    if (!ptr) s_panic("out of memory");
    return ptr;
}
static void s_elem_copy(S_CopyElem cb, void *dst, const void *src, size_t size) {
    if (cb) cb(dst, src);
    else memcpy(dst, src, size);
}
/* Most array elements fit on the stack. Preserve a temporary copy before
   reallocating, replacing, or dropping storage that may alias the RHS. */
typedef union { max_align_t align; unsigned char bytes[128]; } S_ElementTemp;
static void *s_elem_temp(S_ElementTemp *temp, size_t size) {
#ifdef SIRIUS_MEMORY_PROFILE
    if (size <= sizeof(temp->bytes)) return temp->bytes;
    void *ptr = s_alloc(1, size);
    MEM_ALLOC(element_temp, size);
    return ptr;
#else
    return size <= sizeof(temp->bytes) ? temp->bytes : s_alloc(1, size);
#endif
}
static void s_elem_temp_free(S_ElementTemp *temp, void *ptr) {
    if (ptr != temp->bytes) free(ptr);
}
#define ELEM_TEMP_FREE(temp, ptr, size) do { \
    MEM_FREE_IF(element_temp, (ptr) != (temp)->bytes, (size)); \
    s_elem_temp_free((temp), (ptr)); \
} while (0)
S_Array *s_array_new(size_t size, S_CopyElem copy, S_DropElem drop) {
    if (!size) s_panic("zero-sized array element");
    OWN(s_ownership.array_new++);
    S_Array *a = s_alloc(1, sizeof(*a));
    MEM_ALLOC(array_header, sizeof(*a));
    a->refcount = 1; s_arc_audit_new(a, offsetof(S_Array, refcount)); a->size = size; a->copy = copy; a->drop = drop;
    ARRAY_SITE(s_array_site_birth(a));
#ifdef SIRIUS_ARC_AUDIT
    a->audit_configured = !copy && !drop;
    s_arc_audit_watch(a, s_array_arc_audit_scan);
#endif
    return a;
}
static S_Array *s_array_allocate_storage(size_t length, size_t capacity, size_t size, S_CopyElem copy, S_DropElem drop) {
    S_Array *a = s_array_new(size, copy, drop);
    a->capacity = capacity; a->length = length;
#ifdef SIRIUS_LAZY_EMPTY_ARRAY_DATA
    /* The typed header still carries callbacks; zero capacity needs no data. */
    if (!capacity) return a;
#endif
    a->data = s_alloc(capacity, size);
    MEM_ALLOC(array_data, (capacity ? capacity : 1) * size);
    MEM_CAP(array_data, 0, 0, capacity * size, length * size);
    ARRAY_SITE(s_array_site_initial(a));
    return a;
}
static S_Array *s_array_make_storage(size_t n, size_t size, S_CopyElem copy, S_DropElem drop) {
    return s_array_allocate_storage(n, n, size, copy, drop);
}
S_Array *s_array_with_capacity(int64_t capacity, size_t size, S_CopyElem copy, S_DropElem drop) {
    size_t n = s_array_checked_capacity(capacity, size, 0);
    return s_array_allocate_storage(0, n, size, copy, drop);
}
/* Float arrays use the ordinary generic, trivial-cell ABI. No separate
   reference count, callbacks or physical array representation is needed. */
#if defined(__FAST_MATH__) || (defined(__FINITE_MATH_ONLY__) && __FINITE_MATH_ONLY__)
#error Sirius f64 requires strict floating-point semantics
#endif
_Static_assert(FLT_EVAL_METHOD == 0, "Sirius requires binary64 evaluation");
const void *s_array_trivial_data(const S_Array *a, size_t size) {
    if (!a) return NULL;
    if (a->size != size || a->copy || a->drop) s_panic("invalid trivial array storage");
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) s_panic("invalid trivial array storage");
#endif
    return a->data;
}
const double *s_array_f64_data(const S_Array *a) {
    return s_array_trivial_data(a, sizeof(double));
}
/* Writable span only for a unique owned ordinary trivial-cell array. */
double *s_array_f64_unique_data(S_Array *a) {
    if (!s_array_is_unique(a)) s_panic("non-unique f64 array storage");
    (void)s_array_f64_data(a);
    return a->data;
}
S_Array *s_array_trivial_make(size_t n, size_t size, void **cells) {
    S_Array *out = s_array_make_storage(n, size, NULL, NULL);
    *cells = out->data;
    return out;
}
S_Array *s_array_f64_make(size_t n, double **cells) {
    S_Array *out = s_array_make_storage(n, sizeof(double), NULL, NULL);
    *cells = out->data;
    return out;
}
static inline double s_f64_add_cell(double a, double b) { return a + b; }
static inline double s_f64_sub_cell(double a, double b) { return a - b; }
static inline double s_f64_mul_cell(double a, double b) { return a * b; }
static inline double s_f64_div_cell(double a, double b) { return a / b; }
#define F64_BINARY_KERNEL(op) \
S_Array *s_array_f64_##op(const S_Array *a, double lhs, const S_Array *b, double rhs) { \
    if (!a && !b) s_panic("array arithmetic requires an array"); \
    size_t n = ARRAY_BINARY_LENGTH(a, b); \
    const double *left = s_array_f64_data(a), *right = s_array_f64_data(b); \
    S_Array *out = s_array_make_storage(n, sizeof(double), NULL, NULL); \
    double *dst = out->data; \
    if (n) ARRAY_BINARY_CELLS(s_f64_##op##_cell, dst, left, right); \
    return out; \
}
F64_BINARY_KERNEL(add)
F64_BINARY_KERNEL(sub)
F64_BINARY_KERNEL(mul)
F64_BINARY_KERNEL(div)
#undef F64_BINARY_KERNEL
#undef ARRAY_BINARY_LENGTH
#undef ARRAY_BINARY_CELLS
S_Array *s_array_f64_neg(const S_Array *a) {
    if (!a) s_panic("array negation requires an array");
    const double *src = s_array_f64_data(a);
    S_Array *out = s_array_make_storage(a->length, sizeof(double), NULL, NULL);
    double *dst = out->data;
    for (size_t i = 0; i < a->length; ++i) dst[i] = -src[i];
    return out;
}
S_Array *s_array_make_take(size_t n, const void *values, size_t size, S_CopyElem copy, S_DropElem drop) {
    S_Array *a = s_array_make_storage(n, size, copy, drop);
    /* The input already owns one credit per element. Keep callbacks for
       subsequent CoW and destruction, but transfer the initial bytes. */
    if (n) memcpy(a->data, values, n * size);
    return a;
}
S_Array *s_array_make(size_t n, const void *values, size_t size, S_CopyElem copy, S_DropElem drop) {
    if (!copy) return s_array_make_take(n, values, size, copy, drop);
    S_Array *a = s_array_make_storage(n, size, copy, drop);
    for (size_t i=0; i<n; i++)
        s_elem_copy(copy, (char*)a->data+i*size, (const char*)values+i*size, size);
    return a;
}
#ifdef SIRIUS_EXPERIMENTAL_SOA
/* a->size is the sum of column widths, not sizeof(record). The
   group's data points to a table of independently counted buffers. */
static S_SoaBuffer *s_soa_buffer_new(size_t length, size_t capacity, size_t width) {
    S_SoaBuffer *b = s_alloc(1, sizeof(*b));
    MEM_ALLOC(soa_header, sizeof(*b));
    OWN(s_ownership.soa_new++);
    b->refcount = 1; b->length = length; b->capacity = capacity; b->width = width;
    s_arc_audit_new(b, offsetof(S_SoaBuffer, refcount));
    b->data = s_alloc(capacity, width);
    MEM_ALLOC(soa_data, capacity * width);
    MEM_CAP(soa_data, 0, 0, capacity * width, length * width);
    return b;
}
static S_SoaBuffer *s_soa_buffer_retain(S_SoaBuffer *b) {
    if (b) { OWN(s_ownership.soa_retain++); ARC_RETAIN(b); }
    return b;
}
static void s_soa_buffer_release(S_SoaBuffer *b) {
    if (!b) return;
    OWN(s_ownership.soa_release++);
    if (ARC_RELEASE_LAST(b)) {
        OWN(s_ownership.soa_free++);
        MEM_CAP(soa_data, b->capacity * b->width, b->length * b->width, 0, 0);
        MEM_FREE(soa_data, b->capacity * b->width);
        MEM_FREE(soa_header, sizeof(*b));
        free(b->data); free(b);
    }
}
static size_t s_soa_capacity(size_t capacity, size_t need, size_t width) {
    if (need > capacity) {
        if (!capacity) capacity = 4;
        while (capacity < need) {
            if (capacity > SIZE_MAX / 2) s_panic("array too large");
            capacity *= 2;
        }
    }
    if (capacity > SIZE_MAX / width) s_panic("array too large");
    return capacity;
}
/* The group must be unique. Clone only the requested column, allocating
   enough space for an imminent append instead of cloning then resizing. */
static S_SoaBuffer *s_soa_prepare_column(S_Array *a, size_t j, size_t need) {
    S_SoaBuffer **slot = &((S_SoaBuffer **)a->data)[j];
    S_SoaBuffer *b = *slot;
    size_t width = a->soa->fields[j].size;
    if (!b || b->refcount != 1) {
        size_t capacity = s_soa_capacity(a->length, need, width);
        S_SoaBuffer *next = s_soa_buffer_new(a->length, capacity, width);
        if (b) {
            memcpy(next->data, b->data, a->length * width);
            OWN(s_ownership.soa_clone++; s_ownership.soa_copied += a->length;
                s_ownership.soa_copied_bytes += a->length * width);
            s_soa_buffer_release(b);
        }
        *slot = next;
        return next;
    }
    if (need > b->capacity) {
        size_t capacity = s_soa_capacity(b->capacity, need, width);
        void *data = realloc(b->data, capacity * width);
        if (!data) s_panic("out of memory");
        OWN(s_ownership.realloc_calls++; s_ownership.soa_grow++);
        MEM_RESIZE(soa_data, b->capacity * width, capacity * width);
        MEM_CAP(soa_data, b->capacity * width, b->length * width,
                capacity * width, b->length * width);
        b->data = data; b->capacity = capacity;
    }
    return b;
}
static S_Array *s_soa_group_new(size_t n, size_t width, const S_SoaLayout *layout) {
    S_Array *a = s_array_new(width, NULL, NULL);
    a->soa = layout; a->length = n;
    a->data = s_alloc(layout->count, sizeof(S_SoaBuffer *));
    MEM_ALLOC(soa_header, layout->count * sizeof(S_SoaBuffer *));
    /* Site profiling still attributes generic header births, not columns. */
    ARRAY_SITE(if (n) s_mem_sub(&s_array_site(a)->empty_births, 1));
    ARRAY_SITE(s_array_site_observe(a));
    return a;
}
/* i == length denotes append. No row or scalar input may alias a column. */
static void s_soa_write(S_Array *a, size_t i, const void *row) {
    bool append = i == a->length;
    size_t need = a->length + append;
    for (size_t j = 0; j < a->soa->count; ++j) {
        S_SoaField f = a->soa->fields[j];
        S_SoaBuffer *b = s_soa_prepare_column(a, j, need);
        memcpy(b->data + i * f.size, (const char *)row + f.offset, f.size);
        if (append) {
            MEM_CAP(soa_data, b->capacity * f.size, b->length * f.size,
                    b->capacity * f.size, need * f.size);
            b->length = need;
        }
    }
    if (append) { a->length = need; ARRAY_SITE(s_array_site_observe(a)); }
}
S_Array *s_array_make_soa(size_t n, const void *rows, const S_SoaLayout *layout) {
    size_t width = 0, end = 0;
    if (!layout || !layout->count || !layout->fields || (n && !rows)) s_panic("invalid SoA layout");
    for (size_t j = 0; j < layout->count; ++j) {
        S_SoaField f = layout->fields[j];
        if (!f.size || f.offset < end || f.offset > layout->row_size ||
            f.size > layout->row_size - f.offset) s_panic("invalid SoA field");
        end = f.offset + f.size;
        width += f.size;
    }
    if (n > SIZE_MAX / layout->row_size) s_panic("array too large");
    S_Array *a = s_soa_group_new(n, width, layout);
    S_SoaBuffer **columns = a->data;
    for (size_t j = 0; n && j < layout->count; ++j) {
        S_SoaField f = layout->fields[j];
        S_SoaBuffer *b = columns[j] = s_soa_buffer_new(n, n, f.size);
        for (size_t i = 0; i < n; ++i)
            memcpy(b->data + i * f.size, (const char *)rows + i * layout->row_size + f.offset, f.size);
    }
    return a;
}
S_Array *s_array_soa_with_capacity(int64_t capacity, const S_SoaLayout *layout) {
    if (!layout) s_panic("invalid SoA layout");
    size_t n = s_array_checked_capacity(capacity, layout->row_size, 0);
    S_Array *a = s_array_make_soa(0, NULL, layout);
    S_SoaBuffer **columns = a->data;
    for (size_t j = 0; n && j < layout->count; ++j)
        columns[j] = s_soa_buffer_new(0, n, layout->fields[j].size);
    return a;
}
bool s_array_read_soa(const S_Array *a, int64_t i, void *out) {
    if (!a || i < 0 || (uint64_t)i >= a->length) return false;
    if (!a->soa) s_panic("expected SoA array");
    S_SoaBuffer *const *columns = a->data;
    for (size_t j = 0; j < a->soa->count; ++j) {
        S_SoaField f = a->soa->fields[j];
        memcpy((char *)out + f.offset, columns[j]->data + (size_t)i * f.size, f.size);
    }
    return true;
}
bool s_array_read_soa_field(const S_Array *a, int64_t i, size_t field, size_t width, void *out) {
    if (!a || i < 0 || (uint64_t)i >= a->length) return false;
    S_SoaColumn column = s_array_soa_field(a, field, width);
    memcpy(out, column.data + (size_t)i * width, width);
    return true;
}
/* MIR supplies the canonical field index. Validate the target-C width too. */
static void s_soa_check_field(const S_Array *a, size_t field, size_t width) {
    if (!a || !a->soa) s_panic("expected SoA array");
    if (field >= a->soa->count || width != a->soa->fields[field].size)
        s_panic("invalid SoA column");
}
S_SoaColumn s_array_soa_field(const S_Array *a, size_t field, size_t width) {
    if (!a) return (S_SoaColumn){NULL, 0};
    s_soa_check_field(a, field, width);
    if (!a->length) return (S_SoaColumn){NULL, 0};
    S_SoaBuffer *const *columns = a->data;
    return (S_SoaColumn){columns[field]->data, a->length};
}
static S_Array *s_soa_clone(const S_Array *a) {
    S_Array *result = s_soa_group_new(a->length, a->size, a->soa);
    S_SoaBuffer **columns = result->data;
    S_SoaBuffer *const *source = a->data;
    for (size_t j = 0; j < a->soa->count; ++j)
        columns[j] = s_soa_buffer_retain(source[j]);
    return result;
}
static void s_soa_destroy(S_Array *a) {
    S_SoaBuffer **columns = a->data;
    for (size_t j = 0; j < a->soa->count; ++j) s_soa_buffer_release(columns[j]);
    MEM_FREE(soa_header, a->soa->count * sizeof(*columns));
    MEM_FREE(array_header, sizeof(*a));
    free(columns); free(a);
}
#endif
S_Array *s_array_retain(S_Array *a) { if (a) { OWN(s_ownership.array_retain++); ARC_RETAIN(a); } return a; }
static void s_array_destroy(S_Array *a, const void *moved) {
    OWN(s_ownership.array_free++);
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) { s_soa_destroy(a); return; }
#endif
    if (a->drop) for (size_t i=0; i<a->length; i++) {
        void *item = (char*)a->data+i*a->size;
        if (item != moved) a->drop(item);
    }
    MEM_CAP(array_data, a->capacity * a->size, a->length * a->size, 0, 0);
    MEM_FREE_IF(array_data, a->data, (a->capacity ? a->capacity : 1) * a->size);
    MEM_FREE(array_header, sizeof(*a));
    ARRAY_SITE(s_array_site_destroy(a));
    free(a->data); free(a);
}
/* moved is NULL for a normal release, or the address of the one value
   transferred out of unique storage. Count the receiver credit exactly once. */
static inline void s_array_release_except(S_Array *a, const void *moved) {
    if (!a) return;
    OWN(s_ownership.array_release++);
    if (ARC_RELEASE_LAST(a)) s_array_destroy(a, moved);
}
void s_array_release(S_Array *a) { s_array_release_except(a, NULL); }
bool s_array_is_unique(const S_Array *owned) { return owned && owned->refcount == 1; }
void s_array_release_moved(S_Array *owned) {
    if (!s_array_is_unique(owned)) s_panic("release of non-unique moved array");
    owned->drop = NULL;
    s_array_release(owned);
}
size_t s_array_length(const S_Array *a) { return a ? a->length : 0; }
const void *s_array_at(const S_Array *a, int64_t i) {
    if (!a || i < 0 || (uint64_t)i >= a->length) return NULL;
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) s_panic("SoA array has no addressable row");
#endif
    return (const char*)a->data+(size_t)i*a->size;
}
bool s_array_get_take(S_Array *owned, int64_t i, void *out) {
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (owned && owned->soa) {
        bool present = s_array_read_soa(owned, i, out);
        s_array_release(owned);
        return present;
    }
#endif
    const void *item = s_array_at(owned, i);
    if (!item) { s_array_release(owned); return false; }
    if (owned->refcount == 1) {
        memcpy(out, item, owned->size);
        /* Final credit: destroy the buffer without dropping the moved value. */
        s_array_release_except(owned, item);
    } else {
        s_elem_copy(owned->copy, out, item, owned->size);
        s_array_release(owned);
    }
    return true;
}
static void s_array_unique(S_Array **owned) {
    S_Array *a = *owned;
    if (!a) s_panic("null array");
    if (a->refcount == 1) return;
    OWN(s_ownership.array_clone++);
    ARRAY_SITE(s_array_site_select(a->profile_site));
    S_Array *new_array;
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (a->soa) new_array = s_soa_clone(a);
    else
#endif
    {
        new_array = s_array_make(a->length, a->data, a->size, a->copy, a->drop);
        OWN(s_ownership.array_copied += a->length);
        ARRAY_SITE(s_mem_add(&s_array_site(new_array)->copied_elements, a->length));
        ARRAY_SITE(s_mem_add(&s_array_site(new_array)->copied_bytes, a->length * a->size));
    }
    ARRAY_SITE(s_mem_add(&s_array_site(new_array)->clones, 1));
#ifdef SIRIUS_ARC_AUDIT
    new_array->audit_element = a->audit_element;
    new_array->audit_configured = a->audit_configured;
#endif
    s_array_release(a); *owned = new_array;
}
#ifdef SIRIUS_EXPERIMENTAL_SOA
/* The scalar RHS is an independent cell. Check the index before cloning;
   acquire the writable address only after CoW, never retain a stale span. */
void s_array_set_soa_field(S_Array **owned, int64_t i, size_t field, size_t width, const void *value) {
    s_soa_check_field(*owned, field, width);
    size_t index = s_soa_column_index((S_SoaColumn){NULL, (*owned)->length}, i);
    s_array_unique(owned);
    S_Array *a = *owned;
    S_SoaBuffer *b = s_soa_prepare_column(a, field, a->length);
    memcpy(b->data + index * width, value, width);
}
#endif
static void s_array_reserve(S_Array *a, size_t need) {
    if (need <= a->capacity) return;
    size_t capacity = a->capacity ? a->capacity : 4;
    while (capacity < need) {
        if (capacity > SIZE_MAX/2) s_panic("array too large");
        capacity *= 2;
    }
    if (capacity > SIZE_MAX / a->size) s_panic("array too large");
    OWN(s_ownership.realloc_calls++; s_ownership.array_grow++);
#ifdef SIRIUS_MEMORY_PROFILE
    size_t old_bytes = a->data ? (a->capacity ? a->capacity : 1) * a->size : 0;
#endif
    void *data = realloc(a->data, capacity * a->size);
    if (!data) s_panic("out of memory");
    MEM_RESIZE(array_data, old_bytes, capacity * a->size);
    MEM_CAP(array_data, a->capacity * a->size, a->length * a->size, capacity * a->size, a->length * a->size);
    ARRAY_SITE(s_array_site_resize(a, capacity, old_bytes));
    a->data = data; a->capacity = capacity;
    ARRAY_SITE(s_array_site_observe(a));
}
S_Array *s_array_append(S_Array *owned, const void *item) {
#ifdef SIRIUS_EXPERIMENTAL_SOA
    /* Trivial rows are independent values; no interior row pointer exists. */
    if (owned && owned->soa) return s_array_append_item_take(owned, item);
#endif
    s_array_unique(&owned);
    if (owned->length == SIZE_MAX) s_panic("array too large");
    /* Preserve an item borrowed from this same array across reallocation. */
    S_ElementTemp temp = {0};
    void *saved = s_elem_temp(&temp, owned->size);
    s_elem_copy(owned->copy, saved, item, owned->size);
    s_array_reserve(owned, owned->length+1);
    memcpy((char*)owned->data+owned->length*owned->size, saved, owned->size);
    ELEM_TEMP_FREE(&temp, saved, owned->size); /* ownership moved into the array */
    MEM_CAP(array_data, owned->capacity * owned->size, owned->length * owned->size, owned->capacity * owned->size, (owned->length + 1) * owned->size);
    owned->length++;
    ARRAY_SITE(s_array_site_append(owned));
    return owned;
}
/* The item is an independent owned slot, never a pointer into array data.
   Transfer its bytes without invoking the copy callback. */
S_Array *s_array_append_item_take(S_Array *owned, const void *item) {
    s_array_unique(&owned);
    if (owned->length == SIZE_MAX) s_panic("array too large");
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (owned->soa) { s_soa_write(owned, owned->length, item); return owned; }
#endif
    s_array_reserve(owned, owned->length+1);
    memcpy((char*)owned->data+owned->length*owned->size, item, owned->size);
    MEM_CAP(array_data, owned->capacity * owned->size, owned->length * owned->size, owned->capacity * owned->size, (owned->length + 1) * owned->size);
    owned->length++;
    ARRAY_SITE(s_array_site_append(owned));
    return owned;
}
void s_array_set(S_Array **owned, int64_t idx, const void *item) {
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (*owned && (*owned)->soa) { s_array_set_item_take(owned, idx, item); return; }
#endif
    if (!s_array_at(*owned, idx)) s_panic("index out of bounds");
    /* The RHS may point into the array itself. Copy it before CoW or dropping. */
    S_Array *a = *owned;
    S_ElementTemp temp = {0};
    void *saved = s_elem_temp(&temp, a->size);
    s_elem_copy(a->copy, saved, item, a->size);
    s_array_unique(owned);
    a = *owned;
    void *place = (char*)a->data+(size_t)idx*a->size;
    if (a->drop) a->drop(place);
    memcpy(place, saved, a->size); /* transfer saved's ownership */
    ELEM_TEMP_FREE(&temp, saved, a->size);
}

/* The item is an independent owned cell, not a pointer into array data. */
void s_array_set_item_take(S_Array **owned, int64_t idx, const void *item) {
#ifdef SIRIUS_EXPERIMENTAL_SOA
    if (*owned && (*owned)->soa) {
        if (idx < 0 || (uint64_t)idx >= (*owned)->length) s_panic("index out of bounds");
        s_array_unique(owned);
        s_soa_write(*owned, (size_t)idx, item);
        return;
    }
#endif
    if (!s_array_at(*owned, idx)) s_panic("index out of bounds");
    s_array_unique(owned);
    S_Array *a = *owned;
    void *place = (char*)a->data+(size_t)idx*a->size;
    if (a->drop) a->drop(place);
    memcpy(place, item, a->size);
}

#ifdef SIRIUS_ARRAY_SITE_PROFILE
/* Wrapper arguments are evaluated before selecting the next constructor;
   nested callback activity cannot accidentally inherit the pending site. */
S_Array *s_array_profile_new(size_t site, size_t size, S_CopyElem copy, S_DropElem drop) {
    s_array_site_select(site); return s_array_new(size, copy, drop);
}
S_Array *s_array_profile_with_capacity(size_t site, int64_t capacity, size_t size, S_CopyElem copy, S_DropElem drop) {
    s_array_site_select(site); return s_array_with_capacity(capacity, size, copy, drop);
}
S_Array *s_array_profile_make(size_t site, size_t n, const void *values, size_t size, S_CopyElem copy, S_DropElem drop) {
    s_array_site_select(site); return s_array_make(n, values, size, copy, drop);
}
S_Array *s_array_profile_make_take(size_t site, size_t n, const void *values, size_t size, S_CopyElem copy, S_DropElem drop) {
    s_array_site_select(site); return s_array_make_take(n, values, size, copy, drop);
}
#endif

/* Optional counters for profiling dictionaries in compiled Sirius programs.
   Enabled only in dedicated profiling builds; no production overhead. */
#ifdef S_DICT_PROFILE
static struct {
    size_t creations, empty_releases, inserts, overwrites, gets, misses, clones, cloned_entries;
    size_t grows, slot_calls, occupied_probes, equality_checks;
    size_t size_le5, size_le11, size_gt11;
} s_dict_profile;
static void s_dict_profile_report(void) {
    fprintf(stderr, "S_DICT_PROFILE new=%zu empty_release=%zu insert=%zu overwrite=%zu get=%zu miss=%zu "
        "clone=%zu cloned_entries=%zu grow=%zu slots=%zu probes=%zu equal=%zu "
        "size_le5=%zu size_le11=%zu size_gt11=%zu\n",
        s_dict_profile.creations, s_dict_profile.empty_releases, s_dict_profile.inserts, s_dict_profile.overwrites,
        s_dict_profile.gets, s_dict_profile.misses, s_dict_profile.clones,
        s_dict_profile.cloned_entries, s_dict_profile.grows, s_dict_profile.slot_calls,
        s_dict_profile.occupied_probes, s_dict_profile.equality_checks,
        s_dict_profile.size_le5, s_dict_profile.size_le11, s_dict_profile.size_gt11);
}
#define DICT_PROFILE(statement) do { statement; } while (0)
#else
#define DICT_PROFILE(statement) ((void)0)
#endif

/* Open-addressed hash map. Each occupied key/value allocation is owned;
   resizing transfers pointers and CoW clones retain every managed element. */
typedef struct { bool used; uint64_t hash; void *key; void *value; } S_GEntry;
struct S_Dict {
    size_t refcount, length, capacity, ksize, vsize, value_offset;
    S_CopyElem kcopy, vcopy;
    S_DropElem kdrop, vdrop;
    S_HashKey hash;
    S_EqualKey eq;
    S_GEntry *entries;
#ifdef SIRIUS_ARC_AUDIT
    S_ArcAuditScan audit_key, audit_value;
    bool audit_configured;
#endif
};
#ifdef SIRIUS_ARC_AUDIT
static void s_dict_arc_audit_scan(const void *object, S_ArcAuditVisit visit, void *context) {
    const S_Dict *dict = object;
    if (!dict->audit_configured) s_arc_audit_fail("missing dictionary edge scanner");
    if (!dict->audit_key && !dict->audit_value) return;
    for (size_t i = 0; i < dict->capacity; ++i) {
        const S_GEntry *entry = &dict->entries[i];
        if (!entry->used) continue;
        if (dict->audit_key) dict->audit_key(entry->key, visit, context);
        if (dict->audit_value) dict->audit_value(entry->value, visit, context);
    }
}
void s_dict_arc_audit_entries(S_Dict *dict, S_ArcAuditScan key, S_ArcAuditScan value) {
    if (!dict) s_arc_audit_fail("invalid dictionary edge scanner");
    dict->audit_key = key;
    dict->audit_value = value;
    dict->audit_configured = true;
}
#endif
static void s_dict_rehash(S_Dict *d, size_t cap) {
    S_GEntry *old = d->entries;
    size_t previous = d->capacity;
    DICT_PROFILE(if (previous) s_dict_profile.grows++);
    OWN(if (previous) s_ownership.dict_grow++);
    d->entries = s_alloc(cap, sizeof(S_GEntry));
    MEM_ALLOC(dict_table, cap * sizeof(S_GEntry));
    d->capacity = cap;
    for (size_t i=0; i<previous; i++) if (old[i].used) {
        size_t slot = (size_t)old[i].hash & (cap-1);
        while (d->entries[slot].used) slot = (slot+1)&(cap-1);
        d->entries[slot] = old[i];
    }
    MEM_FREE_IF(dict_table, old, previous * sizeof(S_GEntry));
    MEM_CAP(dict_table, previous * sizeof(S_GEntry), d->length * sizeof(S_GEntry), cap * sizeof(S_GEntry), d->length * sizeof(S_GEntry));
    free(old);
}
S_Dict *s_dict_new(size_t ksize, size_t vsize, S_CopyElem kcopy, S_DropElem kdrop,
                   S_CopyElem vcopy, S_DropElem vdrop, S_HashKey hash, S_EqualKey eq) {
    if (!ksize || !vsize || !hash || !eq) s_panic("invalid dictionary type");
#ifdef S_DICT_PROFILE
    if (!s_dict_profile.creations) atexit(s_dict_profile_report);
#endif
    DICT_PROFILE(s_dict_profile.creations++);
    size_t alignment = _Alignof(max_align_t);
    if (ksize > SIZE_MAX - (alignment - 1)) s_panic("dictionary element too large");
    size_t offset = ((ksize + alignment - 1) / alignment) * alignment;
    if (vsize > SIZE_MAX - offset) s_panic("dictionary element too large");
    OWN(s_ownership.dict_new++);
    S_Dict *d = s_alloc(1, sizeof(*d));
    MEM_ALLOC(dict_header, sizeof(*d));
    d->refcount=1; s_arc_audit_new(d, offsetof(S_Dict, refcount)); d->ksize=ksize; d->vsize=vsize; d->value_offset=offset;
    d->kcopy=kcopy; d->kdrop=kdrop; d->vcopy=vcopy; d->vdrop=vdrop;
    d->hash=hash; d->eq=eq;
#ifdef SIRIUS_ARC_AUDIT
    d->audit_configured = !kcopy && !kdrop && !vcopy && !vdrop;
    s_arc_audit_watch(d, s_dict_arc_audit_scan);
#endif
    s_dict_rehash(d, 8);
    return d;
}
S_Dict *s_dict_retain(S_Dict *d) { if (d) { OWN(s_ownership.dict_retain++); ARC_RETAIN(d); } return d; }
static void s_dict_destroy(S_Dict *d, const void *moved) {
    OWN(s_ownership.dict_free++);
    DICT_PROFILE(if (!d->length) s_dict_profile.empty_releases++);
    DICT_PROFILE(if (d->length <= 5) s_dict_profile.size_le5++;
        else if (d->length <= 11) s_dict_profile.size_le11++;
        else s_dict_profile.size_gt11++);
    for (size_t i=0; i<d->capacity; i++) if (d->entries[i].used) {
        if (d->kdrop) d->kdrop(d->entries[i].key);
        if (d->vdrop && d->entries[i].value != moved) d->vdrop(d->entries[i].value);
        MEM_FREE(dict_entry, d->value_offset + d->vsize);
        free(d->entries[i].key);
    }
    MEM_CAP(dict_table, d->capacity * sizeof(S_GEntry), d->length * sizeof(S_GEntry), 0, 0);
    MEM_FREE(dict_table, d->capacity * sizeof(S_GEntry));
    MEM_FREE(dict_header, sizeof(*d));
    free(d->entries); free(d);
}
/* moved is NULL for a normal release, or the address of the one value
   transferred out of unique storage. Count the receiver credit exactly once. */
static inline void s_dict_release_except(S_Dict *d, const void *moved) {
    if (!d) return;
    OWN(s_ownership.dict_release++);
    if (ARC_RELEASE_LAST(d)) s_dict_destroy(d, moved);
}
void s_dict_release(S_Dict *d) { s_dict_release_except(d, NULL); }
static S_GEntry *s_dict_slot(const S_Dict *d, const void *key, uint64_t hash) {
    size_t slot = (size_t)hash & (d->capacity-1);
    DICT_PROFILE(s_dict_profile.slot_calls++);
    S_GEntry *entries = d->entries;
    while (entries[slot].used) {
        DICT_PROFILE(s_dict_profile.occupied_probes++);
        if (entries[slot].hash == hash) {
            DICT_PROFILE(s_dict_profile.equality_checks++);
            if (d->eq(entries[slot].key, key)) break;
        }
        slot = (slot+1)&(d->capacity-1);
    }
    return &entries[slot];
}
/* One aligned allocation owns both payloads; rehash transfers the entry. */
static void s_dict_entry_copy(S_Dict *d, S_GEntry *entry, const void *key, const void *value) {
    entry->key = s_alloc(1, d->value_offset + d->vsize);
    MEM_ALLOC(dict_entry, d->value_offset + d->vsize);
    entry->value = (char *)entry->key + d->value_offset;
    s_elem_copy(d->kcopy, entry->key, key, d->ksize);
    s_elem_copy(d->vcopy, entry->value, value, d->vsize);
}
static S_Dict *s_dict_clone(S_Dict *d) {
    DICT_PROFILE(s_dict_profile.clones++; s_dict_profile.cloned_entries += d->length);
    OWN(s_ownership.dict_new++; s_ownership.dict_clone++; s_ownership.dict_copied += d->length);
    /* Cloning with the same capacity preserves probe positions. */
    S_Dict *copy = s_alloc(1, sizeof(*copy));
    MEM_ALLOC(dict_header, sizeof(*copy));
    *copy = *d;
    copy->refcount = 1;
    s_arc_audit_new(copy, offsetof(S_Dict, refcount));
#ifdef SIRIUS_ARC_AUDIT
    s_arc_audit_watch(copy, s_dict_arc_audit_scan);
#endif
    copy->entries = s_alloc(d->capacity, sizeof(*copy->entries));
    MEM_ALLOC(dict_table, d->capacity * sizeof(*copy->entries));
    MEM_CAP(dict_table, 0, 0, d->capacity * sizeof(*copy->entries), d->length * sizeof(*copy->entries));
    for (size_t i=0;i<d->capacity;i++) if (d->entries[i].used) {
        S_GEntry *slot = &copy->entries[i];
        s_dict_entry_copy(copy, slot, d->entries[i].key, d->entries[i].value);
        slot->hash = d->entries[i].hash;
        slot->used = true;
    }
    return copy;
}
S_Dict *s_dict_insert_entries_take(S_Dict *owned, const void *key, const void *value, bool take_key, bool take_value) {
    if (!owned) s_panic("null dictionary");
    DICT_PROFILE(s_dict_profile.inserts++);
    uint64_t hash = owned->hash(key);
    S_GEntry *slot = s_dict_slot(owned, key, hash);
    DICT_PROFILE(if (slot->used) s_dict_profile.overwrites++);
    if (slot->used && owned->refcount == 1) {
        /* Copy first: the value may alias this entry or another managed field.
           Preserve the original equal key and its storage on overwrite. */
        S_ElementTemp temp = {0};
        void *saved = s_elem_temp(&temp, owned->vsize);
        s_elem_copy(take_value ? NULL : owned->vcopy, saved, value, owned->vsize);
        if (take_key && owned->kdrop) owned->kdrop((void *)key);
        if (owned->vdrop) owned->vdrop(slot->value);
        memcpy(slot->value, saved, owned->vsize);
        ELEM_TEMP_FREE(&temp, saved, owned->vsize);
        return owned;
    }
    /* New entries and shared snapshots copy their borrowed operands before
       cloning or rehashing can invalidate the original storage. */
    S_GEntry replacement_entry = {0};
    replacement_entry.key = s_alloc(1, owned->value_offset + owned->vsize);
    MEM_ALLOC(dict_entry, owned->value_offset + owned->vsize);
    replacement_entry.value = (char *)replacement_entry.key + owned->value_offset;
    s_elem_copy(take_key ? NULL : owned->kcopy, replacement_entry.key, key, owned->ksize);
    s_elem_copy(take_value ? NULL : owned->vcopy, replacement_entry.value, value, owned->vsize);
    if (owned->refcount != 1) {
        S_Dict *replacement = s_dict_clone(owned);
        s_dict_release(owned); owned = replacement;
        slot = s_dict_slot(owned, replacement_entry.key, hash);
    }
    /* Overwriting a key does not increase table occupancy. */
    if (!slot->used && owned->length + 1 >= owned->capacity - owned->capacity / 4) {
        if (owned->capacity > SIZE_MAX / 2) s_panic("dictionary too large");
        s_dict_rehash(owned,owned->capacity*2);
        slot=s_dict_slot(owned,replacement_entry.key,hash);
    }
    if (slot->used) {
        if (owned->kdrop) owned->kdrop(slot->key);
        if (owned->vdrop) owned->vdrop(slot->value);
        MEM_FREE(dict_entry, owned->value_offset + owned->vsize);
        free(slot->key);
    } else {
        MEM_CAP(dict_table, owned->capacity * sizeof(S_GEntry), owned->length * sizeof(S_GEntry), owned->capacity * sizeof(S_GEntry), (owned->length + 1) * sizeof(S_GEntry));
        owned->length++;
    }
    replacement_entry.used=true; replacement_entry.hash=hash;
    *slot=replacement_entry;
    return owned;
}
S_Dict *s_dict_insert(S_Dict *owned, const void *key, const void *value) {
    return s_dict_insert_entries_take(owned, key, value, false, false);
}
const void *s_dict_get(const S_Dict *d, const void *key) {
    DICT_PROFILE(s_dict_profile.gets++);
    if (!d) { DICT_PROFILE(s_dict_profile.misses++); return NULL; }
    S_GEntry *slot=s_dict_slot(d,key,d->hash(key));
    DICT_PROFILE(if (!slot->used) s_dict_profile.misses++);
    return slot->used ? slot->value : NULL;
}
bool s_dict_get_take(S_Dict *owned, const void *key, void *out) {
    const void *item = s_dict_get(owned, key);
    if (!item) { s_dict_release(owned); return false; }
    if (owned->refcount == 1) {
        memcpy(out, item, owned->vsize);
        /* Final credit: destroy the buffer without dropping the moved value. */
        s_dict_release_except(owned, item);
    } else {
        s_elem_copy(owned->vcopy, out, item, owned->vsize);
        s_dict_release(owned);
    }
    return true;
}
bool s_dict_is_unique(const S_Dict *owned) { return owned && owned->refcount == 1; }
void s_dict_release_moved(S_Dict *owned) {
    if (!s_dict_is_unique(owned)) s_panic("release of non-unique moved dict");
    owned->kdrop = NULL; owned->vdrop = NULL;
    s_dict_release(owned);
}
size_t s_dict_length(const S_Dict *d) { return d ? d->length : 0; }
int64_t s_dict_next_slot(const S_Dict *d, int64_t after) {
    if (!d || after < -1 || (after >= 0 && (uint64_t)after >= d->capacity)) s_panic("invalid dictionary cursor");
    for (size_t i = (size_t)(after + 1); i < d->capacity; ++i)
        if (d->entries[i].used) return (int64_t)i;
    return -1;
}
static const S_GEntry *s_dict_checked_slot(const S_Dict *d, int64_t slot) {
    if (!d || slot < 0 || (uint64_t)slot >= d->capacity || !d->entries[slot].used)
        s_panic("invalid dictionary cursor");
    return &d->entries[slot];
}
const void *s_dict_key_slot(const S_Dict *d, int64_t slot) { return s_dict_checked_slot(d, slot)->key; }
const void *s_dict_value_slot(const S_Dict *d, int64_t slot) { return s_dict_checked_slot(d, slot)->value; }
uint64_t s_hash_i64_key(const void *key) { return s_hash_i64(*(const int64_t*)key); }
bool s_eq_i64_key(const void *a,const void *b) { return *(const int64_t*)a == *(const int64_t*)b; }
uint64_t s_hash_string_key(const void *key) {
    const S_String *s=*(S_String *const *)key;
    uint64_t hash=UINT64_C(14695981039346656037);
    for (size_t i=0;i<s->length;i++) { hash ^= (unsigned char)s->data[i]; hash *= UINT64_C(1099511628211); }
    return hash;
}
bool s_eq_string_key(const void *a,const void *b) {
    return s_string_compare(*(S_String *const *)a,*(S_String *const *)b)==0;
}

int s_string_compare(const S_String *a,const S_String *b) {
    size_t min=a->length<b->length?a->length:b->length;
    int cmp=memcmp(a->data,b->data,min);
    if (cmp) return cmp;
    return (a->length>b->length)-(a->length<b->length);
}
size_t s_string_length(const S_String *s) { return s->length; }
S_Optional_i64 s_string_byte_at(const S_String *s,int64_t i) {
    if (i<0 || (uint64_t)i>=s->length) return (S_Optional_i64){false,0};
    return (S_Optional_i64){true,(unsigned char)s->data[i]};
}
S_String *s_string_from_bytes(const char *bytes,size_t n) {
    if (n > SIZE_MAX-sizeof(S_String)-1) s_panic("string too long");
    OWN(s_ownership.string_new++);
    S_String *s=s_alloc(1,sizeof(*s)+n+1);
    char *data = s_string_init(s, n);
    if (n) memcpy(data,bytes,n);
    data[n]='\0';
    return s;
}
S_String *s_string_slice(const S_String *s,int64_t from,int64_t to) {
    if (from<0 || to<from || (uint64_t)to>s->length) s_panic("string slice out of bounds");
    return s_string_from_bytes(s->data+from,(size_t)(to-from));
}
S_Optional_i64 s_string_find(const S_String *s,const S_String *needle) {
    if (needle->length>s->length) return (S_Optional_i64){false,0};
    for (size_t i=0;i<=s->length-needle->length;i++)
        if (!memcmp(s->data+i,needle->data,needle->length)) return (S_Optional_i64){true,(int64_t)i};
    return (S_Optional_i64){false,0};
}
bool s_string_starts_with(const S_String *s,const S_String *p) {
    return p->length<=s->length && !memcmp(s->data,p->data,p->length);
}
bool s_string_ends_with(const S_String *s,const S_String *p) {
    return p->length<=s->length && !memcmp(s->data+s->length-p->length,p->data,p->length);
}
S_String *s_string_from_f64(double value) {
    char buf[64];
    int n = format_f64(buf, sizeof buf, value);
    if (n < 0 || (size_t)n >= sizeof buf) s_panic("floating formatting failed");
    return s_string_from_bytes(buf, (size_t)n);
}
S_String *s_string_from_i64(int64_t value) {
    /* At most 19 decimal digits and a sign. Unsigned subtraction also
       handles INT64_MIN without overflowing a signed intermediate. */
    char buf[20];
    char *end = buf + sizeof(buf);
    char *start = end;
    uint64_t magnitude = (uint64_t)value;
    if (value < 0) magnitude = UINT64_C(0) - magnitude;
    do {
        *--start = (char)('0' + magnitude % 10);
        magnitude /= 10;
    } while (magnitude);
    if (value < 0) *--start = '-';
    return s_string_from_bytes(start, (size_t)(end - start));
}
S_String *s_string_join(const S_String *sep,const S_Array *parts) {
    if (parts->size != sizeof(S_String *)) s_panic("join requires string array");
    size_t total=0;
    for (size_t i=0;i<parts->length;i++) {
        S_String *p=*(S_String**)((char*)parts->data+i*parts->size);
        if (p->length>SIZE_MAX-total) s_panic("joined string too long");
        total+=p->length;
        if (i && sep->length>SIZE_MAX-total) s_panic("joined string too long");
        if (i) total+=sep->length;
    }
    if (total > SIZE_MAX - sizeof(S_String) - 1) s_panic("joined string too long");
    OWN(s_ownership.string_new++);
    S_String *out=s_alloc(1,sizeof(*out)+total+1);
    char *data = s_string_init(out, total);
    size_t offset=0;
    for (size_t i=0;i<parts->length;i++) {
        if (i) { memcpy(data+offset,sep->data,sep->length);offset+=sep->length; }
        S_String *p=*(S_String**)((char*)parts->data+i*parts->size);
        memcpy(data+offset,p->data,p->length);offset+=p->length;
    }
    data[total]='\0'; return out;
}
/* argv remains valid for the lifetime of main; no managed global root. */
static int s_cli_argc;
static char **s_cli_argv;
static S_Array *s_string_array_new(S_CopyElem copy, S_DropElem drop) {
    S_Array *result = s_array_new(sizeof(S_String *), copy, drop);
    s_array_arc_audit_elements(result, s_arc_audit_string_cell);
    return result;
}
static void s_copy_arg(void *dst,const void *src) {
    *(S_String **)dst=s_string_retain(*(S_String * const *)src);
}
static void s_drop_arg(void *item) { s_string_release(*(S_String **)item); }
/* Filesystem discovery is intentionally non-recursive: walk policies belong
   in Sirius. Directory enumeration is deterministic across backends. */
static void s_fs_copy_name(void *dst, const void *src) {
    *(S_String **)dst = s_string_retain(*(S_String *const *)src);
}
static void s_fs_drop_name(void *value) { s_string_release(*(S_String **)value); }
static int s_fs_compare_name(const void *a, const void *b) {
    return s_string_compare(*(S_String *const *)a, *(S_String *const *)b);
}
static S_Array *s_fs_add_name(S_Array *names, const char *bytes, size_t length) {
    if ((length == 1 && bytes[0] == '.') ||
        (length == 2 && bytes[0] == '.' && bytes[1] == '.')) return names;
    S_String *name = s_string_from_bytes(bytes, length);
    names = s_array_append(names, &name);
    s_string_release(name);
    return names;
}
#ifdef _WIN32
static wchar_t *s_fs_wide(const S_String *path) {
    if (memchr(path->data, 0, path->length) || path->length > INT_MAX) { errno = EINVAL; return NULL; }
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path->data,
                                    (int)path->length, NULL, 0);
    if (!count) { errno = EINVAL; return NULL; }
    wchar_t *wide = calloc((size_t)count + 1, sizeof(wchar_t));
    if (!wide) s_panic("out of memory");
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path->data,
                              (int)path->length, wide, count)) { free(wide); errno = EINVAL; return NULL; }
    return wide;
}
int64_t s_path_kind(const S_String *path) {
    wchar_t *wide = s_fs_wide(path);
    if (!wide) { s_fs_errno(errno); return 0; }
    DWORD attr = GetFileAttributesW(wide);
    if (attr == INVALID_FILE_ATTRIBUTES) {
        DWORD code = GetLastError();
        free(wide); s_fs_win32(code); return 0;
    }
    free(wide);
    s_fs_success();
    if (attr & FILE_ATTRIBUTE_REPARSE_POINT) return 3;
    return (attr & FILE_ATTRIBUTE_DIRECTORY) ? 2 : 1;
}
bool s_is_dir(const S_String *path) {
    wchar_t *wide = s_fs_wide(path);
    if (!wide) return false;
    DWORD attr = GetFileAttributesW(wide);
    free(wide);
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY) &&
           !(attr & FILE_ATTRIBUTE_REPARSE_POINT);
}
S_Array *s_list_dir(const S_String *path) {
    wchar_t *wide = s_fs_wide(path);
    if (!wide) { s_fs_errno(errno); return NULL; }
    size_t n = wcslen(wide);
    wchar_t *pattern = realloc(wide, (n + 3) * sizeof(wchar_t));
    if (!pattern) { free(wide); s_panic("out of memory"); }
    pattern[n++] = L'\\'; pattern[n++] = L'*'; pattern[n] = 0;
    WIN32_FIND_DATAW item;
    HANDLE handle = FindFirstFileW(pattern, &item);
    free(pattern);
    if (handle == INVALID_HANDLE_VALUE) {
        DWORD code = GetLastError();
        if (code == ERROR_FILE_NOT_FOUND && s_is_dir(path)) {
            s_fs_success();
            return s_string_array_new(s_fs_copy_name, s_fs_drop_name);
        }
        s_fs_win32(code);
        return NULL;
    }
    S_Array *names = s_string_array_new(s_fs_copy_name, s_fs_drop_name);
    do {
        const wchar_t *name = item.cFileName;
        int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, name, -1, NULL, 0, NULL, NULL);
        if (bytes <= 0) { DWORD code = GetLastError(); s_array_release(names); FindClose(handle); s_fs_win32(code); return NULL; }
        char *utf8 = malloc((size_t)bytes);
        if (!utf8) s_panic("out of memory");
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, name, -1, utf8, bytes, NULL, NULL)) {
            DWORD code = GetLastError(); free(utf8); s_array_release(names); FindClose(handle); s_fs_win32(code); return NULL;
        }
        names = s_fs_add_name(names, utf8, (size_t)bytes - 1);
        free(utf8);
    } while (FindNextFileW(handle, &item));
    DWORD status = GetLastError();
    FindClose(handle);
    if (status != ERROR_NO_MORE_FILES) { s_array_release(names); s_fs_win32(status); return NULL; }
    s_fs_success();
    qsort(names->data, names->length, sizeof(S_String *), s_fs_compare_name);
    return names;
}
#else
int64_t s_path_kind(const S_String *path) {
    if (memchr(path->data, 0, path->length)) { s_fs_errno(EINVAL); return 0; }
    struct stat info;
    if (lstat(path->data, &info)) { s_fs_errno(errno); return 0; }
    s_fs_success();
    if (S_ISREG(info.st_mode)) return 1;
    if (S_ISDIR(info.st_mode)) return 2;
    return 3;
}
bool s_is_dir(const S_String *path) {
    if (memchr(path->data, 0, path->length)) return false;
    struct stat info;
    return lstat(path->data, &info) == 0 && S_ISDIR(info.st_mode);
}
S_Array *s_list_dir(const S_String *path) {
    if (memchr(path->data, 0, path->length)) { s_fs_errno(EINVAL); return NULL; }
    DIR *dir = opendir(path->data);
    if (!dir) { s_fs_errno(errno); return NULL; }
    S_Array *names = s_string_array_new(s_fs_copy_name, s_fs_drop_name);
    struct dirent *item;
    errno = 0;
    while ((item = readdir(dir)) != NULL) {
        names = s_fs_add_name(names, item->d_name, strlen(item->d_name));
        errno = 0;
    }
    int read_error = errno;
    int status = closedir(dir);
    if (status || read_error) {
        int code = read_error ? read_error : errno;
        s_array_release(names); s_fs_errno(code); return NULL;
    }
    s_fs_success();
    qsort(names->data, names->length, sizeof(S_String *), s_fs_compare_name);
    return names;
}
#endif

void s_rewrite_init(int argc, char **argv) {
    s_arc_audit_begin();
#ifdef SIRIUS_OWNERSHIP_PROFILE
    if (atexit(s_ownership_report)) s_panic("cannot register ownership profile");
#endif
#ifdef SIRIUS_MEMORY_PROFILE
    if (atexit(s_mem_report)) s_panic("cannot register memory profile");
#endif
    s_cli_argc = argc;
    s_cli_argv = argv;
}
S_Array *s_arguments(void) {
    S_Array *args = s_string_array_new(s_copy_arg, s_drop_arg);
    for (int i = 0; i < s_cli_argc; ++i) {
        S_String *value = s_string_from_utf8(s_cli_argv[i]);
        args = s_array_append(args, &value);
        s_string_release(value);
    }
    return args;
}

/* The emitter passes owned values. Public primitive functions above borrow. */
S_Optional_i64 s_string_byte_at_take(S_String *s, int64_t index) {
    S_Optional_i64 result = s_string_byte_at(s, index);
    s_string_release(s);
    return result;
}
S_String *s_string_slice_take(S_String *s, int64_t start, int64_t end) {
    S_String *result = s_string_slice(s, start, end);
    s_string_release(s);
    return result;
}
S_Optional_i64 s_string_find_take(S_String *s, S_String *needle) {
    S_Optional_i64 result = s_string_find(s, needle);
    s_string_release(s);
    s_string_release(needle);
    return result;
}
bool s_string_starts_with_take(S_String *s, S_String *prefix) {
    bool result = s_string_starts_with(s, prefix);
    s_string_release(s);
    s_string_release(prefix);
    return result;
}
bool s_string_ends_with_take(S_String *s, S_String *suffix) {
    bool result = s_string_ends_with(s, suffix);
    s_string_release(s);
    s_string_release(suffix);
    return result;
}
S_String *s_string_join_take(S_String *separator, S_Array *parts) {
    S_String *result = s_string_join(separator, parts);
    s_string_release(separator);
    s_array_release(parts);
    return result;
}
S_Optional_string s_read_text_take(S_String *path) {
    S_Optional_string result = s_read_text(path);
    s_string_release(path);
    return result;
}
bool s_write_text_take(S_String *path, S_String *text) {
    bool result = s_write_text(path, text);
    s_string_release(path);
    s_string_release(text);
    return result;
}
