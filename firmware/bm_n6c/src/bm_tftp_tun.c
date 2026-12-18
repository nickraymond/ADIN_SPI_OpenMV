// bm_tftp_tun.c -- see bm_tftp_tun.h.
#include "bm_tftp_tun.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "bm_n6c_log.h"
#include "bm_os.h"
#include "device.h"
#include "pubsub.h"

#define TICK_MS 10
#define TASK_STACK_WORDS 1024 // bm_coop gives max(words*4, BM_COOP_MIN_STACK)
#define TASK_PRIO 3

typedef struct {
  char name[BM_TFTP_TUN_NAME_MAX];
  const uint8_t *data;
  uint32_t len;
} mem_file;

static bool s_started;
static char s_topic[24]; // "udp/" + 16 hex + NUL
static uint16_t s_topic_len;
static mem_file s_files[BM_TFTP_TUN_MAX_FILES];
static int s_open = -1;  // index of the file being served
static tftp_server s_srv;
static uint32_t s_start_ms;
static bm_tftp_tun_stats_t s_st;

static tftp_client s_cli;
static uint32_t s_drop_pct, s_rng = 0x2545F491u;

static uint32_t now_ms(void) { return bm_ticks_to_ms(bm_get_tick_count()); }

static void wr16(uint8_t *p, uint16_t v) {
  p[0] = (uint8_t)(v >> 8);
  p[1] = (uint8_t)v;
}
static uint16_t rd16(const uint8_t *p) {
  return (uint16_t)((p[0] << 8) | p[1]);
}

static uint64_t peer_node(const tftp_peer *p) {
  uint64_t n;
  memcpy(&n, p->addr, 8);
  return n;
}

// ---- send: one TFTP datagram -> one pub on udp/<peer node> ---------------

static int tun_send(void *ctx, uint16_t local_tid, const tftp_peer *to,
                    const uint8_t *pkt, uint16_t len) {
  (void)ctx;
  uint8_t buf[8 + TFTP_MAX_PKT];
  if (len > TFTP_MAX_PKT) {
    s_st.tun_tx_fail++;
    return -1;
  }
  uint16_t sport = local_tid == 0 ? TFTP_PORT : local_tid;
  wr16(buf, sport);
  wr16(buf + 2, to->port);
  wr16(buf + 4, (uint16_t)(8 + len));
  wr16(buf + 6, 0);
  memcpy(buf + 8, pkt, len);
  char topic[24];
  int tl = snprintf(topic, sizeof(topic), "udp/%016" PRIx64, peer_node(to));
  if (bm_pub_wl(topic, (uint16_t)tl, buf, (uint16_t)(8 + len),
                BM_TFTP_TUN_TYPE, BM_TFTP_TUN_VERSION) != BmOK) {
    s_st.tun_tx_fail++;
    return -1;
  }
  s_st.tun_tx++;
  return 0;
}

// ---- memory file ops ---------------------------------------------------

static int f_open(void *ctx, const char *name, uint32_t *size) {
  (void)ctx;
  for (int i = 0; i < BM_TFTP_TUN_MAX_FILES; i++) {
    if (s_files[i].data && strcmp(s_files[i].name, name) == 0) {
      s_open = i;
      *size = s_files[i].len;
      s_start_ms = now_ms();
      bm_n6c_log("TFTP_OPEN %s %" PRIu32 " B", name, s_files[i].len);
      return 0;
    }
  }
  bm_n6c_log("TFTP_NOTFOUND %s", name);
  return TFTP_E_NOTFOUND;
}

static int f_read(void *ctx, uint32_t off, uint8_t *buf, uint16_t len) {
  (void)ctx;
  if (s_open < 0 || off > s_files[s_open].len ||
      len > s_files[s_open].len - off) {
    return -1;
  }
  memcpy(buf, s_files[s_open].data + off, len);
  return len;
}

static void f_close(void *ctx) {
  (void)ctx;
  s_open = -1;
}

static const tftp_file_ops s_ops = {f_open, f_read, f_close};

// ---- receive: pub on udp/<own node> -> server or test client -------------

static void on_tunnel(uint64_t node, const char *topic, uint16_t topic_len,
                      const uint8_t *data, uint16_t data_len, uint8_t type,
                      uint8_t version) {
  (void)topic;
  (void)topic_len;
  (void)type;
  (void)version;
  if (data_len < 8) {
    s_st.tun_bad++;
    return;
  }
  uint16_t sport = rd16(data), dport = rd16(data + 2), ulen = rd16(data + 4);
  if (ulen < 8 || ulen > data_len) {
    s_st.tun_bad++;
    return;
  }
  if (s_drop_pct) {
    s_rng ^= s_rng << 13;
    s_rng ^= s_rng >> 17;
    s_rng ^= s_rng << 5;
    if (s_rng % 100 < s_drop_pct) {
      return;
    }
  }
  tftp_peer from;
  memset(&from, 0, sizeof(from));
  memcpy(from.addr, &node, 8);
  from.port = sport;
  const uint8_t *pkt = data + 8;
  uint16_t plen = (uint16_t)(ulen - 8);
  uint32_t t = now_ms();
  if (dport == TFTP_PORT || dport == BM_TFTP_TUN_TID) {
    s_st.tun_rx++;
    uint32_t done = s_srv.n_done;
    tftp_server_rx(&s_srv, dport == TFTP_PORT ? 0 : dport, &from, pkt, plen,
                   t);
    if (s_srv.n_done != done) {
      s_st.last_bytes = s_srv.size;
      s_st.last_ms = t - s_start_ms;
      bm_n6c_log("TFTP_DONE %" PRIu32 " B %" PRIu32 " ms retx=%" PRIu32,
                 s_srv.size, s_st.last_ms, s_srv.n_retx);
    }
  } else if (dport == BM_TFTP_TUN_CLIENT_PORT &&
             s_cli.state == TFTP_C_RUNNING) {
    s_st.tun_rx++;
    tftp_client_rx(&s_cli, &from, pkt, plen, t);
  } else {
    s_st.tun_bad++;
  }
}

