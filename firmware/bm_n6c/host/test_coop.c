// test_coop.c -- host unit tests for bm_coop.c (the bm_os.h semantics
// bm_core relies on). make -f Makefile.host test
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bm_coop.h"
#include "bm_os.h"
#include "coop_ctx.h"

void *bm_malloc(size_t size) { return malloc(size); }
void bm_free(void *ptr) { free(ptr); }

static int s_fails, s_checks;
#define CHECK(c)                                                             \
    do {                                                                     \
        s_checks++;                                                          \
        if (!(c)) {                                                          \
            s_fails++;                                                       \
            printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c);               \
        }                                                                    \
    } while (0)

static void run_for(uint32_t ms) {
    uint32_t end = coop_port_ms() + ms;
    while ((int32_t)(coop_port_ms() - end) < 0) {
        bm_coop_run();
    }
}

// ---- queue: FIFO, blocking receive wakes on send, send-to-front -------
static BmQueue q;
static int got[8], ngot;
static void consumer(void *a) {
    (void)a;
    for (;;) {
        int v;
        if (bm_queue_receive(q, &v, UINT32_MAX) == BmOK) {
            got[ngot++] = v;
        }
    }
}

// ---- semaphore: binary starts empty, mutex starts full -----------------
static BmSemaphore sem, mtx;
static int sem_taken;
static BmErr sem_timeout_res = BmOK;
static uint32_t sem_wait_ms;
static void sem_task(void *a) {
    (void)a;
    uint32_t t0 = coop_port_ms();
    sem_timeout_res = bm_semaphore_take(sem, 50);   // nobody gives: times out
    sem_wait_ms = coop_port_ms() - t0;
    if (bm_semaphore_take(sem, UINT32_MAX) == BmOK) {
        sem_taken = 1;
    }
    for (;;) {
        bm_delay(1000);
    }
}

// ---- timers: one-shot fires once, auto-reload repeats, stop stops -------
static int oneshot_n, auto_n;
static void oneshot_cb(BmTimer t) { (void)t; oneshot_n++; }
static void auto_cb(BmTimer t) { (void)t; auto_n++; }

// ---- priority: higher runs first when both are ready -------------------
static char order[4];
static int norder;
static void lo_task(void *a) { (void)a; order[norder++] = 'L'; for (;;) bm_delay(1000); }
static void hi_task(void *a) { (void)a; order[norder++] = 'H'; for (;;) bm_delay(1000); }

// ---- stream buffer: receive returns what's there --------------------------
static BmBuffer sb;
static uint8_t sb_out[16];
static uint32_t sb_n;
static void sb_task(void *a) {
    (void)a;
    uint32_t n = sizeof(sb_out);
    bm_stream_buffer_receive(sb, sb_out, &n, UINT32_MAX);
    sb_n = n;
    for (;;) bm_delay(1000);
}

// ---- delay: sleeps at least the asked time -------------------------------
static uint32_t delay_measured;
static void delay_task(void *a) {
    (void)a;
    uint32_t t0 = coop_port_ms();
    bm_delay(30);
    delay_measured = coop_port_ms() - t0;
    for (;;) bm_delay(1000);
}

int main(void) {
    // queue
    q = bm_queue_create(4, sizeof(int));
    CHECK(bm_task_create(consumer, "consumer", 1024, NULL, 5, NULL) == BmOK);
    for (int i = 1; i <= 4; i++) {
        CHECK(bm_queue_send(q, &i, 0) == BmOK);
    }
    int five = 5;
    CHECK(bm_queue_send(q, &five, 10) == BmENOMEM);   // full, not a task
    bm_coop_run();
    CHECK(ngot == 4 && got[0] == 1 && got[3] == 4);
    int a = 10, b = 20;
    bm_queue_send(q, &a, 0);
    bm_queue_send_to_front_from_isr(q, &b);
    bm_coop_run();
    CHECK(ngot == 6 && got[4] == 20 && got[5] == 10);
    int dummy;
    CHECK(bm_queue_receive(q, &dummy, 100) == BmETIMEDOUT);   // outside task

    // semaphores
    sem = bm_semaphore_create();
    mtx = bm_mutex_create();
    CHECK(bm_semaphore_take(mtx, 0) == BmOK);   // mutex starts available
    CHECK(bm_semaphore_take(mtx, 0) == BmETIMEDOUT);
    CHECK(bm_semaphore_give(mtx) == BmOK);
    CHECK(bm_semaphore_give(mtx) == BmEPERM);   // already full
    CHECK(bm_semaphore_take(sem, 0) == BmETIMEDOUT);   // binary starts empty
    bm_task_create(sem_task, "sem", 1024, NULL, 5, NULL);
    run_for(80);
    CHECK(sem_timeout_res == BmETIMEDOUT);
    CHECK(sem_wait_ms >= 50 && sem_wait_ms < 70);
    CHECK(!sem_taken);
    bm_semaphore_give(sem);
    bm_coop_run();
    CHECK(sem_taken);

    // timers
    BmTimer t1 = bm_timer_create("one", 20, false, (void *)7, oneshot_cb);
    BmTimer t2 = bm_timer_create("auto", 10, true, NULL, auto_cb);
    CHECK(bm_timer_get_id(t1) == 7);
    CHECK(bm_timer_is_timer_active(t1) == BmETIME);
    bm_timer_start(t1, 0);
    bm_timer_start(t2, 0);
    CHECK(bm_timer_is_timer_active(t2) == BmOK);
    run_for(105);
    CHECK(oneshot_n == 1);
    CHECK(auto_n >= 9 && auto_n <= 11);
    bm_timer_stop(t2, 0);
    int was = auto_n;
    run_for(40);
    CHECK(auto_n == was);
    CHECK(bm_timer_is_timer_active(t1) == BmETIME);
    CHECK(bm_coop_ms_to_next_wake() > 0);

    // priority
    bm_task_create(lo_task, "lo", 512, NULL, 1, NULL);
    bm_task_create(hi_task, "hi", 512, NULL, 9, NULL);
    bm_coop_run();
    CHECK(norder == 2 && order[0] == 'H' && order[1] == 'L');

    // stream buffer
    sb = bm_stream_buffer_create(8);
    bm_task_create(sb_task, "sb", 512, NULL, 5, NULL);
    bm_coop_run();
    CHECK(sb_n == 0);
    bm_stream_buffer_send(sb, (uint8_t *)"abc", 3, 0);
    bm_coop_run();
    CHECK(sb_n == 3 && memcmp(sb_out, "abc", 3) == 0);

    // delay
    bm_task_create(delay_task, "delay", 512, NULL, 5, NULL);
    run_for(50);
    CHECK(delay_measured >= 30 && delay_measured < 45);

    bm_coop_stats_t st;
    bm_coop_get_stats(&st);
    CHECK(st.nonblock_fails >= 2);   // the two outside-task waits above
    CHECK(st.budget_hits == 0);
    printf("%d/%d checks passed, %u tasks, %u switches\n", s_checks - s_fails,
           s_checks, st.tasks, st.switches);
    printf("VERDICT %s\n", s_fails ? "FAIL" : "PASS");
    return s_fails ? 1 : 0;
}
