// tftp.c - minimal RFC 1350 TFTP read server + test client. See tftp.h.
#include "tftp.h"

#include <stdio.h>
#include <string.h>

static uint16_t rd16(const uint8_t *p) { return (uint16_t)((p[0] << 8) | p[1]); }
static void wr16(uint8_t *p, uint16_t v) {
  p[0] = (uint8_t)(v >> 8);
  p[1] = (uint8_t)v;
}

bool tftp_peer_eq(const tftp_peer *a, const tftp_peer *b) {
  return a->port == b->port && memcmp(a->addr, b->addr, 16) == 0;
}

static bool same_host(const tftp_peer *a, const tftp_peer *b) {
  return memcmp(a->addr, b->addr, 16) == 0;
}

static void send_error(tftp_send_fn send, void *ctx, uint16_t tid, const tftp_peer *to,
                       uint16_t code, const char *msg) {
  uint8_t pkt[4 + 64];
  size_t n = strlen(msg);
  if (n > 63) {
    n = 63;
  }
  wr16(pkt, TFTP_ERROR);
  wr16(pkt + 2, code);
  memcpy(pkt + 4, msg, n);
  pkt[4 + n] = 0;
  send(ctx, tid, to, pkt, (uint16_t)(5 + n));
}

static bool ieq(const char *a, const char *b) {
  for (; *a && *b; a++, b++) {
    char x = (*a >= 'A' && *a <= 'Z') ? (char)(*a + 32) : *a;
    if (x != *b) {
      return false;
    }
  }
  return *a == 0 && *b == 0;
}

// ---------------------------------------------------------------- server

void tftp_server_init(tftp_server *s, tftp_send_fn send, const tftp_file_ops *files,
                      void *ctx) {
  memset(s, 0, sizeof(*s));
  s->send = send;
  s->files = files;
  s->ctx = ctx;
  s->local_tid = 0;
  s->timeout_ms = 1000;
  s->max_retries = 5;
}

static void server_finish(tftp_server *s, bool ok) {
  if (s->busy) {
    s->files->close(s->ctx);
  }
  s->busy = false;
  if (ok) {
    s->n_done++;
  } else {
    s->n_aborted++;
  }
}

// Build + send the DATA packet for s->block. Returns false on read failure.
static bool server_send_block(tftp_server *s, uint32_t now_ms) {
  uint32_t off = (uint32_t)(s->block - 1) * TFTP_BLOCK;
  uint32_t left = s->size > off ? s->size - off : 0;
  uint16_t len = left > TFTP_BLOCK ? TFTP_BLOCK : (uint16_t)left;
  wr16(s->pkt, TFTP_DATA);
  wr16(s->pkt + 2, s->block);
  if (len > 0 && s->files->read(s->ctx, off, s->pkt + 4, len) != len) {
    return false;
  }
  s->last_len = len;
  s->sent_at_ms = now_ms;
  s->send(s->ctx, s->local_tid, &s->peer, s->pkt, (uint16_t)(4 + len));
  return true;
}

