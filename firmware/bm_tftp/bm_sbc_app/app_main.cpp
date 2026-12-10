/// @file app_main.cpp
/// @brief tftp_node: bm_tftp sandbox core on Bristlemouth UDP (bm_sbc).
///
/// Sandbox MVP (Nick 2026-12-10): read-only TFTP server on BM UDP port 69 so
/// the Spotter's (upcoming, pull-only) TFTP client can fetch an image from
/// this node. The client role stands in for the Spotter on the bench.
///
/// Config by environment (kept out of the CLI so bm_sbc's parser is untouched):
///   TFTP_ROLE        server (default) | client
///   TFTP_DIR         server: directory served, flat names only (default .)
///   TFTP_FETCH_NODE  client: server node id, hex (e.g. be9c000000000011)
///   TFTP_FETCH_NAME  client: file name to fetch
///   TFTP_OUT         client: output path (default ./tftp_fetched.bin)
///   TFTP_START_S     client: seconds after boot before the RRQ (default 4)
///   TFTP_DST         mcast (default) | unicast - see "Addressing" below
///   TFTP_ROLE=none   bind nothing (a plain forwarding node for tests)
///
/// Log markers (grep these, as the multinode test does):
///   TFTP_SERVE  TFTP_DONE  TFTP_FAIL  TFTP_STATS
///
/// Addressing (measured 2026-12-10): bm_core's L2 (upstream main, the
/// routing branch and this fork) transmits ONLY multicast frames - a unicast
/// destination such as fe80::<node_id> is dropped silently in
/// bm_l2_process_tx_evt while bm_udp_tx_perform still returns BmOK. So by
/// default every TFTP packet goes to global multicast ff03::1 (floods the
/// whole bus; each node filters by source node id). TFTP_DST=unicast keeps
/// the drop visible for when Sofar's stack is known to route unicast.
///
/// Known limits (sandbox): one transfer at a time; 512-byte blocks; peers
/// are identified as fe80::<node_id>; the stack delivers UDP by port without
/// checking the destination IP, so every server on the bus answers an RRQ
/// (run one server per bus).

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <mutex>
#include <string>

#include "bm_log.h"

extern "C" {
#include "util.h"
#include "device.h"
#include "bm_ip.h"
#include "tftp.h"
}

static const uint16_t k_server_tid = 49169; // server's per-transfer port
static const uint16_t k_client_port = 50069; // client's own port

static std::mutex s_mu;
static void *s_pcb_69, *s_pcb_tid, *s_pcb_client;
static bool s_is_server = true;
static bool s_none;
static bool s_mcast = true;

static tftp_server s_srv;
static tftp_client s_cli;

// server file state
static std::string s_dir = ".";
static FILE *s_fp;

// client state
static uint64_t s_fetch_node;
static std::string s_fetch_name, s_out = "./tftp_fetched.bin";
static FILE *s_out_fp;
static double s_start_s = 4.0;
static bool s_started, s_reported;
static uint32_t s_t_start_ms;

static uint32_t now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint32_t)(ts.tv_sec * 1000u + ts.tv_nsec / 1000000u);
}

static void ll_addr_of(uint64_t nid, uint8_t out[16]) {
  memset(out, 0, 16);
  out[0] = 0xfe;
  out[1] = 0x80;
  for (int i = 0; i < 8; i++) {
    out[8 + i] = (uint8_t)(nid >> (56 - 8 * i));
  }
}

static uint64_t nid_of(const uint8_t a[16]) {
  uint64_t n = 0;
  for (int i = 0; i < 8; i++) {
    n = (n << 8) | a[8 + i];
  }
  return n;
}

// ---- transport: core -> bm_udp ----
static int do_send(void *, uint16_t local_tid, const tftp_peer *to,
                   const uint8_t *pkt, uint16_t len) {
  void *pcb;
  if (!s_is_server) {
    pcb = s_pcb_client;
  } else {
    pcb = local_tid == 0 ? s_pcb_69 : s_pcb_tid;
  }
  void *buf = bm_udp_new(len);
  if (!buf) {
    bm_log_error("TFTP tx: bm_udp_new(%u) failed (out of memory)", len);
    return -1;
  }
  memcpy(bm_udp_get_payload(buf), pkt, len);
  BmIpAddr dst;
  if (s_mcast) {
    dst = multicast_global_addr; // see "Addressing" in the file header
  } else {
    memcpy(dst.addr, to->addr, 16);
  }
  BmErr err = bm_udp_tx_perform(pcb, buf, len, &dst, to->port);
  bm_log_debug("TFTP tx %u B op=%u to %016" PRIx64 ":%u err=%d", len, (pkt[0] << 8) | pkt[1], nid_of(to->addr), to->port, (int)err);
  bm_udp_cleanup(buf);
  if (err != BmOK) {
    bm_log_warn("TFTP tx: bm_udp_tx_perform to %016" PRIx64 ":%u err=%d",
                nid_of(to->addr), to->port, (int)err);
    return -1;
  }
  return 0;
}

