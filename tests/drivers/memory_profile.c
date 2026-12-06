/* Independent requested-size ledger for the runtime's allocation calls.
   Include the implementation only in this test translation unit.  Audit
   metadata is intentionally outside the byte profiler's scope. */
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include <errno.h>
#include <limits.h>
#include <inttypes.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <dirent.h>
#include <sys/stat.h>
#endif
#ifndef SIRIUS_ARC_AUDIT
static struct { void *p; size_t bytes; } ledger[512];
static size_t live, peak, allocated, freed, resize_in, resize_out, allocs, frees, resizes;
static size_t slot(void *p) {
    size_t i = 0;
    while (i < 512 && ledger[i].p != p) ++i;
    assert(i < 512);
    return i;
}
static void record(void *p, size_t n) {
    assert(p);
    size_t i = slot(NULL);
    ledger[i].p = p; ledger[i].bytes = n;
    live += n; if (live > peak) peak = live;
}
static size_t remove_ptr(void *p) {
    if (!p) return 0;
    size_t i = slot(p), n = ledger[i].bytes;
    ledger[i].p = NULL; live -= n;
    return n;
}
static void *probe_malloc(size_t n) {
    void *p = malloc(n); record(p, n); allocated += n; ++allocs; return p;
}
static void *probe_calloc(size_t count, size_t size) {
    void *p = calloc(count, size); record(p, count * size); allocated += count * size; ++allocs; return p;
}
static void *probe_realloc(void *old, size_t n) {
    size_t before = remove_ptr(old);
    void *p = realloc(old, n); record(p, n);
    resize_out += before; resize_in += n; ++resizes; return p;
}
static void probe_free(void *p) {
    if (p) { freed += remove_ptr(p); ++frees; }
    free(p);
}
#define malloc probe_malloc
#define calloc probe_calloc
#define realloc probe_realloc
#define free probe_free
#endif
#include "sirius_rewrite_runtime.c"
#undef malloc
#undef calloc
#undef realloc
#undef free

static void check(void) {
    uint64_t totals[7] = {0};
    for (size_t i = 0; i < MEM_COUNT; ++i) {
        S_MemStats *m = &s_mem[i];
        assert(m->allocated + m->resize_in == m->freed + m->resize_out + m->live);
        assert(m->used <= m->reserved && m->live >= m->reserved);
        totals[0] += m->live; totals[1] += m->allocated; totals[2] += m->freed;
        totals[3] += m->resize_in; totals[4] += m->resize_out;
        totals[5] += m->allocs; totals[6] += m->frees;
    }
    assert(totals[0] == s_mem_live);
#ifndef SIRIUS_ARC_AUDIT
    assert(live == totals[0] && peak == s_mem_peak);
    assert(allocated == totals[1] && freed == totals[2]);
    assert(resize_in == totals[3] && resize_out == totals[4]);
    assert(allocs == totals[5] && frees == totals[6]);
    uint64_t count = 0;
    for (size_t i = 0; i < MEM_COUNT; ++i) count += s_mem[i].resizes;
    assert(count == resizes);
#endif
}

int main(void) {
    s_rewrite_init(0, NULL);
#ifdef SIRIUS_STATIC_STRINGS
    static const S_String pool[] = {{S_STRING_STATIC_RC, 3, "abc"}};
    s_string_register_literals(pool, 1);
    s_string_release(s_string_retain((S_String *)&pool[0]));
    assert(s_mem_live == 0);
#endif
    S_String *s = s_string_from_bytes("a\0b", 3);
    S_String *t = s_string_concat(s, s);
    assert(s_mem[MEM_string].live == 2 * sizeof(S_String) + 11);
    check(); s_string_release(s); s_string_release(t); check();
    S_Array_i64 *a = s_array_i64_make(0, NULL);
#ifdef SIRIUS_EMPTY_I64_SENTINEL
    assert(s_mem[MEM_i64_array].live == 0);
    S_Array_i64 *empty = s_array_i64_retain(a);
    assert(empty == a);
    s_array_i64_release(empty);
#else
    assert(s_mem[MEM_i64_array].live == sizeof(*a));
#endif
    check();
    for (int64_t i = 0; i < 17; ++i) { a = s_array_i64_append_take(a, i); check(); }
    assert(s_mem[MEM_i64_array].reserved == 32 * sizeof(int64_t));
    assert(s_mem[MEM_i64_array].used == 17 * sizeof(int64_t));
    S_Array_i64 *old = s_array_i64_retain(a);
    a = s_array_i64_append_take(a, 42); check();
    assert(s_mem[MEM_i64_array].reserved == 50 * sizeof(int64_t));
    s_array_i64_release(old); s_array_i64_release(a); check();
    unsigned char item[256] = {0};
    S_Array *b = s_array_make(0, NULL, sizeof(item), NULL, NULL);
#ifdef SIRIUS_LAZY_EMPTY_ARRAY_DATA
    assert(s_mem[MEM_array_data].live == 0);
#else
    assert(s_mem[MEM_array_data].live == sizeof(item));
#endif
    assert(s_mem[MEM_array_data].reserved == 0); check();
    b = s_array_append(b, item); check();
    assert(s_mem[MEM_element_temp].peak == sizeof(item));
    assert(s_mem[MEM_array_data].reserved == 4 * sizeof(item));
    S_Array *alias = s_array_retain(b);
    s_array_set(&b, 0, item); check();
    s_array_release(alias); s_array_release(b); check();
    b = s_array_new(sizeof(item), NULL, NULL);
    b = s_array_append_item_take(b, item); check(); s_array_release(b); check();
    S_Dict *d = s_dict_new(sizeof(int64_t), sizeof(item), NULL, NULL, NULL, NULL, s_hash_i64_key, s_eq_i64_key);
    for (int64_t i = 0; i < 20; ++i) { d = s_dict_insert(d, &i, item); check(); }
    assert(s_mem[MEM_dict_table].reserved == 32 * sizeof(S_GEntry));
    assert(s_mem[MEM_dict_table].used == 20 * sizeof(S_GEntry));
    assert(s_mem[MEM_dict_entry].live == 20 * (d->value_offset + sizeof(item)));
    int64_t key = 2;
    S_Dict *snap = s_dict_retain(d);
    d = s_dict_insert(d, &key, item); check();
    s_dict_release(snap); d = s_dict_insert(d, &key, item); check();
    assert(s_dict_get_take(d, &key, item)); check();
    S_Dict_i64_i64 *m = s_dict_i64_i64_new();
    for (int64_t i = 0; i < 20; ++i) { m = s_dict_i64_i64_insert(m, i, i); check(); }
    S_Dict_i64_i64 *m2 = s_dict_i64_i64_retain(m);
    m = s_dict_i64_i64_insert(m, 2, 1); check();
    assert(s_mem[MEM_map_table].reserved == 64 * sizeof(S_DictEntry));
    s_dict_i64_i64_release(m2); s_dict_i64_i64_release(m); check();
    assert(!s_mem_live);
    return 0;
}
