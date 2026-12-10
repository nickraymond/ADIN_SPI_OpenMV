// Host tests for tftp.c: server + client over a simulated lossy network.
// Build/run: ./run_tests.sh
#include "../tftp.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_fail, g_checks;
#define CHECK(cond, ...)                                                                \
  do {                                                                                  \
    g_checks++;                                                                         \
    if (!(cond)) {                                                                      \
      g_fail++;                                                                         \
      printf("FAIL %s:%d: ", __FILE__, __LINE__);                                       \
      printf(__VA_ARGS__);                                                              \
      printf("\n");                                                                     \
    }                                                                                   \
  } while (0)

// ------------------------------------------------------------ fake world
#define SRV_TID 6969
#define CLI_PORT 40000
static const tftp_peer SRV69 = {{0xfd, 0, 0, 0, 0, 0, 0, 0, 1}, TFTP_PORT};
static const tftp_peer CLI = {{0xfd, 0, 0, 0, 0, 0, 0, 0, 2}, CLI_PORT};

typedef struct {
  tftp_peer from, to;
  uint8_t data[TFTP_MAX_PKT + 64];
  uint16_t len;
} pkt_t;

#define QMAX 64
static pkt_t q[QMAX];
static int qn;
static int g_sent;      // packets offered to the network
static int g_drop_every; // drop ~1 in N packets, pseudo-random (0 = none)
static uint32_t g_rng = 1;
static bool g_blackout;

static void enqueue(const tftp_peer *from, const tftp_peer *to, const uint8_t *p,
                    uint16_t len) {
  g_sent++;
  g_rng = g_rng * 1103515245u + 12345u;
  if (g_blackout || (g_drop_every && (g_rng >> 16) % g_drop_every == 0)) {
    return;
  }
  if (qn == QMAX) {
    printf("queue overflow\n");
    exit(2);
  }
  q[qn].from = *from;
  q[qn].to = *to;
  memcpy(q[qn].data, p, len);
  q[qn].len = len;
  qn++;
}

// server side send: local_tid 0 -> from port 69, else from SRV_TID
static int srv_send(void *ctx, uint16_t tid, const tftp_peer *to, const uint8_t *p,
                    uint16_t len) {
  (void)ctx;
  tftp_peer from = SRV69;
  from.port = tid ? tid : TFTP_PORT;
  enqueue(&from, to, p, len);
  return len;
}

static int cli_send(void *ctx, uint16_t tid, const tftp_peer *to, const uint8_t *p,
                    uint16_t len) {
  (void)ctx;
  tftp_peer from = CLI;
  from.port = (uint16_t)(CLI_PORT + tid - 1);
  enqueue(&from, to, p, len);
  return len;
}

// file store: one named file in memory
static const char *g_name;
static uint8_t *g_file;
static uint32_t g_file_len;
static int g_open_count, g_close_count;

static int f_open(void *ctx, const char *name, uint32_t *size) {
  (void)ctx;
  if (!g_name || strcmp(name, g_name) != 0) {
    return TFTP_E_NOTFOUND;
  }
  g_open_count++;
  *size = g_file_len;
  return 0;
}
static int f_read(void *ctx, uint32_t off, uint8_t *buf, uint16_t len) {
  (void)ctx;
  memcpy(buf, g_file + off, len);
  return len;
}
static void f_close(void *ctx) {
  (void)ctx;
  g_close_count++;
}
static const tftp_file_ops FILES = {f_open, f_read, f_close};

static uint8_t g_out[200000];
static int w_write(void *ctx, uint32_t off, const uint8_t *d, uint16_t len) {
  (void)ctx;
  memcpy(g_out + off, d, len);
  return len;
}

static tftp_server srv;
static tftp_client cli;
static uint32_t now;

static void reset_world(void) {
  qn = 0;
  g_sent = 0;
  g_drop_every = 0;
  g_rng = 1;
  g_blackout = false;
  g_open_count = g_close_count = 0;
  now = 0;
  memset(g_out, 0, sizeof(g_out));
  tftp_server_init(&srv, srv_send, &FILES, NULL);
  srv.local_tid = SRV_TID;
  tftp_client_init(&cli, cli_send, w_write, NULL);
}

