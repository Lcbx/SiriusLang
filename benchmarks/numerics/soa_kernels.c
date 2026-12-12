/* Standalone C kernel candidates, not yet generated Sirius kernels. */
#include "soa_kernels.h"
void aos_add(uint64_t *restrict out, const Row *rows, size_t n) {
    for (size_t i = 0; i < n; ++i) out[i] = rows[i].x + rows[i].y;
}
void soa_add(uint64_t *restrict out, const int64_t *x, const int64_t *y, size_t n) {
    for (size_t i = 0; i < n; ++i) out[i] = (uint64_t)x[i] + (uint64_t)y[i];
}
uint64_t aos_dot(const Row *rows, size_t n) {
    uint64_t total = 0;
    for (size_t i = 0; i < n; ++i) total += rows[i].x * rows[i].y;
    return total;
}
uint64_t soa_dot(const int64_t *x, const int64_t *y, size_t n) {
    uint64_t total = 0;
    for (size_t i = 0; i < n; ++i) total += (uint64_t)x[i] * (uint64_t)y[i];
    return total;
}
