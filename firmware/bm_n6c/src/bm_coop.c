// bm_coop.c -- see bm_coop.h. Implements every function in bm_core's
// common/bm_os.h (pinned c77daa8) except bm_malloc/bm_free, which the
// platform supplies (desk: libc; N6: a static heap outside the GC).
//
// Waiting model: one global "epoch" counter is bumped by every operation
// that could unblock someone (queue send/receive, semaphore give, stream
// buffer send/receive, timer start/stop). A waiting task records the epoch
// it saw and an optional deadline; the scheduler resumes it when the epoch
// moved or the deadline passed, and the task re-checks its own condition.
// With <= 10 tasks this costs nothing worth optimizing, and there is no
// per-object waiter list to get wrong.
//
// Semantics mirror bm_freertos.c (FreeRTOS) where bm_core can tell:
//   * bm_semaphore_create = binary, starts EMPTY; bm_mutex_create starts FULL
//   * give on a full binary semaphore fails (BmEPERM)
//   * queue send failure = BmENOMEM, receive/take failure = BmETIMEDOUT
//   * stream buffer receive returns as soon as >= 1 byte is available
//   * timer callbacks run in a dedicated task (FreeRTOS's timer daemon)
//   * higher priority tasks are resumed first within a pass

#include <stdlib.h>
#include <string.h>

#include "bm_coop.h"
#include "bm_os.h"
#include "coop_ctx.h"

#define STACK_PAINT 0xC5u
#define PASS_BUDGET 64u   // passes per bm_coop_run before yielding back

typedef enum { T_FREE = 0, T_READY, T_WAITING, T_DEAD } TaskState;

typedef struct {
    coop_ctx_t ctx;
    BmTask fn;
    void *arg;
    const char *name;
    uint32_t prio;
    TaskState state;
    uint32_t seen_epoch;
    bool timed;
    uint32_t deadline;
    uint8_t *stack;
    uint32_t stack_size;
} CoopTask;

static CoopTask s_tasks[BM_COOP_MAX_TASKS];
static uint32_t s_ntasks;
static CoopTask *s_current;
static coop_ctx_t s_sched_ctx;
static uint32_t s_epoch;
static bm_coop_stats_t s_stats;

static inline uint32_t now_ms(void) { return coop_port_ms(); }

// a - b as signed: deadline comparisons survive tick wrap
static inline int32_t tdiff(uint32_t a, uint32_t b) { return (int32_t)(a - b); }

void bm_coop_kick(void) { s_epoch++; }

bool bm_coop_in_task(void) { return s_current != NULL; }

// ---- task plumbing ------------------------------------------------------

static void task_trampoline(void) {
    CoopTask *t = s_current;
    t->fn(t->arg);
    // A bm_core task function returning is a bug upstream would also hit
    // under FreeRTOS (undefined); park it rather than run off the stack.
    t->state = T_DEAD;
    for (;;) {
        coop_ctx_switch(&t->ctx, &s_sched_ctx);
    }
}

// Park the current task until the epoch moves or (if timed) the deadline.
static void wait_here(bool timed, uint32_t deadline) {
    CoopTask *t = s_current;
    t->state = T_WAITING;
    t->seen_epoch = s_epoch;
    t->timed = timed;
    t->deadline = deadline;
    coop_ctx_switch(&t->ctx, &s_sched_ctx);
}

// Generic blocking helper. try_op() is attempted first; on failure the
// caller waits (if it is a task and timeout allows) and retries.
typedef bool (*TryOp)(void *obj, void *a, void *b);

static bool wait_for(TryOp op, void *obj, void *a, void *b,
                     uint32_t timeout_ms) {
    if (op(obj, a, b)) {
        return true;
    }
    if (timeout_ms == 0) {
        return false;
    }
    if (!s_current) {
        s_stats.nonblock_fails++;
        return false;
    }
    bool forever = (timeout_ms == BM_MAX_DELAY_UINT32);
    uint32_t deadline = now_ms() + timeout_ms;
    for (;;) {
        wait_here(!forever, deadline);
        if (op(obj, a, b)) {
            return true;
        }
        if (!forever && tdiff(now_ms(), deadline) >= 0) {
            return false;
        }
    }
}

