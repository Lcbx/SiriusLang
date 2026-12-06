#include "soa_kernels.h"
#include "sirius_rewrite_runtime.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static const S_SoaField fields[] = {
    {offsetof(Row, a), sizeof(bool)}, {offsetof(Row, x), sizeof(uint64_t)},
    {offsetof(Row, y), sizeof(uint64_t)}, {offsetof(Row, z), sizeof(bool)}
};
static const S_SoaLayout layout = {sizeof(Row), 4, fields};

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
    S_Array *soa = s_array_make_soa(n, rows, &layout);
    free(rows);
    const Row *a = s_array_at(aos, 0);
    S_SoaColumn x = s_array_soa_column(soa, sizeof(bool), sizeof(uint64_t));
    S_SoaColumn y = s_array_soa_column(soa, sizeof(bool) + sizeof(uint64_t), sizeof(uint64_t));
    assert(x.length == n && y.length == n);
    for (int k = 0; k < 2; ++k) {
        int kind = k ^ reverse;
        clock_t start = clock();
        for (size_t p = 0; p < passes; ++p) {
            if (kind) soa_add(out, x.data, y.data, n);
            else aos_add(out, a, n);
        }
        double add = (double)(clock() - start) / CLOCKS_PER_SEC;
        for (size_t i = 0; i < n; ++i) assert(out[i] == a[i].x + a[i].y);
        uint64_t checksum = 0;
        start = clock();
        for (size_t p = 0; p < passes; ++p)
            checksum += kind ? soa_dot(x.data, y.data, n) : aos_dot(a, n);
        double dot = (double)(clock() - start) / CLOCKS_PER_SEC;
        assert(checksum == expected * (uint64_t)passes);
        printf("%s %.9f %.9f %" PRIu64 "\n", kind ? "soa" : "aos", add, dot, checksum);
    }
    s_array_release(soa);
    s_array_release(aos);
    free(out);
    return 0;
}
