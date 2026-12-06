#ifndef SIRIUS_BENCH_SOA_KERNELS_H
#define SIRIUS_BENCH_SOA_KERNELS_H
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
/* Test a padded row and an odd length: packed word columns may be unaligned. */
typedef struct { bool a; uint64_t x, y; bool z; } Row;
void aos_add(uint64_t *restrict out, const Row *rows, size_t n);
void soa_add(uint64_t *restrict out, const unsigned char *x, const unsigned char *y, size_t n);
uint64_t aos_dot(const Row *rows, size_t n);
uint64_t soa_dot(const unsigned char *x, const unsigned char *y, size_t n);
#endif
