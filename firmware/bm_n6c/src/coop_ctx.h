// coop_ctx.h -- the one arch-specific seam of bm_coop: create a context on
// its own stack, and switch between two contexts. Nothing else.
//
// Two implementations:
//   coop_ctx_host.c  -- POSIX ucontext (desk build, Phase 0)
//   coop_ctx_cm55.c  -- Cortex-M55 callee-saved register swap (N6, Phase 1)
//
// A switch happens ONLY when bm_coop decides a task must wait (queue empty,
// semaphore taken, bm_delay). There is no preemption between bm_core tasks,
// so bm_core code never sees a context switch it did not ask for.
#ifndef COOP_CTX_H
#define COOP_CTX_H

#include <stddef.h>
#include <stdint.h>

#if defined(__arm__)
typedef struct {
    void *sp;   // saved stack pointer; registers live on the stack
} coop_ctx_t;
#else
#include <ucontext.h>
typedef struct {
    ucontext_t uc;
} coop_ctx_t;
#endif

// Prepare ctx so that the first coop_ctx_switch() into it calls entry()
// on [stack, stack+size). entry() must never return.
void coop_ctx_init(coop_ctx_t *ctx, void *stack, size_t size,
                   void (*entry)(void));

// Save the current context into `from` and resume `to`.
void coop_ctx_switch(coop_ctx_t *from, coop_ctx_t *to);

// Milliseconds since an arbitrary epoch, monotonic, wraps at 2^32.
uint32_t coop_port_ms(void);

#endif
