#include "soa_kernels.h"
#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <string.h>

/* Input setup and validation are outside the timed regions. Kernels live in
   a separate translation unit, and are compiled without LTO. */
int main(int argc, char **argv) {
    s_rewrite_init(argc, argv);
    if (argc != 4) return 2;
    size_t n = (size_t)strtoull(argv[1], NULL, 10);
    size_t passes = (size_t)strtoull(argv[2], NULL, 10);
    int reverse = argv[3][0] == '1';
    if (!n || !passes || n > SIZE_MAX / sizeof(Row)) return 2;
    Row *rows = malloc(n * sizeof *rows);
    uint64_t *out = malloc(n * sizeof *out);
    if (!rows || !out) return 2;
    uint64_t expected = 0;
    for (size_t i = 0; i < n; ++i) {
        uint64_t x = UINT64_MAX - (uint64_t)i * UINT64_C(123456789);
        uint64_t y = (uint64_t)i * UINT64_C(987654321) + 99;
        rows[i] = (Row){i % 2 == 0, x, y, i % 3 == 0};
        expected += x * y;
    }
    S_Array *aos = s_array_make(n, rows, sizeof *rows, NULL, NULL);
    S_Array_i64 *x = s_array_i64_make(n, NULL);
    S_Array_i64 *y = s_array_i64_make(n, NULL);
    for (size_t i = 0; i < n; ++i) {
        memcpy(&x->data[i], &rows[i].x, sizeof rows[i].x);
        memcpy(&y->data[i], &rows[i].y, sizeof rows[i].y);
    }
    free(rows);
    const Row *a = s_array_at(aos, 0);
    for (int k = 0; k < 2; ++k) {
        int kind = k ^ reverse;
        clock_t start = clock();
        for (size_t p = 0; p < passes; ++p) {
            if (kind) soa_add(out, x->data, y->data, n);
            else aos_add(out, a, n);
        }
        double add = (double)(clock() - start) / CLOCKS_PER_SEC;
        for (size_t i = 0; i < n; ++i) assert(out[i] == a[i].x + a[i].y);
        uint64_t checksum = 0;
        start = clock();
        for (size_t p = 0; p < passes; ++p)
            checksum += kind ? soa_dot(x->data, y->data, n) : aos_dot(a, n);
        double dot = (double)(clock() - start) / CLOCKS_PER_SEC;
        assert(checksum == expected * (uint64_t)passes);
        printf("%s %.9f %.9f %" PRIu64 "\n", kind ? "soa" : "aos", add, dot, checksum);
    }
    s_array_i64_release(y);
    s_array_i64_release(x);
    s_array_release(aos);
    free(out);
    return 0;
}
