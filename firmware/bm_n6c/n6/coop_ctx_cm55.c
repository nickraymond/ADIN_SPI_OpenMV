// coop_ctx_cm55.c -- coop_ctx.h on Cortex-M55 (ARMv8.1-M, hard-float ABI).
//
// A switch is an ordinary function call, so only the AAPCS callee-saved
// state moves: r4-r11, lr and s16-s31. The caller-saved rest is already
// dead at the call site. On the N6 every switch happens inside the PendSV
// handler (Handler mode, SP = MSP): we point MSP at a task stack and back.
// Higher-priority interrupts that arrive meanwhile stack onto the task
// stack, which is why task stacks carry interrupt headroom (bm_coop min).
//
// MSPLIM: OpenMV/MicroPython leave it 0 (checked in the PR #3247 tree:
// no __set_MSPLIM anywhere), so moving MSP below the main stack does not
// fault. py_bm.c refuses to start if it ever finds MSPLIM != 0.
#include <stdint.h>
#include <string.h>

#include "coop_ctx.h"

// Saved frame, lowest address first (what sp points at after the pushes):
//   s16..s31 (16 words), r4..r11 (8 words), lr (1 word) = 25 words.
#define FRAME_WORDS 25u

__attribute__((naked, noinline)) void coop_ctx_switch(coop_ctx_t *from,
                                                       coop_ctx_t *to) {
    __asm volatile(
        "push   {r4-r11, lr}      \n"
        "vpush  {s16-s31}         \n"
        "mov    r2, sp            \n"
        "str    r2, [r0]          \n"   // from->sp = sp
        "ldr    r2, [r1]          \n"   // sp = to->sp
        "mov    sp, r2            \n"
        "vpop   {s16-s31}         \n"
        "pop    {r4-r11, pc}      \n"); // 'returns' into the other context
}

void coop_ctx_init(coop_ctx_t *ctx, void *stack, size_t size,
                   void (*entry)(void)) {
    uintptr_t top = ((uintptr_t)stack + size) & ~(uintptr_t)7u;  // AAPCS 8 B
    uint32_t *sp = (uint32_t *)top - FRAME_WORDS;
    memset(sp, 0, FRAME_WORDS * 4u);
    sp[FRAME_WORDS - 1] = (uint32_t)(uintptr_t)entry;   // popped into pc
    // After the pops sp == top (8-aligned) when entry() starts.
    ctx->sp = sp;
}