static void server_rrq(tftp_server *s, const tftp_peer *from, const uint8_t *pkt,
                       uint16_t len, uint32_t now_ms) {
  // filename\0 mode\0 [option\0 value\0 ...] - options ignored (RFC 2347:
  // a server that sends no OACK makes the client use defaults).
  const char *name = (const char *)pkt + 2;
  size_t name_len = strnlen(name, len - 2);
  if (name_len == 0 || name_len >= TFTP_MAX_NAME || 2 + name_len + 1 >= len) {
    s->n_bad++;
    send_error(s->send, s->ctx, 0, from, TFTP_E_ILLEGAL, "bad RRQ");
    return;
  }
  const char *mode = name + name_len + 1;
  size_t mode_len = strnlen(mode, len - 2 - name_len - 1);
  if (2 + name_len + 1 + mode_len >= len) { // mode not NUL-terminated
    s->n_bad++;
    send_error(s->send, s->ctx, 0, from, TFTP_E_ILLEGAL, "bad RRQ mode");
    return;
  }
  if (s->busy) {
    if (tftp_peer_eq(from, &s->peer) && s->block == 1) {
      s->n_retx++; // client retransmitted its RRQ: resend DATA 1
      s->send(s->ctx, s->local_tid, &s->peer, s->pkt, (uint16_t)(4 + s->last_len));
    } else {
      send_error(s->send, s->ctx, 0, from, TFTP_E_UNDEF, "busy, retry later");
    }
    return;
  }
  if (!ieq(mode, "octet")) {
    send_error(s->send, s->ctx, 0, from, TFTP_E_ILLEGAL, "octet mode only");
    return;
  }
  char fname[TFTP_MAX_NAME];
  memcpy(fname, name, name_len);
  fname[name_len] = 0;
  uint32_t size = 0;
  int err = s->files->open(s->ctx, fname, &size);
  if (err != 0) {
    send_error(s->send, s->ctx, 0, from, (uint16_t)err, "cannot open file");
    return;
  }
  if (size > TFTP_MAX_FILE) {
    s->files->close(s->ctx);
    send_error(s->send, s->ctx, 0, from, TFTP_E_FULL, "file too large");
    return;
  }
  s->busy = true;
  s->peer = *from;
  s->size = size;
  s->block = 1;
  s->retries = 0;
  if (!server_send_block(s, now_ms)) {
    send_error(s->send, s->ctx, s->local_tid, &s->peer, TFTP_E_UNDEF, "read failed");
    server_finish(s, false);
  }
}

void tftp_server_rx(tftp_server *s, uint16_t local_tid, const tftp_peer *from,
                    const uint8_t *pkt, uint16_t len, uint32_t now_ms) {
  if (len < 4) {
    s->n_bad++;
    return;
  }
  uint16_t op = rd16(pkt);
  if (local_tid == 0) { // well-known port: requests only
    if (op == TFTP_RRQ) {
      server_rrq(s, from, pkt, len, now_ms);
    } else if (op == TFTP_WRQ) {
      send_error(s->send, s->ctx, 0, from, TFTP_E_ACCESS, "read only");
    } else {
      s->n_bad++;
      send_error(s->send, s->ctx, 0, from, TFTP_E_ILLEGAL, "expected RRQ");
    }
    return;
  }
  // transfer port
  if (!s->busy) {
    s->n_bad++;
    return;
  }
  if (!tftp_peer_eq(from, &s->peer)) {
    s->n_bad++;
    send_error(s->send, s->ctx, local_tid, from, TFTP_E_TID, "unknown transfer ID");
    return;
  }
  if (op == TFTP_ERROR) {
    server_finish(s, false);
    return;
  }
  if (op != TFTP_ACK) {
    s->n_bad++;
    return;
  }
  uint16_t blk = rd16(pkt + 2);
  if (blk != s->block) {
    return; // duplicate/old ACK: never resend on it (Sorcerer's Apprentice)
  }
  if (s->last_len < TFTP_BLOCK) {
    server_finish(s, true); // final block acknowledged
    return;
  }
  s->block++;
  s->retries = 0;
  if (!server_send_block(s, now_ms)) {
    send_error(s->send, s->ctx, s->local_tid, &s->peer, TFTP_E_UNDEF, "read failed");
    server_finish(s, false);
  }
}

void tftp_server_tick(tftp_server *s, uint32_t now_ms) {
  if (!s->busy || now_ms - s->sent_at_ms < s->timeout_ms) {
    return;
  }
  if (++s->retries > s->max_retries) {
    send_error(s->send, s->ctx, s->local_tid, &s->peer, TFTP_E_UNDEF, "timeout");
    server_finish(s, false);
    return;
  }
  s->n_retx++;
  s->sent_at_ms = now_ms;
  s->send(s->ctx, s->local_tid, &s->peer, s->pkt, (uint16_t)(4 + s->last_len));
}

// ---------------------------------------------------------------- client