static bool task_runnable(const CoopTask *t, uint32_t now) {
    if (t->state == T_READY) {
        return true;
    }
    if (t->state != T_WAITING) {
        return false;
    }
    if (t->seen_epoch != s_epoch) {
        return true;
    }
    return t->timed && tdiff(now, t->deadline) >= 0;
}

static void ensure_timer_task(void);

uint32_t bm_coop_run(void) {
    if (s_current) {
        return 0;   // never re-entered from a task
    }
    ensure_timer_task();
    uint32_t t0 = now_ms();
    uint32_t switches = 0;
    uint32_t pass;
    s_stats.runs++;
    for (pass = 0; pass < PASS_BUDGET; pass++) {
        bool progressed = false;
        // highest priority first; ties in creation order
        bool done[BM_COOP_MAX_TASKS] = {false};
        for (;;) {
            CoopTask *best = NULL;
            uint32_t now = now_ms();
            for (uint32_t i = 0; i < s_ntasks; i++) {
                CoopTask *t = &s_tasks[i];
                if (done[i] || !task_runnable(t, now)) {
                    continue;
                }
                if (!best || t->prio > best->prio) {
                    best = t;
                }
            }
            if (!best) {
                break;
            }
            done[best - s_tasks] = true;
            best->state = T_READY;
            s_current = best;
            s_stats.switches++;
            switches++;
            coop_ctx_switch(&s_sched_ctx, &best->ctx);
            s_current = NULL;
            progressed = true;
        }
        if (!progressed) {
            break;
        }
    }
    if (pass == PASS_BUDGET) {
        s_stats.budget_hits++;
    }
    uint32_t dt = now_ms() - t0;
    if (dt > s_stats.max_run_ms) {
        s_stats.max_run_ms = dt;
    }
    return switches;
}

BmErr bm_task_create(BmTask task, const char *name, uint32_t stack_size,
                     void *arg, uint32_t priority, BmTaskHandle task_handle) {
    if (!task || s_ntasks >= BM_COOP_MAX_TASKS) {
        return BmENOMEM;
    }
    uint32_t bytes = stack_size * 4u;   // FreeRTOS words, as bm_freertos.c
    if (bytes < BM_COOP_MIN_STACK) {
        bytes = BM_COOP_MIN_STACK;
    }
    uint8_t *stack = bm_malloc(bytes);
    if (!stack) {
        return BmENOMEM;
    }
    memset(stack, STACK_PAINT, bytes);
    CoopTask *t = &s_tasks[s_ntasks];
    memset(t, 0, sizeof(*t));
    t->fn = task;
    t->arg = arg;
    t->name = name;
    t->prio = priority;
    t->stack = stack;
    t->stack_size = bytes;
    t->state = T_READY;
    coop_ctx_init(&t->ctx, stack, bytes, task_trampoline);
    if (task_handle) {
        // bm_core passes a pointer-to-handle (FreeRTOS TaskHandle_t *)
        *(BmTaskHandle *)task_handle = t;
    }
    s_stats.name[s_ntasks] = name;
    s_stats.stack_size[s_ntasks] = bytes;
    s_ntasks++;
    s_stats.tasks++;
    s_epoch++;
    return BmOK;
}

void bm_task_delete(BmTaskHandle task_handle) {
    CoopTask *t = task_handle ? (CoopTask *)task_handle : s_current;
    if (!t) {
        return;
    }
    t->state = T_DEAD;   // stack kept: freeing it under ourselves is unsafe
    if (t == s_current) {
        coop_ctx_switch(&t->ctx, &s_sched_ctx);
    }
}

void bm_start_scheduler(void) {
    // The caller's loop owns scheduling (bm_coop_run); nothing to start.
}

void bm_delay(uint32_t ms) {
    if (!s_current) {
        // Outside a task there is nothing to yield to; burn the time so
        // callers' assumptions about elapsed time still hold.
        uint32_t end = now_ms() + ms;
        while (tdiff(now_ms(), end) < 0) {
        }
        return;
    }
    uint32_t deadline = now_ms() + ms;
    do {
        wait_here(true, deadline);
    } while (tdiff(now_ms(), deadline) < 0);
}

