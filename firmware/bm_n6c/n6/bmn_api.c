// bmn_api.c -- see bmn_api.h. Glue between the `bm` Python module and the
// bm_core node: platform hooks for the blob (clock, log ring, fatal, rand,
// lwIP sys_now) plus the exported bmn_* calls.
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "bm_config.h"
#include "bm_coop.h"
#include "bm_node.h"
#include "bm_tftp_tun.h"
#include "bmn_api.h"
#include "coop_ctx.h"
#include "messages/neighbors.h"
#include "n6_heap.h"
#include "pubsub.h"
#include "spotter.h"
#include "uart_l2_dev.h"

// ---- platform hooks used inside the blob ---------------------------------

uint32_t coop_port_ms(void) { return bm_n6c_now_ms(); }
uint32_t sys_now(void) { return bm_n6c_now_ms(); }   // our lwIP's clock

static uint32_t s_rand = 0x2545F491u;
unsigned int bm_n6c_rand(void) {
    s_rand ^= s_rand << 13;
    s_rand ^= s_rand >> 17;
    s_rand ^= s_rand << 5;
    return s_rand;
}

#define LOG_RING 8192u
static char s_log[LOG_RING];
static uint32_t s_log_head, s_log_count, s_log_dropped;
static volatile uint32_t s_fatal;

void bm_n6c_log(const char *fmt, ...) {
    char line[200];
    int n = snprintf(line, sizeof(line), "[%lu] ",
                     (unsigned long)bm_n6c_now_ms());
    va_list ap;
    va_start(ap, fmt);
    int m = vsnprintf(line + n, sizeof(line) - (size_t)n, fmt, ap);
    va_end(ap);
    size_t len = (size_t)n + (m < 0 ? 0 : (size_t)m);
    if (len > sizeof(line) - 2) {
        len = sizeof(line) - 2;
    }
    if (len == 0 || line[len - 1] != '\n') {
        line[len++] = '\n';
    }
    if (s_log_count + len > LOG_RING) {   // drop the line, keep the old
        s_log_dropped++;
        return;
    }
    for (size_t i = 0; i < len; i++) {
        s_log[(s_log_head + s_log_count + i) % LOG_RING] = line[i];
    }
    s_log_count += (uint32_t)len;
}

// The stack's zero-init state lives in .bm_n6c_bss (see n6/partial.ld),
// which the firmware places in DRAM with NOLOAD: nothing zeroes it at boot.
// Zero it once per hard boot, before any other stack code runs. The flag is
// forced into .data so it is 0 after every hard boot (copied from flash) and
// survives a soft reset, like the stack state itself.
extern char _bm_n6c_bss_start[], _bm_n6c_bss_end[];
static volatile uint32_t s_bss_zeroed __attribute__((section(".data.bmn_bss_zeroed"))) = 0;

static void bss_zero_once(void) {
    if (s_bss_zeroed != 0x424d4e36u) {
        memset(_bm_n6c_bss_start, 0, (size_t)(_bm_n6c_bss_end - _bm_n6c_bss_start));
        s_bss_zeroed = 0x424d4e36u;
    }
}

size_t bmn_log_read(char *buf, size_t max) {
    bss_zero_once();
    size_t n = 0;
    while (n < max && s_log_count) {
        buf[n++] = s_log[s_log_head];
        s_log_head = (s_log_head + 1) % LOG_RING;
        s_log_count--;
    }
    return n;
}

void bm_n6c_fatal(const char *what, const char *file, int line) {
    bm_n6c_log("FATAL %s at %s:%d -- stack parked", what, file, line);
    s_fatal = 1;
    // Park the current coroutine forever without taking the firmware
    // down: from inside a task, wait on nothing; outside, just return and
    // let bmn_poll() refuse to run again.
    while (bm_coop_in_task()) {
        bm_delay(1000000u);
    }
}

// ---- neighbors -------------------------------------------------------------

static uint64_t s_nb[BMN_MAX_NEIGHBORS];
static uint32_t s_nb_n;

static void on_neighbor(bool up, BcmpNeighbor *nb) {
    bm_n6c_log("NEIGHBOR_%s node=%016llx port=%u", up ? "UP" : "DOWN",
               (unsigned long long)nb->node_id, (unsigned)nb->port);
    uint32_t i;
    for (i = 0; i < s_nb_n && s_nb[i] != nb->node_id; i++) {
    }
    if (up && i == s_nb_n && s_nb_n < BMN_MAX_NEIGHBORS) {
        s_nb[s_nb_n++] = nb->node_id;
    } else if (!up && i < s_nb_n) {
        s_nb[i] = s_nb[--s_nb_n];
    }
}

// ---- exported -----------------------------------------------------------------

static int s_up;

int bmn_init(uint64_t node_id, const char *device_name,
             const char *version_string) {
    bss_zero_once();
    if (s_up) {
        return 0;
    }
    bm_node_cfg_t cfg = {
        .node_id = node_id,
        .device_name = device_name,
        .version_string = version_string,
        .git_sha = 0,
    };
    BmErr err = bm_node_init(&cfg);
    if (err != BmOK) {
        return -(int)err;
    }
    bcmp_neighbor_register_discovery_callback(on_neighbor);
    // The Spotter's client allows only 4 retries per WHOLE transfer, so the
    // node resends well before the Spotter's own ~1 s timer (as n6_bm_node.py).
    int t = bm_tftp_tun_start(400, 15);
    if (t != 0) {
        return -100 + t;
    }
    s_up = 1;
    return 0;
}

