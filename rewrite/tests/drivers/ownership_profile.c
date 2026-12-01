/* Exercise the runtime's unique and shared paths independently of the emitter. */
#include "sirius_rewrite_runtime.h"
#include <assert.h>

int main(void) {
    s_rewrite_init(0, NULL);
    S_Array_i64 *a = s_array_i64_make(0, NULL);
    a = s_array_i64_append_take(a, 10);
    a = s_array_i64_append_take(a, 20);
    S_Array_i64 *old_a = s_array_i64_retain(a);
    a = s_array_i64_append_take(a, 30);
    assert(old_a->length == 2 && a->length == 3 && a->data[2] == 30);
    s_array_i64_release(old_a);
    old_a = s_array_i64_retain(a);
    s_array_i64_set(&a, 0, 40);
    assert(old_a->data[0] == 10 && a->data[0] == 40);
    s_array_i64_release(old_a);
    s_array_i64_release(a);

    int64_t x = 10, y = 20, z = 30;
    S_Array *b = s_array_new(sizeof(x), NULL, NULL);
    b = s_array_append(b, &x);
    b = s_array_append(b, &y);
    S_Array *old_b = s_array_retain(b);
    b = s_array_append(b, &z);
    assert(s_array_length(old_b) == 2 && s_array_length(b) == 3);
    assert(*(const int64_t *)s_array_at(b, 2) == z);
    s_array_release(old_b);
    old_b = s_array_retain(b);
    s_array_set(&b, 0, &z);
    assert(*(const int64_t *)s_array_at(old_b, 0) == x);
    assert(*(const int64_t *)s_array_at(b, 0) == z);
    s_array_release(old_b);
    s_array_release(b);

    S_Dict *d = s_dict_new(sizeof(x), sizeof(x), NULL, NULL, NULL, NULL,
                           s_hash_i64_key, s_eq_i64_key);
    d = s_dict_insert(d, &x, &x);
    d = s_dict_insert(d, &y, &y);
    S_Dict *old_d = s_dict_retain(d);
    d = s_dict_insert(d, &z, &z);
    assert(s_dict_length(old_d) == 2 && s_dict_length(d) == 3);
    assert(!s_dict_get(old_d, &z) && *(const int64_t *)s_dict_get(d, &z) == z);
    s_dict_release(old_d);
    d = s_dict_insert(d, &x, &z); /* unique overwrite, no new entry */
    assert(*(const int64_t *)s_dict_get(d, &x) == z);
    s_dict_release(d);

    S_String *s = s_string_from_utf8("item");
    S_String *alias = s_string_retain(s);
    s_string_release(alias);
    s_string_release(s);
    return 0;
}
