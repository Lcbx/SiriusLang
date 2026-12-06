/* Standalone C kernel candidates, not yet generated Sirius kernels. */
#include "soa_kernels.h"
#include <string.h>

static inline uint64_t load_word(const unsigned char *base, size_t i) {
    uint64_t v;
    memcpy(&v, base + i * sizeof v, sizeof v);
    return v;
}
void aos_add(uint64_t *restrict out, const Row *rows, size_t n) {
    for (size_t i = 0; i < n; ++i) out[i] = rows[i].x + rows[i].y;
}
void soa_add(uint64_t *restrict out, const unsigned char *x, const unsigned char *y, size_t n) {
    for (size_t i = 0; i < n; ++i) out[i] = load_word(x, i) + load_word(y, i);
}
uint64_t aos_dot(const Row *rows, size_t n) {
    uint64_t total = 0;
    for (size_t i = 0; i < n; ++i) total += rows[i].x * rows[i].y;
    return total;
}
uint64_t soa_dot(const unsigned char *x, const unsigned char *y, size_t n) {
    uint64_t total = 0;
    for (size_t i = 0; i < n; ++i) total += load_word(x, i) * load_word(y, i);
    return total;
}
