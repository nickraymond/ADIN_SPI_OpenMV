// uart_l2_dev.h -- a one-port bm_core NetworkDevice over a byte stream,
// framed with bm_sbc's uart_l2 codec (vendor/uart_l2). This is what the
// MicroPython node does today in uart_codec.py, in C, under bm_core.
//
// The device never blocks and owns no thread. The platform supplies two
// non-blocking byte hooks (desk: a pty fd; N6: UART3 rings):
//
//   size_t bm_n6c_link_read(uint8_t *buf, size_t max);   // 0 = nothing yet
//   size_t bm_n6c_link_write(const uint8_t *buf, size_t len);  // accepted
//
// uart_l2_dev_poll() is called from the stack slot: it drains RX bytes,
// decodes whole frames and hands them to L2, and pushes pending TX bytes.
#ifndef UART_L2_DEV_H
#define UART_L2_DEV_H

#include <stddef.h>
#include <stdint.h>

#include "network_device.h"

// The UART is BM port 1 of this node (a mote's UART is its port 3; our
// side is a plain single-port node, as the MicroPython node was).
#define UART_L2_PORT 1u

// TX bytes buffered between send() and the link. At 115200 baud a full
// 1514 B frame is ~1.7 KB on the wire; 16 KB holds ~9 of them.
#ifndef UART_L2_TX_RING
#define UART_L2_TX_RING (16u * 1024u)
#endif

typedef struct {
    uint32_t rx_bytes, rx_frames, rx_bad_frames, rx_overruns;
    uint32_t tx_frames, tx_bytes, tx_dropped;
    uint32_t tx_ring_peak;
} uart_l2_stats_t;

NetworkDevice uart_l2_dev_get(void);
// Returns the number of frames delivered up.
uint32_t uart_l2_dev_poll(void);
// True while encoded TX bytes are still waiting for the link.
int uart_l2_dev_tx_pending(void);
void uart_l2_dev_get_stats(uart_l2_stats_t *out);

size_t bm_n6c_link_read(uint8_t *buf, size_t max);
size_t bm_n6c_link_write(const uint8_t *buf, size_t len);

#endif