// ---- server file ops: flat names in TFTP_DIR ----
static int f_open(void *, const char *name, uint32_t *size) {
  if (!name[0] || strchr(name, '/') || strstr(name, "..")) {
    bm_log_warn("TFTP_SERVE refused name '%s' (flat names only)", name);
    return TFTP_E_ACCESS;
  }
  std::string path = s_dir + "/" + name;
  s_fp = fopen(path.c_str(), "rb");
  if (!s_fp) {
    bm_log_warn("TFTP_SERVE not found: %s", path.c_str());
    return TFTP_E_NOTFOUND;
  }
  fseek(s_fp, 0, SEEK_END);
  long sz = ftell(s_fp);
  if (sz < 0 || (uint32_t)sz > TFTP_MAX_FILE) {
    bm_log_warn("TFTP_SERVE %s: size %ld over cap %u", path.c_str(), sz,
                (unsigned)TFTP_MAX_FILE);
    fclose(s_fp);
    s_fp = nullptr;
    return TFTP_E_FULL;
  }
  *size = (uint32_t)sz;
  bm_log_info("TFTP_SERVE start %s (%u B) to %016" PRIx64, path.c_str(),
              (unsigned)*size, nid_of(s_srv.peer.addr));
  return 0;
}

static int f_read(void *, uint32_t off, uint8_t *buf, uint16_t len) {
  if (!s_fp || fseek(s_fp, (long)off, SEEK_SET) != 0) {
    return -1;
  }
  return (int)fread(buf, 1, len, s_fp);
}

static void f_close(void *) {
  if (s_fp) {
    fclose(s_fp);
    s_fp = nullptr;
  }
}

static const tftp_file_ops k_ops = {f_open, f_read, f_close};

// ---- client sink ----
static int c_write(void *, uint32_t off, const uint8_t *data, uint16_t len) {
  if (!s_out_fp) {
    return -1;
  }
  if (fseek(s_out_fp, (long)off, SEEK_SET) != 0) {
    return -1;
  }
  return (int)fwrite(data, 1, len, s_out_fp); // core wants bytes written
}

// ---- rx: bm_udp -> core (runs on the L2 rx thread) ----
static BmErr rx_common(uint16_t local, uint16_t src_port, void *buf,
                       uint64_t src_nid, uint32_t len) {
  bm_log_debug("TFTP rx %u B on %u from %016" PRIx64 ":%u", (unsigned)len, local, src_nid, src_port);
  tftp_peer from;
  ll_addr_of(src_nid, from.addr);
  from.port = src_port;
  const uint8_t *pkt = (const uint8_t *)bm_udp_get_payload(buf);
  if (len <= TFTP_MAX_PKT) {
    std::lock_guard<std::mutex> g(s_mu);
    if (s_is_server) {
      // the stack does not filter on dst IP: ignore our own echoes
      if (src_nid != node_id()) {
        tftp_server_rx(&s_srv, local, &from, pkt, (uint16_t)len, now_ms());
      }
    } else if (s_started) {
      tftp_client_rx(&s_cli, &from, pkt, (uint16_t)len, now_ms());
    }
  } else {
    bm_log_warn("TFTP rx: %u B datagram from %016" PRIx64 " over %u, dropped",
                (unsigned)len, src_nid, (unsigned)TFTP_MAX_PKT);
  }
  bm_udp_cleanup(buf);
  return BmOK;
}

static BmErr rx_69(uint16_t sp, void *b, uint64_t n, uint32_t l) {
  return rx_common(0, sp, b, n, l);
}
static BmErr rx_tid(uint16_t sp, void *b, uint64_t n, uint32_t l) {
  return rx_common(k_server_tid, sp, b, n, l);
}
static BmErr rx_client(uint16_t sp, void *b, uint64_t n, uint32_t l) {
  return rx_common(k_client_port, sp, b, n, l);
}

static const char *env_or(const char *k, const char *d) {
  const char *v = getenv(k);
  return (v && *v) ? v : d;
}

