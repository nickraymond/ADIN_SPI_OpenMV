// main_host.c -- Phase 0 desk node: bm_core on bm_coop, single thread,
// talking uart_l2 over a pty. It plays the same script as bm_sbc's
// multinode app so the two can be run against each other:
//
//   * logs NEIGHBOR_UP/DOWN, subscribes "bm_sbc/test" and logs PUBSUB_RX
//   * 3 s after start: multicast BCMP ping + one pub on "bm_sbc/test"
//   * --pubs N: then N more pubs, one per --pub-ms, numbered (loss check)
//   * every 5 s and at exit: one STATS line (coop, node, uart counters)
//
// Usage:
//   bm_n6c_host --node-id 0xbe9c00000000c001 --pty /tmp/n6c.pty [--run-s 30]
//               [--pcap out.pcap] [--pubs 100 --pub-ms 50]
// --pty creates a pty pair and symlinks the slave at the given path, so the
// partner (bm_sbc --uart <path>) can open it.

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <pty.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "bm_config.h"
#include "bm_coop.h"
#include "bm_node.h"
#include "bm_tftp_tun.h"
#include "coop_ctx.h"
#include "device.h"
#include "l2.h"
#include "messages/neighbors.h"
#include "messages/ping.h"
#include "pcap.h"
#include "pubsub.h"
#include "sys_info_service.h"
#include "sys_info_svc_reply_msg.h"
#include "topology.h"
#include "uart_l2_dev.h"
#include "util.h"

static int s_fd = -1;
static FILE *s_pcap;
static uint32_t s_t0;
static uint32_t s_rx_pubs, s_rx_seq_gaps, s_last_seq;
static bool s_seen_seq;

// ---- platform hooks --------------------------------------------------------

void *bm_malloc(size_t size) { return malloc(size); }
void bm_free(void *ptr) { free(ptr); }

uint32_t sys_now(void) { return coop_port_ms(); }   // lwIP NO_SYS clock

void bm_n6c_log(const char *fmt, ...) {
    printf("[%7.3f] ", (coop_port_ms() - s_t0) / 1000.0);
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    size_t n = strlen(fmt);
    if (n == 0 || fmt[n - 1] != '\n') {
        putchar('\n');
    }
    fflush(stdout);
}

size_t bm_n6c_link_read(uint8_t *buf, size_t max) {
    ssize_t n = read(s_fd, buf, max);
    return n > 0 ? (size_t)n : 0;
}

size_t bm_n6c_link_write(const uint8_t *buf, size_t len) {
    ssize_t n = write(s_fd, buf, len);
    return n > 0 ? (size_t)n : 0;
}

// ---- P2: TFTP over the udp/<node> tunnel ---------------------------------------
// --tftp-serve N: serve "rand.bin" (N bytes of pattern) on our tunnel topic.
// --tftp-get ID --tftp-bytes N: after the neighbor is up, pull rand.bin from
//   node ID and check every byte against the pattern. --drop-pct P drops P %
//   of the tunnel packets we receive (exercises the retransmit paths).

static uint8_t pattern_byte(uint32_t i) {
    return (uint8_t)((i * 2654435761u) >> 13);
}
static uint32_t s_get_bad, s_get_bytes;

static int get_write(void *ctx, uint32_t off, const uint8_t *d, uint16_t len) {
    (void)ctx;
    for (uint16_t k = 0; k < len; k++) {
        if (d[k] != pattern_byte(off + k)) {
            s_get_bad++;
        }
    }
    if (off + len > s_get_bytes) {
        s_get_bytes = off + len;
    }
    return len;
}

// ---- app ---------------------------------------------------------------------

static uint64_t s_partner;

static void on_neighbor(bool discovered, BcmpNeighbor *nb) {
    if (discovered && !s_partner) {
        s_partner = nb->node_id;
    }
    bm_n6c_log("NEIGHBOR_%s node=%016" PRIx64 " port=%u",
               discovered ? "UP" : "DOWN", nb->node_id, (unsigned)nb->port);
}

