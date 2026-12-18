#ifndef N6_HEAP_H
#define N6_HEAP_H
#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t capacity, in_use, peak, largest_free;
    uint32_t allocs, frees, failures, bad_frees;
} n6_heap_stats_t;

void *bm_malloc(size_t size);
void bm_free(void *ptr);
void n6_heap_get_stats(n6_heap_stats_t *out);
#endif
