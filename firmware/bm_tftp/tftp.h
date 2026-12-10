// tftp.h - minimal RFC 1350 TFTP, read side only (sandbox MVP).
//
// Transport-agnostic: the core never touches a socket. The glue feeds it
// received datagrams, calls tftp_*_tick() periodically, and supplies a
// send callback. Same core runs on Linux (bm_sbc / plain UDP) and, later,
// on the N6 under bm_core's bm_udp.
//
// Server: answers RRQ (octet mode) for one transfer at a time. Rejects WRQ
// (Spotter's client is pull-only, per Sofar 2026-12). Options (RFC 2347)
// are ignored, so a client falls back to plain 512-byte blocks.
// Client: plays the Spotter's part for tests.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define TFTP_PORT 69
#define TFTP_BLOCK 512
#define TFTP_MAX_PKT (4 + TFTP_BLOCK)
#define TFTP_MAX_NAME 128
#define TFTP_MAX_FILE ((uint32_t)65535 * TFTP_BLOCK - 1) // no block wrap

enum { TFTP_RRQ = 1, TFTP_WRQ = 2, TFTP_DATA = 3, TFTP_ACK = 4, TFTP_ERROR = 5 };
enum {
  TFTP_E_UNDEF = 0, TFTP_E_NOTFOUND = 1, TFTP_E_ACCESS = 2, TFTP_E_FULL = 3,
  TFTP_E_ILLEGAL = 4, TFTP_E_TID = 5, TFTP_E_EXISTS = 6, TFTP_E_USER = 7,
};

// Peer = an opaque address the glue understands (IPv6 + UDP port).
typedef struct {
  uint8_t addr[16];
  uint16_t port;
} tftp_peer;

bool tftp_peer_eq(const tftp_peer *a, const tftp_peer *b);

// local_tid: 0 = send from the well-known port 69 socket, else from the
// per-transfer port the glue opened (TFTP replies from a fresh port).
typedef int (*tftp_send_fn)(void *ctx, uint16_t local_tid, const tftp_peer *to,
                            const uint8_t *pkt, uint16_t len);

// ---- server ----
typedef struct {
  // Open `name`; return 0 and set *size, or a TFTP_E_* code (>0).
  int (*open)(void *ctx, const char *name, uint32_t *size);
  // Copy len bytes at offset into buf; return bytes copied or <0.
  int (*read)(void *ctx, uint32_t offset, uint8_t *buf, uint16_t len);
  void (*close)(void *ctx);
} tftp_file_ops;

typedef struct {
  // config
  tftp_send_fn send;
  const tftp_file_ops *files;
  void *ctx;
  uint16_t local_tid;    // port this transfer sends from (glue picks it)
  uint32_t timeout_ms;   // per-block retransmit timeout
  uint8_t max_retries;
  // state
  bool busy;
  tftp_peer peer;
  uint32_t size;
  uint16_t block;        // block currently in flight
  uint16_t last_len;     // its payload length
  uint32_t sent_at_ms;
  uint8_t retries;
  uint8_t pkt[TFTP_MAX_PKT];
  // counters (fail loudly: the glue prints these)
  uint32_t n_done, n_aborted, n_retx, n_bad;
} tftp_server;

void tftp_server_init(tftp_server *s, tftp_send_fn send, const tftp_file_ops *files,
                      void *ctx);
// local_tid = 0 means the packet arrived on port 69.
void tftp_server_rx(tftp_server *s, uint16_t local_tid, const tftp_peer *from,
                    const uint8_t *pkt, uint16_t len, uint32_t now_ms);
void tftp_server_tick(tftp_server *s, uint32_t now_ms);

// ---- client (test stand-in for the Spotter) ----
typedef int (*tftp_write_fn)(void *ctx, uint32_t offset, const uint8_t *data,
                             uint16_t len);

typedef enum { TFTP_C_IDLE, TFTP_C_RUNNING, TFTP_C_DONE, TFTP_C_FAILED } tftp_client_state;

typedef struct {
  tftp_send_fn send;
  tftp_write_fn write;
  void *ctx;
  uint16_t local_tid;
  uint32_t timeout_ms;
  uint8_t max_retries;
  tftp_client_state state;
  tftp_peer server;      // port becomes the server's TID after DATA 1
  bool tid_locked;
  uint16_t expect;       // next block wanted
  uint32_t received;
  uint32_t sent_at_ms;
  uint8_t retries;
  uint8_t pkt[TFTP_MAX_PKT];
  uint16_t pkt_len;      // last packet sent (RRQ or ACK), for retransmit
  int error_code;        // set on FAILED
  char error_msg[64];
} tftp_client;

void tftp_client_init(tftp_client *c, tftp_send_fn send, tftp_write_fn write, void *ctx);
int tftp_client_start(tftp_client *c, const tftp_peer *server, const char *name,
                      uint32_t now_ms);
void tftp_client_rx(tftp_client *c, const tftp_peer *from, const uint8_t *pkt,
                    uint16_t len, uint32_t now_ms);
void tftp_client_tick(tftp_client *c, uint32_t now_ms);
