/* Linux benchmark harness. Run the unmodified generated body on a private,
   painted downward-growing stack, with an inaccessible lower guard page. */
#define _GNU_SOURCE
#include <pthread.h>
#include <sys/mman.h>
#include <unistd.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int sirius_program_main(int, char **);
struct Args { int argc; char **argv; int status; };
static void *run(void *opaque) {
    struct Args *args = opaque;
    args->status = sirius_program_main(args->argc, args->argv);
    return NULL;
}
static unsigned char paint(size_t i) { return (unsigned char)(0xa5u ^ i ^ (i >> 8)); }
int main(int argc, char **argv) {
    if (getenv("SIRIUS_STACK_DIRECT")) return sirius_program_main(argc, argv);
    size_t size = 16u * 1024u * 1024u;
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) return 90;
    unsigned char *map = mmap(NULL, size + (size_t)page, PROT_READ | PROT_WRITE,
                              MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (map == MAP_FAILED || mprotect(map, (size_t)page, PROT_NONE)) return 90;
    unsigned char *stack = map + page;
    for (size_t i = 0; i < size; ++i) stack[i] = paint(i);
    pthread_attr_t attr;
    pthread_t thread;
    struct Args args = {argc, argv, 0};
    if (pthread_attr_init(&attr) || pthread_attr_setstack(&attr, stack, size) ||
        pthread_create(&thread, &attr, run, &args) || pthread_attr_destroy(&attr) ||
        pthread_join(thread, NULL)) return 90;
    size_t first = 0;
    while (first < size && stack[first] == paint(first)) ++first;
    fprintf(stderr, "STACK touched_extent=%zu capacity=%zu\n", size - first, size);
    if (munmap(map, size + (size_t)page)) return 90;
    return args.status;
}
