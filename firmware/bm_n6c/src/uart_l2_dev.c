// uart_l2_dev.c -- see uart_l2_dev.h. Link semantics follow bm_sbc's
// gateway_device.cpp (pinned 49bb06c): the UART port is reported UP on
// enable and never reported DOWN, because a serial stream has no carrier
// and a heartbeat gap under load must not tear the link down (bm_sbc #40).

#include <string.h>

#include "bm_config.h"
#include "cobs.h"   // frame_codec.h uses COBS_ENCODE_MAX without including it
#include "crc32c.h"
#include "frame_codec.h"
#include "uart_l2_dev.h"

static struct {
    NetworkDeviceCallbacks callbacks;   // l2 fills these at bm_l2_init
    uint8_t rx_accum[FRAME_CODEC_MAX_WIRE_SIZE];
    size_t rx_len;
    bool rx_overrun;   // drop bytes until the next delimiter
    bool rx_synced;    // seen a delimiter since start: bytes before it are a
                       // frame we joined partway (N6 boots mid-stream)
    uint8_t l2_frame[FRAME_CODEC_MAX_L2_SIZE];
    uint8_t tx_ring[UART_L2_TX_RING];
    uint32_t tx_head, tx_count;
    bool enabled;
    uart_l2_stats_t st;
} DEV;

static void tx_push_link(void) {
    while (DEV.tx_count) {
        uint32_t chunk = DEV.tx_count;
        if (DEV.tx_head + chunk > UART_L2_TX_RING) {
            chunk = UART_L2_TX_RING - DEV.tx_head;
        }
        size_t n = bm_n6c_link_write(&DEV.tx_ring[DEV.tx_head], chunk);
        if (n == 0) {
            return;
        }
        DEV.tx_head = (DEV.tx_head + (uint32_t)n) % UART_L2_TX_RING;
        DEV.tx_count -= (uint32_t)n;
    }
}

static BmErr dev_send(void *self, uint8_t *data, size_t length, uint8_t port) {
    (void)self;
    if (!data || length == 0) {
        return BmEINVAL;
    }
    if (port != 0 && port != UART_L2_PORT) {
        return BmEINVAL;
    }
    static uint8_t wire[FRAME_CODEC_MAX_WIRE_SIZE];
    size_t n = frame_encode(wire, sizeof(wire), data, length);
    if (n == 0) {
        DEV.st.tx_dropped++;
        bm_debug("uart_l2: encode failed (%u B frame)\n", (unsigned)length);
        return BmEINVAL;
    }
    if (DEV.tx_count + n > UART_L2_TX_RING) {
        DEV.st.tx_dropped++;
        bm_debug("uart_l2: tx ring full (%u + %u B), frame dropped\n",
                 (unsigned)DEV.tx_count, (unsigned)n);
        return BmENOMEM;
    }
    uint32_t tail = (DEV.tx_head + DEV.tx_count) % UART_L2_TX_RING;
    for (size_t i = 0; i < n; i++) {
        DEV.tx_ring[(tail + i) % UART_L2_TX_RING] = wire[i];
    }
    DEV.tx_count += (uint32_t)n;
    if (DEV.tx_count > DEV.st.tx_ring_peak) {
        DEV.st.tx_ring_peak = DEV.tx_count;
    }
    DEV.st.tx_frames++;
    DEV.st.tx_bytes += (uint32_t)n;
    tx_push_link();
    return BmOK;
}

static BmErr dev_enable(void *self) {
    (void)self;
    DEV.enabled = true;
    if (DEV.callbacks.link_change) {
        DEV.callbacks.link_change(UART_L2_PORT - 1, true);   // 0-based
    }
    return BmOK;
}

static BmErr dev_disable(void *self) {
    (void)self;
    DEV.enabled = false;
    if (DEV.callbacks.link_change) {
        DEV.callbacks.link_change(UART_L2_PORT - 1, false);
    }
    return BmOK;
}

static BmErr dev_enable_port(void *self, uint8_t port_num) {
    (void)self;
    return port_num == UART_L2_PORT ? BmOK : BmEINVAL;
}

static BmErr dev_disable_port(void *self, uint8_t port_num) {
    (void)self;
    return port_num == UART_L2_PORT ? BmOK : BmEINVAL;
}

static BmErr dev_retry_negotiation(void *self, uint8_t port_index,
                                   bool *renegotiated) {
    (void)self;
    (void)port_index;
    if (renegotiated) {
        *renegotiated = false;   // nothing to negotiate on a UART
    }
    return BmOK;
}

static uint8_t dev_num_ports(void) { return 1; }

static BmErr dev_port_stats(void *self, uint8_t port_index, void *stats) {
    (void)self;
    (void)port_index;
    (void)stats;
    return BmOK;
}

static BmErr dev_handle_interrupt(void *self) {
    (void)self;
    return BmOK;
}

