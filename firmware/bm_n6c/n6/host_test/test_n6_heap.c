// test_n6_heap.c -- randomized alloc/free against n6_heap.c: no overlap,
// contents survive, everything coalesces back to one block.
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "../n6_heap.h"

#define N 400
int main(void) {
    void *p[N] = {0};
    size_t sz[N] = {0};
    int fails = 0;
    srand(1);
    for (int it = 0; it < 200000; it++) {
        int i = rand() % N;
        if (p[i]) {
            unsigned char *b = p[i];
            for (size_t k = 0; k < sz[i]; k++) {
                if (b[k] != (unsigned char)(i + k)) { fails++; break; }
            }
            bm_free(p[i]);
            p[i] = NULL;
        } else {
            sz[i] = 1 + rand() % ((rand() % 8) ? 128 : 1600);
            p[i] = bm_malloc(sz[i]);
            if (p[i]) {
                if ((uintptr_t)p[i] & 7) fails++;
                for (size_t k = 0; k < sz[i]; k++) ((unsigned char *)p[i])[k] = (unsigned char)(i + k);
            }
        }
    }
    for (int i = 0; i < N; i++) bm_free(p[i]);
    n6_heap_stats_t st;
    n6_heap_get_stats(&st);
    if (st.in_use != 0) fails++;
    if (st.largest_free != st.capacity) fails++;
    if (st.bad_frees) fails++;
    bm_free((char *)(uintptr_t)st.capacity);   // garbage pointer must be refused
    n6_heap_get_stats(&st);
    if (st.bad_frees != 1) fails++;
    printf("allocs=%u frees=%u peak=%u failures=%u largest_free=%u/%u\n", st.allocs, st.frees,
           st.peak, st.failures, st.largest_free, st.capacity);
    printf("VERDICT %s\n", fails ? "FAIL" : "PASS");
    return fails != 0;
}