static void on_pub(uint64_t node, const char *topic, uint16_t topic_len,
                   const uint8_t *data, uint16_t data_len, uint8_t type,
                   uint8_t version) {
    s_rx_pubs++;
    // numbered stress pubs look like "seq=<n>"
    unsigned seq;
    if (data_len > 4 && sscanf((const char *)data, "seq=%u", &seq) == 1) {
        if (s_seen_seq && seq != s_last_seq + 1) {
            s_rx_seq_gaps++;
        }
        s_seen_seq = true;
        s_last_seq = seq;
        return;   // don't log every stress pub
    }
    bm_n6c_log("PUBSUB_RX from=%016" PRIx64 " topic=%.*s type=%u ver=%u "
               "data=%.*s",
               node, (int)topic_len, topic, type, version, (int)data_len,
               (const char *)data);
}

static BmErr on_nt_reply(BcmpNeighborTableReply *r) {
    bm_n6c_log("NEIGHBOR_TABLE_REPLY from=%016" PRIx64 " ports=%u neighbors=%u",
               r->node_id, (unsigned)r->port_len, (unsigned)r->neighbor_len);
    return BmOK;
}

static void on_nt_timeout(BmTimer t) {
    (void)t;
    bm_n6c_log("NEIGHBOR_TABLE_TIMEOUT");
}

static bool on_sys_info(bool ack, uint32_t msg_id, size_t service_strlen,
                        const char *service, size_t reply_len,
                        uint8_t *reply_data) {
    (void)msg_id;
    SysInfoReplyData d = {0};
    if (ack && sys_info_reply_decode(&d, reply_data, reply_len) == CborNoError) {
        bm_n6c_log("SYS_INFO_REPLY service=%.*s node=%016" PRIx64
                   " app=%.*s git=%08" PRIx32,
                   (int)service_strlen, service, d.node_id,
                   (int)d.app_name_strlen, d.app_name, d.git_sha);
    } else {
        bm_n6c_log("SYS_INFO_REPLY ack=%d decode failed", ack);
    }
    bm_free(d.app_name);
    return true;
}

static void on_topology(NetworkTopology *topo) {
    bm_n6c_log("TOPOLOGY nodes=%u", topo ? (unsigned)topo->length : 0);
}

static void pcap_sink(const uint8_t *data, size_t len, void *ctx) {
    (void)ctx;
    fwrite(data, 1, len, s_pcap);
    fflush(s_pcap);
}

static void stats_line(const char *tag) {
    bm_coop_stats_t cs;
    bm_node_stats_t ns;
    uart_l2_stats_t us;
    bm_coop_get_stats(&cs);
    bm_node_get_stats(&ns);
    uart_l2_dev_get_stats(&us);
    bm_n6c_log("STATS %s polls=%u max_poll_ms=%u max_gap_ms=%u switches=%u "
               "timers=%u budget_hits=%u nonblock_fails=%u | rx_frames=%u "
               "bad=%u ovr=%u tx_frames=%u tx_drop=%u tx_peak=%u | "
               "rx_pubs=%u seq_gaps=%u",
               tag, ns.polls, ns.max_poll_ms, ns.max_gap_ms, cs.switches,
               cs.timers_fired, cs.budget_hits, cs.nonblock_fails,
               us.rx_frames, us.rx_bad_frames, us.rx_overruns, us.tx_frames,
               us.tx_dropped, us.tx_ring_peak, s_rx_pubs, s_rx_seq_gaps);
    bm_tftp_tun_stats_t ts;
    bm_tftp_tun_get_stats(&ts);
    bm_n6c_log("TFTP %s tun_rx=%u tun_bad=%u tun_tx=%u tx_fail=%u done=%u "
               "aborted=%u retx=%u bad=%u busy=%u",
               tag, ts.tun_rx, ts.tun_bad, ts.tun_tx, ts.tun_tx_fail, ts.done,
               ts.aborted, ts.retx, ts.bad, ts.busy);
    for (uint32_t i = 0; i < cs.tasks; i++) {
        bm_n6c_log("STACK %-18s %5u / %5u B", cs.name[i], cs.stack_peak[i],
                   cs.stack_size[i]);
    }
}

