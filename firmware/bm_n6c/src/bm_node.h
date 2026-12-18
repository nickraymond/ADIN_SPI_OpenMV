// bm_node.h -- bm_core node bring-up + the one poll entry point.
//
//   bm_node_init(cfg)  -- the bm_sbc init ladder (runtime.cpp, pinned
//                         49bb06c) over the uart_l2 device
//   bm_node_poll()     -- one dispatch slot: link RX -> lwIP timers ->
//                         bm_coop tasks -> link TX. Desk: called from the
//                         main loop. N6: called from the PendSV slot.
#ifndef BM_NODE_H
#define BM_NODE_H

#include <stdint.h>

#include "util.h"

typedef struct {
    uint64_t node_id;
    const char *device_name;
    const char *version_string;
    uint32_t git_sha;
} bm_node_cfg_t;

BmErr bm_node_init(const bm_node_cfg_t *cfg);

// Returns the number of milliseconds until the stack next needs a slot
// (0 = call again now; capped at 100 ms so lwIP timers stay serviced).
uint32_t bm_node_poll(void);

typedef struct {
    uint32_t polls;
    uint32_t max_poll_ms;    // longest single bm_node_poll()
    uint32_t max_gap_ms;     // longest time between two polls (dispatch lag)
} bm_node_stats_t;

void bm_node_get_stats(bm_node_stats_t *out);
void bm_node_reset_gap_stats(void);

#endif