int bmn_tftp_file(const char *name, uint16_t nlen, const uint8_t *data,
                  uint32_t len) {
    if (!s_up || s_fatal) {
        return -1;
    }
    return bm_tftp_tun_file(name, nlen, data, len);
}

void bmn_tftp_clear(void) {
    bss_zero_once();
    if (s_up) {
        bm_tftp_tun_clear();
    }
}

int bmn_tftp_config(uint32_t timeout_ms, uint8_t retries) {
    if (!s_up || s_fatal) {
        return -1;
    }
    return bm_tftp_tun_start(timeout_ms, retries);
}

void bmn_tftp_get_stats(bmn_tftp_stats_t *o) {
    bss_zero_once();
    memset(o, 0, sizeof(*o));
    if (!s_up) {
        return;
    }
    bm_tftp_tun_stats_t t;
    bm_tftp_tun_get_stats(&t);
    o->tun_rx = t.tun_rx;
    o->tun_bad = t.tun_bad;
    o->tun_tx = t.tun_tx;
    o->tun_tx_fail = t.tun_tx_fail;
    o->done = t.done;
    o->aborted = t.aborted;
    o->retx = t.retx;
    o->bad = t.bad;
    o->busy = t.busy;
    o->files = t.files;
    o->last_bytes = t.last_bytes;
    o->last_ms = t.last_ms;
    o->timeout_ms = t.timeout_ms;
    o->max_retries = t.max_retries;
}

// Unwind point for a fatal error raised outside a task (in the slot's own
// context): bmn_poll() returns instead of the firmware running on into an
// assert's undefined aftermath. GCC builtins: no libc setjmp needed.
static void *s_unwind[5];
static int s_in_poll;

void bmn_unwind(void) __attribute__((noreturn));
void bmn_unwind(void) {
    if (s_in_poll) {
        __builtin_longjmp(s_unwind, 1);
    }
    for (;;) {   // fatal before the slot ever ran (init): nothing to unwind to
    }
}

uint32_t bmn_poll(void) {
    if (!s_up || s_fatal) {
        return 100;
    }
    if (__builtin_setjmp(s_unwind)) {
        s_in_poll = 0;
        return 100;
    }
    s_in_poll = 1;
    uint32_t next = bm_node_poll();
    s_in_poll = 0;
    return next;
}

int bmn_pub(const char *topic, uint16_t tlen, const void *data, uint16_t dlen,
            uint8_t type, uint8_t version) {
    if (!s_up || s_fatal) {
        return -1;
    }
    return bm_pub_wl(topic, tlen, data, dlen, type, version) == BmOK ? 0 : -2;
}

int bmn_sub(const char *topic, uint16_t tlen, bmn_rx_cb_t cb) {
    if (!s_up || s_fatal) {
        return -1;
    }
    return bm_sub_wl(topic, tlen, (BmPubSubCb)cb) == BmOK ? 0 : -2;
}

int bmn_spotter_log(const char *text, const char *file_name) {
    if (!s_up || s_fatal) {
        return -1;
    }
    return spotter_log(0, file_name, USE_TIMESTAMP, "%s", text) == BmOK ? 0
                                                                        : -2;
}

void bmn_reset_gap(void) { bm_node_reset_gap_stats(); }

void bmn_get_stats(bmn_stats_t *o) {
    bss_zero_once();
    memset(o, 0, sizeof(*o));
    bm_node_stats_t ns;
    bm_coop_stats_t cs;
    uart_l2_stats_t us;
    n6_heap_stats_t hs;
    bm_node_get_stats(&ns);
    bm_coop_get_stats(&cs);
    uart_l2_dev_get_stats(&us);
    n6_heap_get_stats(&hs);
    o->up = (uint32_t)s_up;
    o->polls = ns.polls;
    o->max_poll_ms = ns.max_poll_ms;
    o->max_gap_ms = ns.max_gap_ms;
    o->tasks = cs.tasks;
    o->switches = cs.switches;
    o->timers_fired = cs.timers_fired;
    o->budget_hits = cs.budget_hits;
    o->nonblock_fails = cs.nonblock_fails;
    o->stack_size_min = UINT32_MAX;
    for (uint32_t i = 0; i < cs.tasks && i < BM_COOP_MAX_TASKS; i++) {
        if (cs.stack_peak[i] > o->stack_peak_max) {
            o->stack_peak_max = cs.stack_peak[i];
        }
        if (cs.stack_size[i] < o->stack_size_min) {
            o->stack_size_min = cs.stack_size[i];
        }
    }
    o->rx_bytes = us.rx_bytes;
    o->rx_frames = us.rx_frames;
    o->rx_bad_frames = us.rx_bad_frames;
    o->rx_overruns = us.rx_overruns;
    o->tx_frames = us.tx_frames;
    o->tx_bytes = us.tx_bytes;
    o->tx_dropped = us.tx_dropped;
    o->tx_ring_peak = us.tx_ring_peak;
    o->heap_capacity = hs.capacity;
    o->heap_in_use = hs.in_use;
    o->heap_peak = hs.peak;
    o->heap_failures = hs.failures;
    o->n_neighbors = s_nb_n;
    memcpy(o->neighbors, s_nb, sizeof(s_nb));
    o->log_dropped = s_log_dropped;
    o->fatal = s_fatal;
}
