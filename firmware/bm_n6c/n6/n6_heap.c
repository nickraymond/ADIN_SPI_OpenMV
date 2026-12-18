// n6_heap.c -- bm_malloc/bm_free for the N6: a private first-fit heap in a
// static array, outside MicroPython's GC (assessment risk "bm_core memory
// comes from the GC heap"). Only ever called from the stack's one context
// (the PendSV slot) or before it starts, so it needs no lock.
//
// Block = 8-byte header {size of whole block incl. header, used flag} +
// payload, 8-byte aligned. Free blocks are found by walking; adjacent free
// blocks coalesce on free. bm_core's allocations are small and few; a walk
// over a few hundred blocks per alloc is cheap next to a 1 ms slot.
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "n6_heap.h"

#ifndef BM_N6C_HEAP_BYTES
#define BM_N6C_HEAP_BYTES (256u * 1024u)
#endif

typedef struct {
    uint32_t size;   // whole block, header included, multiple of 8
    uint32_t used;
} Hdr;

static uint64_t s_heap[BM_N6C_HEAP_BYTES / 8];
static n6_heap_stats_t s_st;
static int s_init;

static Hdr *first(void) { return (Hdr *)s_heap; }
static Hdr *next(Hdr *h) { return (Hdr *)((uint8_t *)h + h->size); }
static int in_heap(Hdr *h) {
    return (uint8_t *)h < (uint8_t *)s_heap + sizeof(s_heap);
}

static void init(void) {
    Hdr *h = first();
    h->size = sizeof(s_heap);
    h->used = 0;
    s_st.capacity = sizeof(s_heap);
    s_init = 1;
}

void *bm_malloc(size_t size) {
    if (!s_init) {
        init();
    }
    if (size == 0 || size > sizeof(s_heap)) {
        return NULL;
    }
    uint32_t need = (uint32_t)((size + sizeof(Hdr) + 7u) & ~7u);
    for (Hdr *h = first(); in_heap(h); h = next(h)) {
        if (h->used || h->size < need) {
            continue;
        }
        if (h->size - need >= sizeof(Hdr) + 8u) {   // split
            Hdr *rest = (Hdr *)((uint8_t *)h + need);
            rest->size = h->size - need;
            rest->used = 0;
            h->size = need;
        }
        h->used = 1;
        s_st.in_use += h->size;
        s_st.allocs++;
        if (s_st.in_use > s_st.peak) {
            s_st.peak = s_st.in_use;
        }
        return h + 1;
    }
    s_st.failures++;
    return NULL;
}

void bm_free(void *ptr) {
    if (!ptr) {
        return;
    }
    Hdr *h = (Hdr *)ptr - 1;
    if (!in_heap(h) || (uint8_t *)h < (uint8_t *)s_heap || !h->used) {
        s_st.bad_frees++;
        return;
    }
    h->used = 0;
    s_st.in_use -= h->size;
    s_st.frees++;
    // coalesce forward, then merge with a free predecessor (walk)
    while (in_heap(next(h)) && !next(h)->used) {
        h->size += next(h)->size;
    }
    for (Hdr *p = first(); in_heap(p) && p != h; p = next(p)) {
        if (next(p) == h && !p->used) {
            p->size += h->size;
            break;
        }
    }
}

void n6_heap_get_stats(n6_heap_stats_t *out) {
    if (!s_init) {
        init();
    }
    uint32_t largest = 0;
    for (Hdr *h = first(); in_heap(h); h = next(h)) {
        if (!h->used && h->size > largest) {
            largest = h->size;
        }
    }
    s_st.largest_free = largest;
    *out = s_st;
}