static const NetworkDeviceTrait TRAIT = {
    .send = dev_send,
    .enable = dev_enable,
    .disable = dev_disable,
    .enable_port = dev_enable_port,
    .disable_port = dev_disable_port,
    .retry_negotiation = dev_retry_negotiation,
    .num_ports = dev_num_ports,
    .port_stats = dev_port_stats,
    .handle_interrupt = dev_handle_interrupt,
};

NetworkDevice uart_l2_dev_get(void) {
    NetworkDevice d = {
        .self = NULL,
        .trait = &TRAIT,
        .callbacks = &DEV.callbacks,
    };
    return d;
}

// A frame frame_decode() refused: say why in the log, with its first bytes,
// so a rare bad frame can be told apart (wire noise vs a frame we can't
// take, e.g. longer than 1522). Soak 2026-12-20: one bad frame every 4 h,
// each in a window where the Spotter logged "Network configuration change".
static void log_bad_frame(const uint8_t *wire, size_t wire_len) {
    static uint8_t dec[FRAME_CODEC_MAX_WIRE_SIZE];
    size_t dl = cobs_decode(dec, sizeof(dec), wire, wire_len);
    const char *why = "ok?";
    unsigned flen = dl >= 2 ? ((unsigned)dec[0] << 8) | dec[1] : 0;
    if (dl == 0) {
        why = "cobs";
    } else if (dl < FRAME_CODEC_OVERHEAD) {
        why = "short";
    } else if (flen == 0 || flen > FRAME_CODEC_MAX_L2_SIZE) {
        why = "len>max";
    } else if (dl != 2 + (size_t)flen + 4) {
        why = "len!=dec";
    } else {
        uint32_t c = crc32c(dec, 2 + flen);
        uint32_t r = ((uint32_t)dec[2 + flen] << 24) | ((uint32_t)dec[3 + flen] << 16) |
                     ((uint32_t)dec[4 + flen] << 8) | dec[5 + flen];
        why = c != r ? "crc" : "ok?";
    }
    char hex[2 * 24 + 1];
    size_t k = dl < 24 ? dl : 24;
    static const char H[] = "0123456789abcdef";
    for (size_t i = 0; i < k; i++) {
        hex[2 * i] = H[dec[i] >> 4];
        hex[2 * i + 1] = H[dec[i] & 15];
    }
    hex[2 * k] = 0;
    bm_n6c_log("BADFRAME %s wire=%u dec=%u flen=%u rx=%lu head=%s", why,
               (unsigned)wire_len, (unsigned)dl, flen,
               (unsigned long)DEV.st.rx_frames, hex);
}

static uint32_t rx_byte(uint8_t b) {
    if (b != 0x00) {
        if (DEV.rx_overrun) {
            return 0;
        }
        if (DEV.rx_len >= sizeof(DEV.rx_accum)) {
            DEV.rx_overrun = true;
            DEV.rx_len = 0;
            DEV.st.rx_overruns++;
            bm_n6c_log("RXOVERRUN rx=%lu", (unsigned long)DEV.st.rx_frames);
            return 0;
        }
        DEV.rx_accum[DEV.rx_len++] = b;
        return 0;
    }
    // delimiter
    DEV.rx_overrun = false;
    if (!DEV.rx_synced) {
        // Soak 2026-12-21: all 4 BADFRAMEs came 0.2-0.3 s after boot with
        // rx=0, one starting mid-way into a bridge packet. Not a link fault:
        // drop whatever came before the first delimiter.
        DEV.rx_synced = true;
        if (DEV.rx_len) {
            bm_n6c_log("RXSYNC dropped %u bytes before the first delimiter",
                       (unsigned)DEV.rx_len);
        }
        DEV.rx_len = 0;
        return 0;
    }
    if (DEV.rx_len == 0) {
        return 0;
    }
    size_t n = frame_decode(DEV.l2_frame, sizeof(DEV.l2_frame), DEV.rx_accum,
                            DEV.rx_len);
    if (n == 0) {
        DEV.st.rx_bad_frames++;
        log_bad_frame(DEV.rx_accum, DEV.rx_len);
        DEV.rx_len = 0;
        return 0;
    }
    DEV.rx_len = 0;
    DEV.st.rx_frames++;
    if (DEV.enabled && DEV.callbacks.receive) {
        DEV.callbacks.receive(UART_L2_PORT, DEV.l2_frame, n);
        return 1;
    }
    return 0;
}

uint32_t uart_l2_dev_poll(void) {
    uint32_t frames = 0;
    uint8_t buf[256];
    size_t n;
    while ((n = bm_n6c_link_read(buf, sizeof(buf))) > 0) {
        DEV.st.rx_bytes += (uint32_t)n;
        for (size_t i = 0; i < n; i++) {
            frames += rx_byte(buf[i]);
        }
    }
    tx_push_link();
    return frames;
}

int uart_l2_dev_tx_pending(void) { return DEV.tx_count != 0; }

void uart_l2_dev_get_stats(uart_l2_stats_t *out) { *out = DEV.st; }