// Deliver everything queued; advance time 10 ms per step; tick both.
static void run(int max_steps) {
  for (int step = 0; step < max_steps; step++) {
    pkt_t batch[QMAX];
    int n = qn;
    memcpy(batch, q, sizeof(pkt_t) * (size_t)n);
    qn = 0;
    for (int i = 0; i < n; i++) {
      pkt_t *p = &batch[i];
      if (memcmp(p->to.addr, SRV69.addr, 16) == 0) {
        uint16_t tid = p->to.port == TFTP_PORT ? 0 : p->to.port;
        if (tid == 0 || tid == SRV_TID) {
          tftp_server_rx(&srv, tid, &p->from, p->data, p->len, now);
        }
      } else if (p->to.port == CLI_PORT) {
        tftp_client_rx(&cli, &p->from, p->data, p->len, now);
      }
    }
    now += 10;
    tftp_server_tick(&srv, now);
    tftp_client_tick(&cli, now);
    if (qn == 0 && cli.state != TFTP_C_RUNNING && !srv.busy) {
      return;
    }
  }
}

static uint8_t *make_file(uint32_t len, uint32_t seed) {
  uint8_t *b = malloc(len ? len : 1);
  for (uint32_t i = 0; i < len; i++) {
    seed = seed * 1103515245u + 12345u;
    b[i] = (uint8_t)(seed >> 16);
  }
  return b;
}

static void fetch(uint32_t len, int drop_every, const char *label) {
  reset_world();
  g_name = "img.jpg";
  g_file = make_file(len, len + 7);
  g_file_len = len;
  g_drop_every = drop_every;
  tftp_client_start(&cli, &SRV69, "img.jpg", now);
  run(200000);
  CHECK(cli.state == TFTP_C_DONE, "%s: client state %d err %d %s", label, cli.state,
        cli.error_code, cli.error_msg);
  CHECK(cli.received == len, "%s: received %u of %u", label, cli.received, len);
  CHECK(memcmp(g_out, g_file, len) == 0, "%s: content mismatch", label);
  CHECK(srv.n_done == 1 && !srv.busy, "%s: server done=%u busy=%d", label, srv.n_done,
        srv.busy);
  CHECK(g_open_count == g_close_count, "%s: open %d close %d", label, g_open_count,
        g_close_count);
  printf("  ran %-28s %6u B  pkts=%d retx=%u\n", label, len, g_sent, srv.n_retx);
  free(g_file);
}

// Hand-build a packet from an arbitrary peer straight into the server.
static void inject(uint16_t tid, const tftp_peer *from, const uint8_t *p, uint16_t len) {
  tftp_server_rx(&srv, tid, from, p, len, now);
}

static const pkt_t *last_to(const tftp_peer *who) {
  for (int i = qn - 1; i >= 0; i--) {
    if (tftp_peer_eq(&q[i].to, who)) {
      return &q[i];
    }
  }
  return NULL;
}

static uint16_t op_of(const pkt_t *p) { return p ? (uint16_t)((p->data[0] << 8) | p->data[1]) : 0; }
static uint16_t code_of(const pkt_t *p) { return p ? (uint16_t)((p->data[2] << 8) | p->data[3]) : 0xffff; }