void setup(void) {
  const char *role = env_or("TFTP_ROLE", "server");
  s_none = strcmp(role, "none") == 0;
  s_is_server = strcmp(role, "client") != 0;
  s_mcast = strcmp(env_or("TFTP_DST", "mcast"), "unicast") != 0;
  if (s_none) {
    bm_log_info("[%016" PRIx64 "] tftp_node ROLE=none (forwarding only)", node_id());
    return;
  }
  const BmIpAddr *ll = bm_ip_get(0);
  if (s_is_server) {
    s_dir = env_or("TFTP_DIR", ".");
    tftp_server_init(&s_srv, do_send, &k_ops, nullptr);
    s_srv.local_tid = k_server_tid;
    s_pcb_69 = bm_udp_bind_port(ll, TFTP_PORT, rx_69);
    s_pcb_tid = bm_udp_bind_port(ll, k_server_tid, rx_tid);
    if (!s_pcb_69 || !s_pcb_tid) {
      bm_log_error("TFTP server: bind of port %u/%u failed", TFTP_PORT,
                   k_server_tid);
      exit(2);
    }
    bm_log_info("[%016" PRIx64 "] tftp_node SERVER on BM UDP %u, dir=%s, dst=%s",
                node_id(), TFTP_PORT, s_dir.c_str(), s_mcast ? "ff03::1" : "unicast");
  } else {
    s_fetch_node = strtoull(env_or("TFTP_FETCH_NODE", "0"), nullptr, 16);
    s_fetch_name = env_or("TFTP_FETCH_NAME", "");
    s_out = env_or("TFTP_OUT", "./tftp_fetched.bin");
    s_start_s = atof(env_or("TFTP_START_S", "4"));
    if (!s_fetch_node || s_fetch_name.empty()) {
      bm_log_error("TFTP client: set TFTP_FETCH_NODE (hex) and TFTP_FETCH_NAME");
      exit(2);
    }
    tftp_client_init(&s_cli, do_send, c_write, nullptr);
    s_cli.local_tid = k_client_port;
    s_pcb_client = bm_udp_bind_port(ll, k_client_port, rx_client);
    if (!s_pcb_client) {
      bm_log_error("TFTP client: bind of port %u failed", k_client_port);
      exit(2);
    }
    bm_log_info("[%016" PRIx64 "] tftp_node CLIENT will fetch %016" PRIx64
                ":%s -> %s",
                node_id(), s_fetch_node, s_fetch_name.c_str(), s_out.c_str());
  }
}

static uint32_t s_boot_ms;

void loop(void) {
  uint32_t now = now_ms();
  if (!s_boot_ms) {
    s_boot_ms = now ? now : 1;
  }
  if (s_none) {
    return;
  }
  std::lock_guard<std::mutex> g(s_mu);
  if (s_is_server) {
    static uint32_t done, aborted;
    tftp_server_tick(&s_srv, now);
    if (s_srv.n_done != done || s_srv.n_aborted != aborted) {
      done = s_srv.n_done;
      aborted = s_srv.n_aborted;
      bm_log_info("TFTP_STATS done=%u aborted=%u retx=%u bad=%u",
                  (unsigned)done, (unsigned)aborted, (unsigned)s_srv.n_retx,
                  (unsigned)s_srv.n_bad);
    }
    return;
  }
  if (!s_started) {
    if (now - s_boot_ms < (uint32_t)(s_start_s * 1000)) {
      return;
    }
    s_out_fp = fopen(s_out.c_str(), "wb");
    if (!s_out_fp) {
      bm_log_error("TFTP_FAIL cannot open %s for write", s_out.c_str());
      exit(3);
    }
    tftp_peer srv;
    ll_addr_of(s_fetch_node, srv.addr);
    srv.port = TFTP_PORT;
    s_t_start_ms = now;
    tftp_client_start(&s_cli, &srv, s_fetch_name.c_str(), now);
    s_started = true;
    bm_log_info("TFTP RRQ sent for %s", s_fetch_name.c_str());
    return;
  }
  tftp_client_tick(&s_cli, now);
  if (s_reported) {
    return;
  }
  if (s_cli.state == TFTP_C_DONE) {
    fclose(s_out_fp);
    s_out_fp = nullptr;
    uint32_t dt = now - s_t_start_ms;
    bm_log_info("TFTP_DONE %s %u B in %u ms (%.1f kB/s) -> %s",
                s_fetch_name.c_str(), (unsigned)s_cli.received, (unsigned)dt,
                dt ? s_cli.received / (double)dt : 0.0, s_out.c_str());
    s_reported = true;
  } else if (s_cli.state == TFTP_C_FAILED) {
    fclose(s_out_fp);
    s_out_fp = nullptr;
    bm_log_error("TFTP_FAIL %s code=%d msg=%s after %u B", s_fetch_name.c_str(),
                 s_cli.error_code, s_cli.error_msg, (unsigned)s_cli.received);
    s_reported = true;
  }
}
