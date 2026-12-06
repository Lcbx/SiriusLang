/* Time real string construction/release, not just a bare digit loop. */
#include "sirius_rewrite_runtime.h"
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    bool wide = strcmp(argv[1], "wide") == 0;
    if (!wide && strcmp(argv[1], "small") != 0) return 2;
    s_rewrite_init(argc, argv);
    uint64_t state = UINT64_C(0x9e3779b97f4a7c15), checksum = 0;
    for (uint64_t i = 0; i < UINT64_C(2000000); ++i) {
        int64_t value = (int64_t)(i % 65536);
        if (wide) {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            value = (int64_t)(state >> 1);
            if (state & 1) value = -value;
        }
        S_String *s = s_string_from_i64(value);
        checksum = checksum * UINT64_C(31) + s->length
                 + (unsigned char)s->data[0] + (unsigned char)s->data[s->length - 1];
        s_string_release(s);
    }
    printf("%" PRIu64 "\n", checksum);
    return 0;
}