static void tun_task(void *arg) {
  (void)arg;
  for (;;) {
    bm_delay(TICK_MS);
    uint32_t t = now_ms();
    uint32_t aborted = s_srv.n_aborted;
    tftp_server_tick(&s_srv, t);
    if (s_srv.n_aborted != aborted) {
      bm_n6c_log("TFTP_ABORT timeout after %" PRIu32 " retries", s_srv.n_retx);
    }
    if (s_cli.state == TFTP_C_RUNNING) {
      tftp_client_tick(&s_cli, t);
    }
  }
}

// ---- API ------------------------------------------------------------------

int bm_tftp_tun_start(uint32_t timeout_ms, uint8_t max_retries) {
  if (s_started) {
    s_srv.timeout_ms = timeout_ms;
    s_srv.max_retries = max_retries;
    return 0;
  }
  tftp_server_init(&s_srv, tun_send, &s_ops, NULL);
  s_srv.local_tid = BM_TFTP_TUN_TID;
  s_srv.timeout_ms = timeout_ms;
  s_srv.max_retries = max_retries;
  tftp_client_init(&s_cli, tun_send, NULL, NULL);
  int n = snprintf(s_topic, sizeof(s_topic), "udp/%016" PRIx64, node_id());
  s_topic_len = (uint16_t)n;
  if (bm_sub_wl(s_topic, s_topic_len, on_tunnel) != BmOK) {
    return -5;
  }
  if (bm_task_create(tun_task, "tftp_tun", TASK_STACK_WORDS, NULL, TASK_PRIO,
                     NULL) != BmOK) {
    return -12;
  }
  s_started = true;
  bm_n6c_log("TFTP_TUN up topic=%s timeout=%" PRIu32 " ms retries=%u",
             s_topic, timeout_ms, (unsigned)max_retries);
  return 0;
}

int bm_tftp_tun_file(const char *name, uint16_t name_len, const uint8_t *data,
                     uint32_t len) {
  if (name_len == 0 || name_len >= BM_TFTP_TUN_NAME_MAX ||
      memchr(name, 0, name_len) || len > TFTP_MAX_FILE) {
    return -22;
  }
  int found = -1, empty = -1;
  for (int i = 0; i < BM_TFTP_TUN_MAX_FILES; i++) {
    if (s_files[i].data && strlen(s_files[i].name) == name_len &&
        memcmp(s_files[i].name, name, name_len) == 0) {
      found = i;
    } else if (!s_files[i].data && empty < 0) {
      empty = i;
    }
  }
  if (found >= 0 && s_srv.busy && s_open == found) {
    return -16;
  }
  if (!data) {
    if (found >= 0) {
      s_files[found].data = NULL;
    }
    return 0;
  }
  int i = found >= 0 ? found : empty;
  if (i < 0) {
    return -28;
  }
  memcpy(s_files[i].name, name, name_len);
  s_files[i].name[name_len] = 0;
  s_files[i].len = len;
  s_files[i].data = data;
  return 0;
}

void bm_tftp_tun_clear(void) {
  if (s_srv.busy) {
    s_srv.busy = false; // abort silently: the buffers are going away
    s_srv.n_aborted++;
  }
  s_open = -1;
  memset(s_files, 0, sizeof(s_files));
}

void bm_tftp_tun_get_stats(bm_tftp_tun_stats_t *o) {
  *o = s_st;
  o->done = s_srv.n_done;
  o->aborted = s_srv.n_aborted;
  o->retx = s_srv.n_retx;
  o->bad = s_srv.n_bad;
  o->busy = s_srv.busy;
  o->timeout_ms = s_srv.timeout_ms;
  o->max_retries = s_srv.max_retries;
  o->files = 0;
  for (int i = 0; i < BM_TFTP_TUN_MAX_FILES; i++) {
    o->files += s_files[i].data != NULL;
  }
}

int bm_tftp_tun_client_get(uint64_t server_node, const char *name,
                           tftp_write_fn write, void *ctx) {
  if (!s_started || s_cli.state == TFTP_C_RUNNING) {
    return -1;
  }
  tftp_client_init(&s_cli, tun_send, write, ctx);
  s_cli.local_tid = BM_TFTP_TUN_CLIENT_PORT;
  s_cli.timeout_ms = 1000;
  s_cli.max_retries = 5;
  tftp_peer srv;
  memset(&srv, 0, sizeof(srv));
  memcpy(srv.addr, &server_node, 8);
  srv.port = TFTP_PORT;
  return tftp_client_start(&s_cli, &srv, name, now_ms());
}

tftp_client_state bm_tftp_tun_client_state(uint32_t *received,
                                           const char **err) {
  if (received) {
    *received = s_cli.received;
  }
  if (err) {
    *err = s_cli.error_msg;
  }
  return s_cli.state;
}

void bm_tftp_tun_set_rx_drop_pct(uint32_t pct) { s_drop_pct = pct; }