// ---- ticks ---------------------------------------------------------------

uint32_t bm_get_tick_count(void) { return now_ms(); }
uint32_t bm_get_tick_count_from_isr(void) { return now_ms(); }
uint32_t bm_ms_to_ticks(uint32_t ms) { return ms; }
uint32_t bm_ticks_to_ms(uint32_t ticks) { return ticks; }

// ---- queues ---------------------------------------------------------------

typedef struct {
    uint32_t len, item, head, count;
    uint8_t *buf;
} CoopQueue;

BmQueue bm_queue_create(uint32_t queue_length, uint32_t item_size) {
    if (queue_length == 0 || item_size == 0) {
        return NULL;
    }
    CoopQueue *q = bm_malloc(sizeof(CoopQueue));
    if (!q) {
        return NULL;
    }
    q->buf = bm_malloc(queue_length * item_size);
    if (!q->buf) {
        bm_free(q);
        return NULL;
    }
    q->len = queue_length;
    q->item = item_size;
    q->head = 0;
    q->count = 0;
    return q;
}

void bm_queue_delete(BmQueue queue) {
    CoopQueue *q = queue;
    if (q) {
        bm_free(q->buf);
        bm_free(q);
    }
}

static bool q_try_recv(void *obj, void *item, void *unused) {
    (void)unused;
    CoopQueue *q = obj;
    if (q->count == 0) {
        return false;
    }
    memcpy(item, &q->buf[q->head * q->item], q->item);
    q->head = (q->head + 1) % q->len;
    q->count--;
    s_epoch++;
    return true;
}

static bool q_try_send(void *obj, void *item, void *front) {
    CoopQueue *q = obj;
    if (q->count == q->len) {
        return false;
    }
    uint32_t slot;
    if (front) {
        q->head = (q->head + q->len - 1) % q->len;
        slot = q->head;
    } else {
        slot = (q->head + q->count) % q->len;
    }
    memcpy(&q->buf[slot * q->item], item, q->item);
    q->count++;
    s_epoch++;
    return true;
}

BmErr bm_queue_receive(BmQueue queue, void *item, uint32_t timeout_ms) {
    if (!queue || !item) {
        return BmETIMEDOUT;
    }
    return wait_for(q_try_recv, queue, item, NULL, timeout_ms) ? BmOK
                                                               : BmETIMEDOUT;
}

BmErr bm_queue_send(BmQueue queue, const void *item, uint32_t timeout_ms) {
    if (!queue || !item) {
        return BmENOMEM;
    }
    return wait_for(q_try_send, queue, (void *)item, NULL, timeout_ms)
               ? BmOK
               : BmENOMEM;
}

BmErr bm_queue_send_to_front_from_isr(BmQueue queue, const void *item) {
    // Not an ISR here: bm_coop is single-context by contract. l2.c only
    // uses this from a device interrupt hook, which our devices don't call.
    if (!queue || !item) {
        return BmENOMEM;
    }
    return q_try_send(queue, (void *)item, (void *)1) ? BmOK : BmENOMEM;
}

// ---- semaphores / mutexes -----------------------------------------------

typedef struct {
    uint32_t count;
} CoopSem;

static BmSemaphore sem_new(uint32_t initial) {
    CoopSem *s = bm_malloc(sizeof(CoopSem));
    if (s) {
        s->count = initial;
    }
    return s;
}

BmSemaphore bm_mutex_create(void) { return sem_new(1); }
BmSemaphore bm_semaphore_create(void) { return sem_new(0); }
void bm_semaphore_delete(BmSemaphore semaphore) { bm_free(semaphore); }

BmErr bm_semaphore_give(BmSemaphore semaphore) {
    CoopSem *s = semaphore;
    if (!s || s->count >= 1) {
        return BmEPERM;
    }
    s->count = 1;
    s_epoch++;
    return BmOK;
}

