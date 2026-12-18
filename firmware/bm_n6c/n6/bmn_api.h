// bmn_api.h -- the ONLY symbols the N6 stack blob exports (everything else
// inside bm_n6c_stack.o is localized at partial link, see Makefile.n6).
// Called from py_bm.c (the OpenMV `bm` module). Threading contract:
//   * bmn_init/bmn_poll/bmn_pub/bmn_sub/bmn_spotter_log run ONLY in the
//     stack slot (PendSV), or before the slot is started.
//   * bmn_get_stats/bmn_log_read may be called from thread mode with
//     PendSV masked (py_bm.c does MICROPY_PY_PENDSV_ENTER around them).
// The blob imports from py_bm.c: bm_n6c_link_read/bm_n6c_link_write
// (UART3 hooks) and bm_n6c_now_ms (mp_hal_ticks_ms).
#ifndef BMN_API_H
#define BMN_API_H

#include <stddef.h>
#include <stdint.h>

#define BMN_MAX_NEIGHBORS 8

typedef void (*bmn_rx_cb_t)(uint64_t node, const char *topic, uint16_t tlen,
                            const uint8_t *data, uint16_t dlen, uint8_t type,
                            uint8_t version);

typedef struct {
    // node
    uint32_t up, polls, max_poll_ms, max_gap_ms;
    // coop
    uint32_t tasks, switches, timers_fired, budget_hits, nonblock_fails;
    uint32_t stack_peak_max;   // worst task stack use, bytes
    uint32_t stack_size_min;   // smallest task stack, bytes
    // uart_l2
    uint32_t rx_bytes, rx_frames, rx_bad_frames, rx_overruns;
    uint32_t tx_frames, tx_bytes, tx_dropped, tx_ring_peak;
    // heap
    uint32_t heap_capacity, heap_in_use, heap_peak, heap_failures;
    // neighbors (heartbeat-discovered)
    uint32_t n_neighbors;
    uint64_t neighbors[BMN_MAX_NEIGHBORS];
    // log ring
    uint32_t log_dropped;
    uint32_t fatal;            // nonzero once the stack has parked itself
} bmn_stats_t;

int bmn_init(uint64_t node_id, const char *device_name,
             const char *version_string);
uint32_t bmn_poll(void);   // ms until the slot should run again
int bmn_pub(const char *topic, uint16_t tlen, const void *data,
            uint16_t dlen, uint8_t type, uint8_t version);
int bmn_sub(const char *topic, uint16_t tlen, bmn_rx_cb_t cb);
int bmn_spotter_log(const char *text, const char *file_name);
void bmn_get_stats(bmn_stats_t *out);
void bmn_reset_gap(void);
size_t bmn_log_read(char *buf, size_t max);

// TFTP read server on the udp/<node id> tunnel (src/bm_tftp_tun.h).
// Started by bmn_init (400 ms resend, 15 retries). Files are buffers the
// caller keeps alive; call with PendSV masked (the slot must not run).
typedef struct {
    uint32_t tun_rx, tun_bad, tun_tx, tun_tx_fail;
    uint32_t done, aborted, retx, bad, busy, files;
    uint32_t last_bytes, last_ms, timeout_ms, max_retries;
} bmn_tftp_stats_t;
int bmn_tftp_file(const char *name, uint16_t nlen, const uint8_t *data,
                  uint32_t len);   // data NULL removes; -16 busy, -28 full
void bmn_tftp_clear(void);
int bmn_tftp_config(uint32_t timeout_ms, uint8_t retries);
void bmn_tftp_get_stats(bmn_tftp_stats_t *out);

// imported from the firmware side (py_bm.c)
size_t bm_n6c_link_read(uint8_t *buf, size_t max);
size_t bm_n6c_link_write(const uint8_t *buf, size_t len);
uint32_t bm_n6c_now_ms(void);

#endif