void tftp_client_init(tftp_client *c, tftp_send_fn send, tftp_write_fn write, void *ctx) {
  memset(c, 0, sizeof(*c));
  c->send = send;
  c->write = write;
  c->ctx = ctx;
  c->local_tid = 1;
  c->timeout_ms = 1000;
  c->max_retries = 5;
}

static void client_fail(tftp_client *c, int code, const char *msg) {
  c->state = TFTP_C_FAILED;
  c->error_code = code;
  snprintf(c->error_msg, sizeof(c->error_msg), "%s", msg);
}

int tftp_client_start(tftp_client *c, const tftp_peer *server, const char *name,
                      uint32_t now_ms) {
  size_t n = strlen(name);
  if (n == 0 || n >= TFTP_MAX_NAME) {
    return -1;
  }
  c->server = *server;
  c->tid_locked = false;
  c->expect = 1;
  c->received = 0;
  c->retries = 0;
  wr16(c->pkt, TFTP_RRQ);
  memcpy(c->pkt + 2, name, n + 1);
  memcpy(c->pkt + 2 + n + 1, "octet", 6);
  c->pkt_len = (uint16_t)(2 + n + 1 + 6);
  c->state = TFTP_C_RUNNING;
  c->sent_at_ms = now_ms;
  c->send(c->ctx, c->local_tid, &c->server, c->pkt, c->pkt_len);
  return 0;
}

static void client_ack(tftp_client *c, uint16_t blk, uint32_t now_ms) {
  wr16(c->pkt, TFTP_ACK);
  wr16(c->pkt + 2, blk);
  c->pkt_len = 4;
  c->sent_at_ms = now_ms;
  c->send(c->ctx, c->local_tid, &c->server, c->pkt, 4);
}

void tftp_client_rx(tftp_client *c, const tftp_peer *from, const uint8_t *pkt,
                    uint16_t len, uint32_t now_ms) {
  if (c->state == TFTP_C_IDLE || len < 4 || !same_host(from, &c->server)) {
    return;
  }
  if (!c->tid_locked) {
    c->server.port = from->port; // server's TID, fixed for the transfer
    c->tid_locked = true;
  } else if (from->port != c->server.port) {
    send_error(c->send, c->ctx, c->local_tid, from, TFTP_E_TID, "unknown transfer ID");
    return;
  }
  uint16_t op = rd16(pkt);
  if (op == TFTP_ERROR) {
    if (c->state == TFTP_C_RUNNING) {
      client_fail(c, rd16(pkt + 2), (const char *)pkt + 4);
    }
    return;
  }
  if (op != TFTP_DATA) {
    return;
  }
  uint16_t blk = rd16(pkt + 2);
  uint16_t dlen = (uint16_t)(len - 4);
  if (blk == (uint16_t)(c->expect - 1)) {
    client_ack(c, blk, now_ms); // our ACK was lost: re-ACK (also covers dally)
    return;
  }
  if (c->state != TFTP_C_RUNNING || blk != c->expect || dlen > TFTP_BLOCK) {
    return;
  }
  if (dlen && c->write(c->ctx, c->received, pkt + 4, dlen) != dlen) {
    send_error(c->send, c->ctx, c->local_tid, &c->server, TFTP_E_FULL, "write failed");
    client_fail(c, TFTP_E_FULL, "write failed");
    return;
  }
  c->received += dlen;
  c->retries = 0;
  client_ack(c, blk, now_ms);
  c->expect++;
  if (dlen < TFTP_BLOCK) {
    c->state = TFTP_C_DONE;
  }
}

void tftp_client_tick(tftp_client *c, uint32_t now_ms) {
  if (c->state != TFTP_C_RUNNING || now_ms - c->sent_at_ms < c->timeout_ms) {
    return;
  }
  if (++c->retries > c->max_retries) {
    client_fail(c, TFTP_E_UNDEF, "timeout");
    return;
  }
  // Before the server's TID is known, resend the RRQ to port 69.
  c->sent_at_ms = now_ms;
  c->send(c->ctx, c->local_tid, &c->server, c->pkt, c->pkt_len);
}