static bool sem_try_take(void *obj, void *a, void *b) {
    (void)a;
    (void)b;
    CoopSem *s = obj;
    if (s->count == 0) {
        return false;
    }
    s->count = 0;
    return true;
}

BmErr bm_semaphore_take(BmSemaphore semaphore, uint32_t timeout_ms) {
    if (!semaphore) {
        return BmETIMEDOUT;
    }
    return wait_for(sem_try_take, semaphore, NULL, NULL, timeout_ms)
               ? BmOK
               : BmETIMEDOUT;
}

// ---- stream buffers ---------------------------------------------------------

typedef struct {
    uint32_t size, head, count;
    uint8_t *buf;
} CoopStream;

BmBuffer bm_stream_buffer_create(uint32_t max_size) {
    if (max_size == 0) {
        return NULL;
    }
    CoopStream *s = bm_malloc(sizeof(CoopStream));
    if (!s) {
        return NULL;
    }
    s->buf = bm_malloc(max_size);
    if (!s->buf) {
        bm_free(s);
        return NULL;
    }
    s->size = max_size;
    s->head = 0;
    s->count = 0;
    return s;
}

void bm_stream_buffer_delete(BmBuffer buf) {
    CoopStream *s = buf;
    if (s) {
        bm_free(s->buf);
        bm_free(s);
    }
}

typedef struct {
    uint8_t *data;
    uint32_t want;
    uint32_t done;
} StreamOp;

static bool sb_try_send(void *obj, void *a, void *b) {
    (void)b;
    CoopStream *s = obj;
    StreamOp *op = a;
    while (op->done < op->want && s->count < s->size) {
        s->buf[(s->head + s->count) % s->size] = op->data[op->done++];
        s->count++;
    }
    s_epoch++;
    return op->done == op->want;
}

static bool sb_try_recv(void *obj, void *a, void *b) {
    (void)b;
    CoopStream *s = obj;
    StreamOp *op = a;
    if (s->count == 0) {
        return false;
    }
    while (op->done < op->want && s->count > 0) {
        op->data[op->done++] = s->buf[s->head];
        s->head = (s->head + 1) % s->size;
        s->count--;
    }
    s_epoch++;
    return true;
}

BmErr bm_stream_buffer_send(BmBuffer buf, uint8_t *data, uint32_t size,
                            uint32_t timeout_ms) {
    if (!buf) {
        return BmEINVAL;
    }
    StreamOp op = {data, size, 0};
    wait_for(sb_try_send, buf, &op, NULL, timeout_ms);
    return BmOK;   // FreeRTOS wrapper also ignores the byte count
}

BmErr bm_stream_buffer_receive(BmBuffer buf, uint8_t *data, uint32_t *size,
                               uint32_t timeout_ms) {
    if (!buf || !size) {
        return BmEINVAL;
    }
    StreamOp op = {data, *size, 0};
    wait_for(sb_try_recv, buf, &op, NULL, timeout_ms);
    *size = op.done;
    return BmOK;
}

// ---- software timers ------------------------------------------------------

typedef struct CoopTimer {
    struct CoopTimer *next;
    BmTimerCallback cb;
    void *id;
    const char *name;
    uint32_t period;
    uint32_t expiry;
    bool auto_reload;
    bool active;
} CoopTimer;

static CoopTimer *s_timers;
static bool s_timer_task_made;

BmTimer bm_timer_create(const char *name, uint32_t period_ms, bool auto_reload,
                        void *timer_id, BmTimerCallback cb) {
    if (period_ms == 0 || !cb) {
        return NULL;   // FreeRTOS refuses a zero period too
    }
    CoopTimer *t = bm_malloc(sizeof(CoopTimer));
    if (!t) {
        return NULL;
    }
    memset(t, 0, sizeof(*t));
    t->cb = cb;
    t->id = timer_id;
    t->name = name;
    t->period = period_ms;
    t->auto_reload = auto_reload;
    t->next = s_timers;
    s_timers = t;
    return t;
}

void bm_timer_delete(BmTimer timer, uint32_t timeout_ms) {
    (void)timeout_ms;
    for (CoopTimer **pp = &s_timers; *pp; pp = &(*pp)->next) {
        if (*pp == timer) {
            *pp = ((CoopTimer *)timer)->next;
            bm_free(timer);
            s_epoch++;
            return;
        }
    }
}

