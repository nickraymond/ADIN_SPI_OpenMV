// coop_ctx_host.c -- desk implementation of coop_ctx.h on POSIX ucontext.
#define _GNU_SOURCE
#include <stdlib.h>
#include <time.h>

#include "coop_ctx.h"

void coop_ctx_init(coop_ctx_t *ctx, void *stack, size_t size,
                   void (*entry)(void)) {
    getcontext(&ctx->uc);
    ctx->uc.uc_stack.ss_sp = stack;
    ctx->uc.uc_stack.ss_size = size;
    ctx->uc.uc_link = NULL;   // entry() never returns (bm_coop traps it)
    makecontext(&ctx->uc, entry, 0);
}

void coop_ctx_switch(coop_ctx_t *from, coop_ctx_t *to) {
    if (swapcontext(&from->uc, &to->uc) != 0) {
        abort();
    }
}

uint32_t coop_port_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)((uint64_t)ts.tv_sec * 1000u + ts.tv_nsec / 1000000u);
}
