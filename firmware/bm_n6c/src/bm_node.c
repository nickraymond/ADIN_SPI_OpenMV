// bm_node.c -- see bm_node.h. The init order is bm_sbc's (runtime.cpp
// lines 520-550 at 49bb06c), which is also the order that worked on the
// AE3 HE core (DESIGN D25: "the init ladder that works is bm_sbc's").

#include <string.h>

#include "bcmp.h"
#include "bm_config.h"
#include "bm_coop.h"
#include "bm_ip.h"
#include "bm_node.h"
#include "bm_service.h"
#include "config_cbor_map_service.h"
#include "configuration.h"
#include "coop_ctx.h"
#include "device.h"
#include "l2.h"
#include "lwip/timeouts.h"
#include "middleware.h"
#include "pubsub.h"
#include "sys_info_service.h"
#include "timer_callback_handler.h"
#include "topology.h"
#include "uart_l2_dev.h"

#define MAX_IDLE_MS 100u

static bool s_up;
static bm_node_stats_t s_st;
static uint32_t s_last_poll_end;

BmErr bm_node_init(const bm_node_cfg_t *cfg) {
    BmErr err = BmOK;
    if (!cfg || s_up) {
        return BmEINVAL;
    }
    config_init();

    DeviceCfg dev = {0};
    dev.node_id = cfg->node_id;
    dev.git_sha = cfg->git_sha;
    dev.device_name = cfg->device_name;
    dev.version_string = cfg->version_string;
    dev.ver_major = 0;
    dev.ver_minor = 1;
    dev.ver_patch = 0;
    device_init(dev);

    NetworkDevice net = uart_l2_dev_get();
    bm_err_check(err, bm_l2_init(net));
    bm_err_check(err, timer_callback_handler_init());
    bm_err_check(err, bm_ip_init());
    bm_err_check(err, bcmp_init(net));
    bm_err_check(err, topology_init(net.trait->num_ports()));
    bm_err_check(err, bm_service_init());
    bm_err_check(err, bm_pubsub_init());
    bm_err_check(err, bm_middleware_init());
    sys_info_service_init();
    config_cbor_map_service_init();
    if (err != BmOK) {
        bm_debug("bm_node: init ladder failed err=%d\n", (int)err);
        return err;
    }
    s_up = true;
    s_last_poll_end = coop_port_ms();
    bm_debug("bm_node: stack initialized node=%016llx\n",
             (unsigned long long)cfg->node_id);
    return BmOK;
}

uint32_t bm_node_poll(void) {
    if (!s_up) {
        return MAX_IDLE_MS;
    }
    uint32_t t0 = coop_port_ms();
    uint32_t gap = t0 - s_last_poll_end;
    if (gap > s_st.max_gap_ms) {
        s_st.max_gap_ms = gap;
    }
    s_st.polls++;

    uart_l2_dev_poll();       // RX frames -> L2 queue (+ push TX)
    sys_check_timeouts();     // lwIP NO_SYS timers (MLD, ND6, reassembly)
    bm_coop_run();            // every bm_core task until all wait again
    uart_l2_dev_poll();       // flush what the tasks just sent

    uint32_t t1 = coop_port_ms();
    if (t1 - t0 > s_st.max_poll_ms) {
        s_st.max_poll_ms = t1 - t0;
    }
    s_last_poll_end = t1;

    uint32_t next = bm_coop_ms_to_next_wake();
    uint32_t lwip_next = sys_timeouts_sleeptime();
    if (lwip_next < next) {
        next = lwip_next;
    }
    if (uart_l2_dev_tx_pending() && next > 1) {
        next = 1;
    }
    return next > MAX_IDLE_MS ? MAX_IDLE_MS : next;
}

void bm_node_get_stats(bm_node_stats_t *out) { *out = s_st; }

void bm_node_reset_gap_stats(void) {
    s_st.max_gap_ms = 0;
    s_st.max_poll_ms = 0;
}