static int open_pty(const char *link_path) {
    int master, slave;
    char name[128];
    struct termios tio;
    cfmakeraw(&tio);
    if (openpty(&master, &slave, name, &tio, NULL) != 0) {
        perror("openpty");
        return -1;
    }
    unlink(link_path);
    // Link through /proc/<pid>/fd/<slave>: in some sandboxes (gVisor) the
    // /dev/pts/N node is not visible, but the open slave fd is.
    char target[160];
    snprintf(target, sizeof(target), "/proc/%d/fd/%d", (int)getpid(), slave);
    if (symlink(target, link_path) != 0) {
        perror("symlink");
        return -1;
    }
    // keep the slave open so the master never sees EIO while the partner
    // (re)opens it
    fcntl(master, F_SETFL, O_NONBLOCK);
    bm_n6c_log("pty %s -> %s (%s)", link_path, target, name);
    return master;
}

int main(int argc, char **argv) {
    uint64_t id = 0xbe9c00000000c001ull;
    const char *pty_path = NULL, *tty_path = NULL, *pcap_path = NULL;
    double run_s = 30;
    unsigned pubs = 0, pub_ms = 50;
    uint32_t serve_bytes = 0, get_expect = 0, drop_pct = 0;
    uint64_t get_node = 0;
    bool get_started = false, get_reported = false;
    uint32_t get_t0 = 0;
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--node-id")) {
            id = strtoull(argv[i + 1], NULL, 0);
        } else if (!strcmp(argv[i], "--pty")) {
            pty_path = argv[i + 1];
        } else if (!strcmp(argv[i], "--tty")) {
            tty_path = argv[i + 1];
        } else if (!strcmp(argv[i], "--run-s")) {
            run_s = atof(argv[i + 1]);
        } else if (!strcmp(argv[i], "--pcap")) {
            pcap_path = argv[i + 1];
        } else if (!strcmp(argv[i], "--pubs")) {
            pubs = (unsigned)atoi(argv[i + 1]);
        } else if (!strcmp(argv[i], "--pub-ms")) {
            pub_ms = (unsigned)atoi(argv[i + 1]);
        } else if (!strcmp(argv[i], "--tftp-serve")) {
            serve_bytes = (uint32_t)strtoul(argv[i + 1], NULL, 0);
        } else if (!strcmp(argv[i], "--tftp-get")) {
            get_node = strtoull(argv[i + 1], NULL, 0);
        } else if (!strcmp(argv[i], "--tftp-bytes")) {
            get_expect = (uint32_t)strtoul(argv[i + 1], NULL, 0);
        } else if (!strcmp(argv[i], "--drop-pct")) {
            drop_pct = (uint32_t)atoi(argv[i + 1]);
        } else {
            fprintf(stderr, "unknown arg %s\n", argv[i]);
            return 2;
        }
    }
    s_t0 = coop_port_ms();
    if (pty_path) {
        s_fd = open_pty(pty_path);
    } else if (tty_path) {
        s_fd = open(tty_path, O_RDWR | O_NOCTTY | O_NONBLOCK);
        struct termios tio;
        if (s_fd >= 0 && tcgetattr(s_fd, &tio) == 0) {
            cfmakeraw(&tio);
            tcsetattr(s_fd, TCSANOW, &tio);
        }
    }
    if (s_fd < 0) {
        fprintf(stderr, "need --pty <link> or --tty <dev>\n");
        return 2;
    }

    bm_node_cfg_t cfg = {
        .node_id = id,
        .device_name = "bm_n6c_host",
        .version_string = "bm_n6c P0 desk",
        .git_sha = 0,
    };
    if (bm_node_init(&cfg) != BmOK) {
        return 1;
    }
    if (pcap_path) {
        s_pcap = fopen(pcap_path, "wb");
        pcap_init(pcap_sink, NULL);
        bm_l2_register_pcap_callback(pcap_write_packet);
    }
    bcmp_neighbor_register_discovery_callback(on_neighbor);
    bm_sub("bm_sbc/test", on_pub);
    if (serve_bytes || get_node) {
        bm_tftp_tun_start(400, 15);
        bm_tftp_tun_set_rx_drop_pct(drop_pct);
    }
    if (serve_bytes) {
        uint8_t *f = malloc(serve_bytes);
        for (uint32_t k = 0; k < serve_bytes; k++) {
            f[k] = pattern_byte(k);
        }
        bm_tftp_tun_file("rand.bin", 8, f, serve_bytes);
        bm_n6c_log("TFTP serving rand.bin %u B", serve_bytes);
    }
    bm_n6c_log("bm_n6c host app: setup node=%016" PRIx64, id);

    bool acted = false, queried = false, topo_started = false;
    unsigned sent = 0;
    uint32_t next_pub = 0, next_stats = coop_port_ms() + 5000;
    uint32_t end = s_t0 + (uint32_t)(run_s * 1000);
    while ((int32_t)(coop_port_ms() - end) < 0) {
        uint32_t wait = bm_node_poll();
        uint32_t now = coop_port_ms();
        if (!acted && now - s_t0 >= 3000) {
            acted = true;
            bcmp_send_ping_request(0, &multicast_global_addr, NULL, 0);
            const char *msg = "hello_from_n6c";
            bm_pub("bm_sbc/test", msg, (uint16_t)strlen(msg), 0,
                   BM_COMMON_PUB_SUB_VERSION);
            bm_n6c_log("bm_n6c host app: ping + pub sent");
            next_pub = now + 1000;
        }
        if (!queried && s_partner && now - s_t0 >= 6000) {
            queried = true;
            bcmp_request_neighbor_table(s_partner, &multicast_global_addr,
                                        on_nt_reply, on_nt_timeout);
            sys_info_service_request(s_partner, on_sys_info, 5);
            bm_n6c_log("bm_n6c host app: neighbor table + sys_info "
                       "requested from %016" PRIx64, s_partner);
        }
        // topology walks reuse bcmp_request_neighbor_table (one callback
        // slot), so it goes after the direct request has had its reply
        if (queried && !topo_started && now - s_t0 >= 9000) {
            topo_started = true;
            bcmp_topology_start(on_topology);
            bm_n6c_log("bm_n6c host app: topology requested");
        }
        if (acted && sent < pubs && (int32_t)(now - next_pub) >= 0) {
            char msg[32];
            int n = snprintf(msg, sizeof(msg), "seq=%u", sent);
            if (bm_pub("bm_sbc/test", msg, (uint16_t)n, 0,
                       BM_COMMON_PUB_SUB_VERSION) == BmOK) {
                sent++;
            }
            next_pub = now + pub_ms;
            if (sent == pubs) {
                bm_n6c_log("PUBS_DONE sent=%u", sent);
            }
        }
        if (get_node && !get_started && s_partner && now - s_t0 >= 4000) {
            get_started = true;
            get_t0 = now;
            int rc = bm_tftp_tun_client_get(get_node, "rand.bin", get_write, NULL);
            bm_n6c_log("TFTP_GET start from %016" PRIx64 " rc=%d", get_node, rc);
        }
        if (get_started && !get_reported) {
            uint32_t rcv;
            const char *err;
            tftp_client_state cs = bm_tftp_tun_client_state(&rcv, &err);
            if (cs == TFTP_C_DONE || cs == TFTP_C_FAILED) {
                get_reported = true;
                uint32_t ms = now - get_t0;
                bool ok = cs == TFTP_C_DONE && s_get_bad == 0 &&
                          s_get_bytes == get_expect && rcv == get_expect;
                bm_n6c_log("TFTP_GET_RESULT %s bytes=%u expect=%u bad=%u ms=%u "
                           "rate=%.1f kB/s err=%s",
                           ok ? "PASS" : "FAIL", rcv, get_expect, s_get_bad, ms,
                           ms ? rcv / (double)ms : 0.0, err);
            }
        }
        if ((int32_t)(now - next_stats) >= 0) {
            stats_line("periodic");
            next_stats = now + 5000;
        }
        struct pollfd p = {.fd = s_fd, .events = POLLIN};
        poll(&p, 1, (int)(wait > 20 ? 20 : wait));
    }
    stats_line("final");
    return 0;
}
