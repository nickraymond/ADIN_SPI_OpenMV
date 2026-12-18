// bm_coop.h -- cooperative implementation of bm_core's common/bm_os.h.
//
// bm_core is written for an RTOS: six tasks, each `while (1) { wait on a
// queue; handle the event; }`, plus timers and locks. The N6 has no RTOS
// and OpenMV owns PendSV/SVC/SysTick, so bm_coop runs those tasks as
// stackful coroutines inside ONE caller-chosen slot:
//
//   bm_coop_run()   -- resume every task that can make progress until all
//                      are waiting again (or the pass budget is spent).
//
// A task only gives up the CPU inside a bm_os call that would block
// (queue receive/send on empty/full, semaphore take, stream buffer,
// bm_delay). bm_core's loops therefore run unmodified -- no step-function
// refactor, no fork beyond the compile-time lwIP NO_SYS shim.
//
// Rules:
//   * Everything here runs in ONE execution context (desk: main thread;
//     N6: the PendSV dispatch slot). It is not interrupt- or thread-safe.
//   * A bm_os call made from outside a task (init code, the device's RX
//     poll, the Python enqueue drain) never blocks: a wait that would be
//     needed returns the timeout/failure code at once.
#ifndef BM_COOP_H
#define BM_COOP_H

#include <stdbool.h>
#include <stdint.h>

#ifndef BM_COOP_MAX_TASKS
#define BM_COOP_MAX_TASKS 10
#endif

// Minimum stack per task in bytes. bm_core asks in FreeRTOS words
// (1024..2048); bm_coop allocates max(words * 4, this).
#ifndef BM_COOP_MIN_STACK
#define BM_COOP_MIN_STACK 4096u   // desk build passes 16384 (64-bit frames)
#endif

typedef struct {
    uint32_t tasks;            // tasks created
    uint32_t runs;             // bm_coop_run() calls
    uint32_t switches;         // context switches into tasks
    uint32_t budget_hits;      // runs that stopped on the pass budget
    uint32_t timers_fired;     // software timer callbacks run
    uint32_t nonblock_fails;   // waits refused because caller wasn't a task
    uint32_t max_run_ms;       // longest single bm_coop_run()
    uint32_t stack_peak[BM_COOP_MAX_TASKS];   // bytes used, high-water
    uint32_t stack_size[BM_COOP_MAX_TASKS];
    const char *name[BM_COOP_MAX_TASKS];
} bm_coop_stats_t;

// Run all runnable tasks until each waits again. Returns the number of
// context switches made (0 = nothing to do).
uint32_t bm_coop_run(void);

// Milliseconds until the earliest timed wake-up (task deadline or software
// timer), or UINT32_MAX if everything waits on an event only. The caller's
// idle loop uses it to sleep; the N6 uses it to arm the next dispatch.
uint32_t bm_coop_ms_to_next_wake(void);

// True while executing inside a bm_coop task.
bool bm_coop_in_task(void);

// Counter bumped on every state change that could wake a task. A caller
// that pushes work in from outside (device RX, Python ring) calls
// bm_coop_kick() after enqueueing so waiting tasks re-check.
void bm_coop_kick(void);

void bm_coop_get_stats(bm_coop_stats_t *out);

#endif