int main(void) {
  printf("bm_tftp host tests\n");

  // Edge sizes: empty, short, exact block multiples (need a 0-byte final
  // DATA), one over, and Nick's real image size (53 kB).
  uint32_t sizes[] = {0, 1, 511, 512, 513, 1024, 53000, 65535};
  for (unsigned i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++) {
    char label[32];
    snprintf(label, sizeof(label), "clean %u", sizes[i]);
    fetch(sizes[i], 0, label);
  }
  // Loss in both directions, pseudo-random (a fixed every-Nth pattern can
  // lock step with the two sides' retransmits and never get through).
  fetch(53000, 7, "lossy ~1/7");
  fetch(53000, 3, "lossy ~1/3");
  fetch(512, 2, "lossy ~1/2 exact block");

  // Not found -> ERROR 1, client fails, server not busy.
  reset_world();
  g_name = "img.jpg";
  g_file = make_file(10, 1);
  g_file_len = 10;
  tftp_client_start(&cli, &SRV69, "nope.jpg", now);
  run(1000);
  CHECK(cli.state == TFTP_C_FAILED && cli.error_code == TFTP_E_NOTFOUND,
        "notfound: state %d code %d", cli.state, cli.error_code);
  CHECK(!srv.busy, "notfound: server busy");
  free(g_file);

  // WRQ rejected with access violation.
  reset_world();
  uint8_t wrq[] = {0, 2, 'a', 0, 'o', 'c', 't', 'e', 't', 0};
  inject(0, &CLI, wrq, sizeof(wrq));
  CHECK(op_of(last_to(&CLI)) == TFTP_ERROR && code_of(last_to(&CLI)) == TFTP_E_ACCESS,
        "wrq: expected ERROR 2");

  // netascii rejected; options after mode are ignored (blksize).
  reset_world();
  uint8_t na[] = {0, 1, 'i', 'm', 'g', '.', 'j', 'p', 'g', 0, 'n', 'e', 't', 'a',
                  's', 'c', 'i', 'i', 0};
  inject(0, &CLI, na, sizeof(na));
  CHECK(code_of(last_to(&CLI)) == TFTP_E_ILLEGAL && !srv.busy, "netascii: expected ERROR 4");

  reset_world();
  g_file = make_file(2000, 3);
  g_file_len = 2000;
  uint8_t opt[] = {0, 1, 'i', 'm', 'g', '.', 'j', 'p', 'g', 0, 'O', 'C', 'T', 'E', 'T', 0,
                   'b', 'l', 'k', 's', 'i', 'z', 'e', 0, '1', '4', '2', '8', 0};
  inject(0, &CLI, opt, sizeof(opt));
  const pkt_t *d1 = last_to(&CLI);
  CHECK(op_of(d1) == TFTP_DATA && d1->len == 4 + TFTP_BLOCK && d1->from.port == SRV_TID,
        "options: expected 512-byte DATA 1 from transfer TID (got op %d len %d)", op_of(d1),
        d1 ? d1->len : -1);

  // While busy: ACK from a stranger -> ERROR 5, transfer continues;
  // RRQ from a second client -> busy error from port 69.
  tftp_peer stranger = CLI;
  stranger.port = 50000;
  uint8_t ack1[] = {0, 4, 0, 1};
  inject(SRV_TID, &stranger, ack1, 4);
  CHECK(code_of(last_to(&stranger)) == TFTP_E_TID && srv.busy && srv.block == 1,
        "tid: expected ERROR 5 and transfer intact");
  uint8_t rrq2[] = {0, 1, 'x', 0, 'o', 'c', 't', 'e', 't', 0};
  inject(0, &stranger, rrq2, sizeof(rrq2));
  CHECK(code_of(last_to(&stranger)) == TFTP_E_UNDEF && srv.busy, "busy: expected ERROR 0");
  // Duplicate ACK 0/old ACK must not trigger a resend.
  int before = qn;
  uint8_t ack0[] = {0, 4, 0, 0};
  inject(SRV_TID, &CLI, ack0, 4);
  CHECK(qn == before, "dup ack: server must stay quiet");
  free(g_file);

  // Blackout: both sides give up, server frees the file.
  reset_world();
  g_name = "img.jpg";
  g_file = make_file(5000, 9);
  g_file_len = 5000;
  tftp_client_start(&cli, &SRV69, "img.jpg", now);
  run(1); // RRQ delivered, DATA 1 queued
  g_blackout = true;
  run(100000);
  CHECK(cli.state == TFTP_C_FAILED, "blackout: client state %d", cli.state);
  CHECK(!srv.busy && srv.n_aborted == 1 && g_open_count == g_close_count,
        "blackout: server busy=%d aborted=%u", srv.busy, srv.n_aborted);
  free(g_file);

  printf("%d/%d checks passed\n", g_checks - g_fail, g_checks);
  printf("VERDICT: %s\n", g_fail ? "FAIL" : "PASS");
  return g_fail ? 1 : 0;
}
