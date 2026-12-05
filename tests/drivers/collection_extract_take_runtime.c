/* Exercise uniqueness, shared fallback and misses independently of MIR. */
#include "sirius_rewrite_runtime.h"
#include <assert.h>

static size_t copies, drops;
static void copy(void *dst, const void *src) {
    ++copies;
    *(S_String **)dst = s_string_retain(*(S_String *const *)src);
}
static void drop(void *slot) {
    ++drops;
    s_string_release(*(S_String **)slot);
}

int main(void) {
    s_rewrite_init(0, NULL);
    /* Null is the empty owning slot, not a counted credit. */
    assert(!s_string_retain(NULL) && !s_array_i64_retain(NULL));
    assert(!s_array_retain(NULL) && !s_dict_retain(NULL));
    assert(!s_dict_i64_i64_retain(NULL));
    s_string_release(NULL); s_array_i64_release(NULL);
    s_array_release(NULL); s_dict_release(NULL); s_dict_i64_i64_release(NULL);
    S_String *x = s_string_from_utf8("x"), *y = s_string_from_utf8("y");
    S_String *items[] = {x, y, x};
    /* The selected item may share the same child pointer as another item. */
    S_Array *a = s_array_make(3, items, sizeof(x), copy, drop);
    S_String *result = NULL;
    copies = drops = 0;
    assert(!s_array_get_take(NULL, 0, &result) && result == NULL);
    assert(s_array_get_take(a, 0, &result));
    assert(result == x && copies == 0 && drops == 2);
    s_string_release(result);

    a = s_array_make(3, items, sizeof(x), copy, drop);
    S_Array *snapshot = s_array_retain(a);
    copies = drops = 0;
    result = x;
    assert(!s_array_get_take(s_array_retain(a), 3, &result));
    assert(result == x && copies == 0 && drops == 0);
    assert(s_array_get_take(a, 1, &result));
    assert(result == y && copies == 1 && drops == 0);
    assert(s_array_length(snapshot) == 3 && *(S_String *const *)s_array_at(snapshot, 1) == y);
    s_string_release(result);
    result = x;
    assert(!s_array_get_take(snapshot, -1, &result));
    assert(result == x && copies == 1 && drops == 3);

    S_Dict *d = s_dict_new(sizeof(x), sizeof(x), copy, drop, copy, drop,
                           s_hash_string_key, s_eq_string_key);
    d = s_dict_insert(d, &x, &x);
    d = s_dict_insert(d, &y, &x);
    copies = drops = 0;
    result = NULL;
    assert(!s_dict_get_take(NULL, &x, &result) && result == NULL);
    assert(s_dict_get_take(d, &x, &result));
    assert(result == x && copies == 0 && drops == 3); /* both keys, other value */
    s_string_release(result);
    d = s_dict_new(sizeof(x), sizeof(x), copy, drop, copy, drop,
                   s_hash_string_key, s_eq_string_key);
    d = s_dict_insert(d, &x, &y);
    S_Dict *saved = s_dict_retain(d);
    copies = drops = 0;
    result = x;
    assert(!s_dict_get_take(s_dict_retain(d), &y, &result));
    assert(result == x && copies == 0 && drops == 0);
    assert(s_dict_get_take(d, &x, &result));
    assert(result == y && copies == 1 && drops == 0);
    assert(*(S_String *const *)s_dict_get(saved, &x) == y);
    s_string_release(result);
    result = x;
    assert(!s_dict_get_take(saved, &y, &result));
    assert(result == x && copies == 1 && drops == 2);
    /* Rewrap consumes every stored credit; destruction must skip all drops. */
    a = s_array_make(3, items, sizeof(x), copy, drop);
    S_String *moved[3];
    for (size_t i = 0; i < 3; i++) moved[i] = *(S_String *const *)s_array_at(a, (int64_t)i);
    copies = drops = 0;
    s_array_release_moved(a);
    assert(copies == 0 && drops == 0);
    for (size_t i = 0; i < 3; i++) s_string_release(moved[i]);
    d = s_dict_new(sizeof(x), sizeof(x), copy, drop, copy, drop,
                   s_hash_string_key, s_eq_string_key);
    d = s_dict_insert(d, &x, &x);
    int64_t slot = s_dict_next_slot(d, -1);
    assert(slot >= 0);
    S_String *moved_key = *(S_String *const *)s_dict_key_slot(d, slot);
    S_String *moved_value = *(S_String *const *)s_dict_value_slot(d, slot);
    copies = drops = 0;
    s_dict_release_moved(d);
    assert(copies == 0 && drops == 0 && moved_key == x && moved_value == x);
    s_string_release(moved_key);
    s_string_release(moved_value);
    s_string_release(x);
    s_string_release(y);
    return 0;
}
