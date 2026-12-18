// bm_tftp_tun.h -- TFTP read server (and a test client) over Sofar's
// UDP-over-pub/sub tunnel, on bm_core pub/sub.
//
// Tunnel (decoded from Spotter fw v2.16.11, see firmware/bm_n6/n6_bm_node.py):
// topic "udp/<destination node id, %016x>", type 1, version 1; payload =
// 8-byte big-endian UDP header (sport, dport, length incl. header, csum 0)
// + the TFTP datagram. Replies go to udp/<requesting node> with the ports
// swapped. The server answers RRQs on port 69 and sends DATA from TID 49169
// (the same TID the MicroPython node and the bm_sbc server use).
//
// The TFTP protocol itself is firmware/bm_tftp/tftp.c, unchanged: RFC 1350,
// octet, 512-byte blocks, options ignored (the Spotter has no blksize /
// windowsize support yet, per Sofar 2026-12-17).
//
// Files are memory buffers the application registers by name; the server
// reads them in place (no copy). A buffer must stay valid until it is
// replaced or removed; replacing or removing the file being served is
// refused (-EBUSY) so a transfer never reads freed memory.
//
// Everything runs in one cooperative task ("tftp_tun") plus the pub/sub
// callback (middleware task), so no locking is needed against the stack.
// bm_tftp_tun_file()/clear() must not run concurrently with the stack: on
// the N6 the caller masks PendSV around them.
#pragma once
#include <stdint.h>

#include "tftp.h"

#define BM_TFTP_TUN_TYPE 1
#define BM_TFTP_TUN_VERSION 1
#define BM_TFTP_TUN_TID 49169
#define BM_TFTP_TUN_CLIENT_PORT 49152
#define BM_TFTP_TUN_MAX_FILES 8
#define BM_TFTP_TUN_NAME_MAX 64

typedef struct {
  uint32_t tun_rx, tun_bad, tun_tx, tun_tx_fail;
  uint32_t done, aborted, retx, bad, busy, files;
  uint32_t last_bytes, last_ms; // last completed transfer
  uint32_t timeout_ms, max_retries;
} bm_tftp_tun_stats_t;

// Subscribe to udp/<own node id> and start the task. Idempotent.
int bm_tftp_tun_start(uint32_t timeout_ms, uint8_t max_retries);

// Register (data != NULL) or remove (data == NULL) a file. 0 on success,
// -16 (EBUSY) if that file is being served, -28 (ENOSPC) if the table is
// full, -22 (EINVAL) for a bad name or a size over TFTP_MAX_FILE.
int bm_tftp_tun_file(const char *name, uint16_t name_len, const uint8_t *data,
                     uint32_t len);

// Drop every file; a transfer in progress is aborted (no packet is sent).
void bm_tftp_tun_clear(void);

void bm_tftp_tun_get_stats(bm_tftp_tun_stats_t *out);

// ---- test client (the Spotter's part), desk tests only ----
// Pulls `name` from `server_node` into `write`. 0 if started.
int bm_tftp_tun_client_get(uint64_t server_node, const char *name,
                           tftp_write_fn write, void *ctx);
// TFTP_C_IDLE / RUNNING / DONE / FAILED, bytes received, error text.
tftp_client_state bm_tftp_tun_client_state(uint32_t *received, const char **err);
// Desk loss injection: drop this percentage of tunnel packets received.
void bm_tftp_tun_set_rx_drop_pct(uint32_t pct);