static BmErr timer_arm(BmTimer timer) {
    CoopTimer *t = timer;
    if (!t) {
        return BmETIMEDOUT;
    }
    t->expiry = now_ms() + t->period;
    t->active = true;
    s_epoch++;
    return BmOK;
}

BmErr bm_timer_reset(BmTimer timer, uint32_t timeout_ms) {
    (void)timeout_ms;
    return timer_arm(timer);
}

BmErr bm_timer_start(BmTimer timer, uint32_t timeout_ms) {
    (void)timeout_ms;
    return timer_arm(timer);
}

BmErr bm_timer_stop(BmTimer timer, uint32_t timeout_ms) {
    (void)timeout_ms;
    CoopTimer *t = timer;
    if (!t) {
        return BmETIMEDOUT;
    }
    t->active = false;
    s_epoch++;
    return BmOK;
}

BmErr bm_timer_change_period(BmTimer timer, uint32_t period_ms,
                             uint32_t timeout_ms) {
    (void)timeout_ms;
    CoopTimer *t = timer;
    if (!t || period_ms == 0) {
        return BmETIMEDOUT;
    }
    // xTimerChangePeriod also starts a dormant timer
    t->period = period_ms;
    return timer_arm(timer);
}

BmErr bm_timer_is_timer_active(BmTimer timer) {
    CoopTimer *t = timer;
    return (t && t->active) ? BmOK : BmETIME;
}

uint32_t bm_timer_get_id(BmTimer timer) {
    CoopTimer *t = timer;
    return t ? (uint32_t)(uintptr_t)t->id : 0;
}

// The timer "daemon": fires due timers, then sleeps to the next expiry.
static void timer_task(void *arg) {
    (void)arg;
    for (;;) {
        uint32_t now = now_ms();
        bool fired = false;
        for (CoopTimer *t = s_timers; t; t = t->next) {
            if (!t->active || tdiff(now, t->expiry) < 0) {
                continue;
            }
            if (t->auto_reload) {
                t->expiry += t->period;
                if (tdiff(now, t->expiry) >= 0) {
                    t->expiry = now + t->period;   // fell behind: no burst
                }
            } else {
                t->active = false;
            }
            s_stats.timers_fired++;
            t->cb(t);
            fired = true;
            break;   // callbacks may edit the list: restart the scan
        }
        if (fired) {
            continue;
        }
        bool any = false;
        uint32_t next = 0;
        for (CoopTimer *t = s_timers; t; t = t->next) {
            if (t->active && (!any || tdiff(t->expiry, next) < 0)) {
                next = t->expiry;
                any = true;
            }
        }
        wait_here(any, next);
    }
}

static void ensure_timer_task(void) {
    if (!s_timer_task_made) {
        s_timer_task_made = true;
        // FreeRTOS's timer daemon usually sits at the top priority
        bm_task_create(timer_task, "bm_timers", 1024, NULL, 31, NULL);
    }
}

uint32_t bm_coop_ms_to_next_wake(void) {
    uint32_t now = now_ms();
    uint32_t best = UINT32_MAX;
    for (uint32_t i = 0; i < s_ntasks; i++) {
        CoopTask *t = &s_tasks[i];
        if (task_runnable(t, now)) {
            return 0;
        }
        if (t->state == T_WAITING && t->timed) {
            uint32_t d = (uint32_t)tdiff(t->deadline, now);
            if (d < best) {
                best = d;
            }
        }
    }
    return best;
}

void bm_coop_get_stats(bm_coop_stats_t *out) {
    for (uint32_t i = 0; i < s_ntasks; i++) {
        // stacks grow down: untouched paint is at the low end
        uint32_t untouched = 0;
        while (untouched < s_tasks[i].stack_size &&
               s_tasks[i].stack[untouched] == STACK_PAINT) {
            untouched++;
        }
        s_stats.stack_peak[i] = s_tasks[i].stack_size - untouched;
    }
    *out = s_stats;
}
