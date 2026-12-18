// py_bm.c -- the `bm` MicroPython module for the OpenMV N6: runs the sealed
// bm_core stack blob (bm_n6c_stack.o, Makefile.n6) from a 1 ms soft-timer
// slot, which MicroPython executes in PendSV -- the same place lwIP and the
// Wi-Fi driver run. Python never calls into the stack directly: commands go
// through a ring that the slot drains; received pubs come back through a
// ring that Python drains with bm.recv().
//
//   import bm, machine
//   u = machine.UART(3, 115200, rxbuf=8192)       # P4 TX, P5 RX
//   bm.init(u, 0xBE9C000000000016)                 # starts the slot
//   bm.sub("udp/be9c000000000016")
//   bm.pub("bm_sbc/test", b"hi", 1, 2)
//   bm.spotter_log("hello from C")
//   bm.recv() -> (node_id, topic, data) | None
//   bm.stats() -> dict ; bm.log() -> str ; bm.reset_gap()
//   bm.tftp_file("snap.jpg", buf)   # serve buf (bytes/bytearray) by name
//   bm.tftp_file("snap.jpg")        # stop serving it; OSError(EBUSY) while
//                                   # it is being sent: retry later
//   bm.tftp_config(400, 15) ; bm.tftp_stats() -> dict
// TFTP files are read in place by the stack (no copy). The module keeps a
// reference to each buffer so the GC cannot free it; do not resize a
// bytearray that is registered. Soft reset drops the whole table.
//
// The UART is owned by the stack once bm.init() has it: RX bytes come from
// MicroPython's IRQ ring (uart_rx_any/uart_rx_char), TX goes straight into
// the USART's 16-byte FIFO from the slot (no blocking: whatever does not
// fit waits in the stack's TX ring for the next slot). On soft reset
// MicroPython deinits the UART and NULLs its slot in machine_uart_obj_all;
// the hooks see that and go quiet until bm.init() hands over a new UART.
// The stack itself (and its heartbeats) keep their state across soft
// resets: it lives in static memory, not the GC heap.

#include <string.h>

#include "extmod/modmachine.h"
#include "py/mperrno.h"
#include "py/mphal.h"
#include "py/objint.h"
#include "py/runtime.h"
#include "shared/runtime/softtimer.h"
#include "uart.h"

#include "bmn_api.h"   // copied next to this file by the build script

#define SLOT_MS 1
#define CMD_SLOTS 8
#define RX_SLOTS 8
#define TOPIC_MAX 96
#define DATA_MAX 1100

// ---- UART hooks (called from the slot) ------------------------------------

static machine_uart_obj_t *s_uart;
static uint8_t s_uart_id;

static bool uart_live(void) {
    return s_uart && s_uart_id &&
           MP_STATE_PORT(machine_uart_obj_all)[s_uart_id - 1] == s_uart;
}

size_t bm_n6c_link_read(uint8_t *buf, size_t max) {
    if (!uart_live()) {
        return 0;
    }
    size_t n = 0;
    while (n < max && uart_rx_any(s_uart)) {
        buf[n++] = (uint8_t)uart_rx_char(s_uart);
    }
    return n;
}

size_t bm_n6c_link_write(const uint8_t *buf, size_t len) {
    if (!uart_live()) {
        return 0;
    }
    USART_TypeDef *u = s_uart->uartx;
    size_t n = 0;
    while (n < len && (u->ISR & USART_ISR_TXE_TXFNF)) {
        u->TDR = buf[n++];
    }
    return n;
}

uint32_t bm_n6c_now_ms(void) { return mp_hal_ticks_ms(); }

// ---- rings ------------------------------------------------------------------

typedef struct {
    uint8_t kind;   // 1 pub, 2 sub, 3 spotter_log
    uint8_t type, version;
    uint16_t tlen, dlen;
    char topic[TOPIC_MAX];
    uint8_t data[DATA_MAX];
} Msg;

static Msg s_cmd[CMD_SLOTS];
static volatile uint32_t s_cmd_head, s_cmd_tail;   // thread pushes, slot pops
static Msg s_rx[RX_SLOTS];
static volatile uint32_t s_rx_head, s_rx_tail;     // slot pushes, thread pops
static uint32_t s_rx_dropped, s_cmd_rejected;

static void on_rx(uint64_t node, const char *topic, uint16_t tlen,
                  const uint8_t *data, uint16_t dlen, uint8_t type,
                  uint8_t version) {
    if (s_rx_head - s_rx_tail >= RX_SLOTS || tlen > TOPIC_MAX ||
        dlen + 8 > DATA_MAX) {
        s_rx_dropped++;
        return;
    }
    Msg *m = &s_rx[s_rx_head % RX_SLOTS];
    m->kind = 0;
    m->type = type;
    m->version = version;
    m->tlen = tlen;
    m->dlen = (uint16_t)(dlen + 8);
    memcpy(m->topic, topic, tlen);
    memcpy(m->data, &node, 8);   // node id rides in front of the data
    memcpy(m->data + 8, data, dlen);
    s_rx_head++;
}

// ---- the slot --------------------------------------------------------------

static soft_timer_entry_t s_timer;
static bool s_started;
static bool s_files_live;   // TFTP files registered since the UART came up

static void slot(soft_timer_entry_t *self) {
    (void)self;
    // Soft reset deinits every UART (and frees the GC heap the TFTP files
    // live in). The UART going dead is our soft-reset signal: drop the file
    // table before the stack can read a freed buffer.
    if (s_files_live && !uart_live()) {
        bmn_tftp_clear();
        s_files_live = false;
    }
    // The firmware sets MSPLIM (MSP stack limit) to the bottom of its main
    // stack. The coop task stacks live elsewhere (heap in DRAM), and this
    // slot runs in PendSV on the MSP, so lift the limit while the stack
    // runs and put it back after.
    uint32_t msplim;
    __asm volatile("mrs %0, msplim" : "=r"(msplim));
    __asm volatile("msr msplim, %0" ::"r"(0u));
    while (s_cmd_tail != s_cmd_head) {
        Msg *m = &s_cmd[s_cmd_tail % CMD_SLOTS];
        if (m->kind == 1) {
            bmn_pub(m->topic, m->tlen, m->data, m->dlen, m->type, m->version);
        } else if (m->kind == 2) {
            bmn_sub(m->topic, m->tlen, on_rx);
        } else if (m->kind == 3) {
            m->data[m->dlen] = 0;
            bmn_spotter_log((const char *)m->data, NULL);
        }
        s_cmd_tail++;
    }
    bmn_poll();
    __asm volatile("msr msplim, %0" ::"r"(msplim));
}

// ---- Python API ---------------------------------------------------------------

static mp_obj_t bm_init(mp_obj_t uart_in, mp_obj_t node_in) {
    if (!mp_obj_is_type(uart_in, &machine_uart_type)) {
        mp_raise_TypeError(MP_ERROR_TEXT("bm.init: need a machine.UART"));
    }
    machine_uart_obj_t *u = MP_OBJ_TO_PTR(uart_in);
    uint64_t node_id = 0;
    mp_obj_int_to_bytes(node_in, 8, (byte *)&node_id, false, false, true);
    MICROPY_PY_PENDSV_ENTER;
    s_uart = u;
    s_uart_id = u->uart_id;
    MICROPY_PY_PENDSV_EXIT;
    if (!s_started) {
        int rc = bmn_init(node_id, "bm_n6c", "bm_n6c P1");
        if (rc != 0) {
            mp_raise_msg_varg(&mp_type_RuntimeError,
                              MP_ERROR_TEXT("bm.init: stack init failed (%d)"), rc);
        }
        soft_timer_static_init(&s_timer, SOFT_TIMER_MODE_PERIODIC, SLOT_MS, slot);
        soft_timer_insert(&s_timer, SLOT_MS);
        s_started = true;
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(bm_init_obj, bm_init);

static void cmd_push(uint8_t kind, mp_obj_t topic_in, const void *data,
                     size_t dlen, uint8_t type, uint8_t version) {
    size_t tlen = 0;
    const char *topic = topic_in == mp_const_none ? "" : mp_obj_str_get_data(topic_in, &tlen);
    if (tlen > TOPIC_MAX || dlen + 1 > DATA_MAX) {
        mp_raise_ValueError(MP_ERROR_TEXT("bm: topic or data too long"));
    }
    if (!s_started) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("bm: call bm.init first"));
    }
    MICROPY_PY_PENDSV_ENTER;
    bool full = s_cmd_head - s_cmd_tail >= CMD_SLOTS;
    if (!full) {
        Msg *m = &s_cmd[s_cmd_head % CMD_SLOTS];
        m->kind = kind;
        m->type = type;
        m->version = version;
        m->tlen = (uint16_t)tlen;
        m->dlen = (uint16_t)dlen;
        memcpy(m->topic, topic, tlen);
        memcpy(m->data, data, dlen);
        s_cmd_head++;
    } else {
        s_cmd_rejected++;
    }
    MICROPY_PY_PENDSV_EXIT;
    if (full) {
        mp_raise_OSError(MP_EAGAIN);
    }
}

static mp_obj_t bm_pub(size_t n_args, const mp_obj_t *args) {
    mp_buffer_info_t b;
    mp_get_buffer_raise(args[1], &b, MP_BUFFER_READ);
    uint8_t type = n_args > 2 ? mp_obj_get_int(args[2]) : 1;
    uint8_t version = n_args > 3 ? mp_obj_get_int(args[3]) : 2;
    cmd_push(1, args[0], b.buf, b.len, type, version);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(bm_pub_obj, 2, 4, bm_pub);

static mp_obj_t bm_sub(mp_obj_t topic_in) {
    cmd_push(2, topic_in, NULL, 0, 0, 0);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(bm_sub_obj, bm_sub);

static mp_obj_t bm_spotter_log(mp_obj_t text_in) {
    size_t n;
    const char *t = mp_obj_str_get_data(text_in, &n);
    cmd_push(3, mp_const_none, t, n, 0, 0);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(bm_spotter_log_obj, bm_spotter_log);

static mp_obj_t bm_recv(void) {
    Msg m;
    bool have = false;
    MICROPY_PY_PENDSV_ENTER;
    if (s_rx_tail != s_rx_head) {
        m = s_rx[s_rx_tail % RX_SLOTS];
        s_rx_tail++;
        have = true;
    }
    MICROPY_PY_PENDSV_EXIT;
    if (!have) {
        return mp_const_none;
    }
    uint64_t node;
    memcpy(&node, m.data, 8);
    mp_obj_t t[3] = {
        mp_obj_new_int_from_ull(node),
        mp_obj_new_str(m.topic, m.tlen),
        mp_obj_new_bytes(m.data + 8, m.dlen - 8),
    };
    return mp_obj_new_tuple(3, t);
}
static MP_DEFINE_CONST_FUN_OBJ_0(bm_recv_obj, bm_recv);

static mp_obj_t bm_log(void) {
    static char buf[2048];
    vstr_t v;
    vstr_init(&v, 256);
    for (;;) {
        MICROPY_PY_PENDSV_ENTER;
        size_t n = bmn_log_read(buf, sizeof(buf));
        MICROPY_PY_PENDSV_EXIT;
        if (n == 0) {
            break;
        }
        vstr_add_strn(&v, buf, n);
    }
    return mp_obj_new_str_from_vstr(&v);
}
static MP_DEFINE_CONST_FUN_OBJ_0(bm_log_obj, bm_log);

static mp_obj_t bm_reset_gap(void) {
    MICROPY_PY_PENDSV_ENTER;
    bmn_reset_gap();
    MICROPY_PY_PENDSV_EXIT;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(bm_reset_gap_obj, bm_reset_gap);

#define KV(k, v) mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_##k), mp_obj_new_int_from_uint(v))

static mp_obj_t bm_stats(void) {
    static bmn_stats_t s;
    MICROPY_PY_PENDSV_ENTER;
    bmn_get_stats(&s);
    MICROPY_PY_PENDSV_EXIT;
    mp_obj_t d = mp_obj_new_dict(40);
    KV(up, s.up);
    KV(polls, s.polls);
    KV(max_poll_ms, s.max_poll_ms);
    KV(max_gap_ms, s.max_gap_ms);
    KV(tasks, s.tasks);
    KV(switches, s.switches);
    KV(timers_fired, s.timers_fired);
    KV(budget_hits, s.budget_hits);
    KV(nonblock_fails, s.nonblock_fails);
    KV(stack_peak_max, s.stack_peak_max);
    KV(stack_size_min, s.stack_size_min);
    KV(rx_bytes, s.rx_bytes);
    KV(rx_frames, s.rx_frames);
    KV(rx_bad_frames, s.rx_bad_frames);
    KV(rx_overruns, s.rx_overruns);
    KV(tx_frames, s.tx_frames);
    KV(tx_bytes, s.tx_bytes);
    KV(tx_dropped, s.tx_dropped);
    KV(tx_ring_peak, s.tx_ring_peak);
    KV(heap_capacity, s.heap_capacity);
    KV(heap_in_use, s.heap_in_use);
    KV(heap_peak, s.heap_peak);
    KV(heap_failures, s.heap_failures);
    KV(log_dropped, s.log_dropped);
    KV(fatal, s.fatal);
    KV(rx_dropped, s_rx_dropped);
    KV(cmd_rejected, s_cmd_rejected);
    KV(uart_live, uart_live());
    mp_obj_t nb[BMN_MAX_NEIGHBORS];
    for (uint32_t i = 0; i < s.n_neighbors; i++) {
        nb[i] = mp_obj_new_int_from_ull(s.neighbors[i]);
    }
    mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(MP_QSTR_neighbors),
                      mp_obj_new_list(s.n_neighbors, nb));
    return d;
}
static MP_DEFINE_CONST_FUN_OBJ_0(bm_stats_obj, bm_stats);

// ---- TFTP ---------------------------------------------------------------------

MP_REGISTER_ROOT_POINTER(mp_obj_t bm_tftp_bufs);

static mp_obj_t bm_tftp_file(size_t n_args, const mp_obj_t *args) {
    if (!s_started || !uart_live()) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("bm: call bm.init first"));
    }
    size_t nlen;
    const char *name = mp_obj_str_get_data(args[0], &nlen);
    mp_buffer_info_t b = {0};
    bool add = n_args > 1 && args[1] != mp_const_none;
    if (add) {
        mp_get_buffer_raise(args[1], &b, MP_BUFFER_READ);
    }
    if (!s_files_live) {
        // first file since bm.init / soft reset: any old dict is from a
        // previous GC heap, never touch it
        MP_STATE_PORT(bm_tftp_bufs) = mp_obj_new_dict(4);
    }
    MICROPY_PY_PENDSV_ENTER;
    int rc = bmn_tftp_file(name, (uint16_t)nlen, add ? b.buf : NULL, (uint32_t)b.len);
    if (rc == 0) {
        s_files_live = true;
    }
    MICROPY_PY_PENDSV_EXIT;
    if (rc == -16) {
        mp_raise_OSError(MP_EBUSY);
    } else if (rc == -28) {
        mp_raise_OSError(MP_ENOSPC);
    } else if (rc != 0) {
        mp_raise_msg_varg(&mp_type_ValueError, MP_ERROR_TEXT("bm.tftp_file: rc %d"), rc);
    }
    // keep the buffer alive exactly as long as the stack may read it
    mp_obj_t d = MP_STATE_PORT(bm_tftp_bufs);
    if (add) {
        mp_obj_dict_store(d, args[0], args[1]);
    } else if (mp_obj_dict_get_map(d)->used) {
        mp_map_lookup(mp_obj_dict_get_map(d), args[0], MP_MAP_LOOKUP_REMOVE_IF_FOUND);
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(bm_tftp_file_obj, 1, 2, bm_tftp_file);

static mp_obj_t bm_tftp_config(mp_obj_t tmo_in, mp_obj_t retries_in) {
    MICROPY_PY_PENDSV_ENTER;
    int rc = bmn_tftp_config(mp_obj_get_int(tmo_in), mp_obj_get_int(retries_in));
    MICROPY_PY_PENDSV_EXIT;
    if (rc != 0) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("bm: call bm.init first"));
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(bm_tftp_config_obj, bm_tftp_config);

static mp_obj_t bm_tftp_stats(void) {
    bmn_tftp_stats_t s;
    MICROPY_PY_PENDSV_ENTER;
    bmn_tftp_get_stats(&s);
    MICROPY_PY_PENDSV_EXIT;
    mp_obj_t d = mp_obj_new_dict(16);
    KV(tun_rx, s.tun_rx);
    KV(tun_bad, s.tun_bad);
    KV(tun_tx, s.tun_tx);
    KV(tun_tx_fail, s.tun_tx_fail);
    KV(done, s.done);
    KV(aborted, s.aborted);
    KV(retx, s.retx);
    KV(bad, s.bad);
    KV(busy, s.busy);
    KV(files, s.files);
    KV(last_bytes, s.last_bytes);
    KV(last_ms, s.last_ms);
    KV(timeout_ms, s.timeout_ms);
    KV(max_retries, s.max_retries);
    return d;
}
static MP_DEFINE_CONST_FUN_OBJ_0(bm_tftp_stats_obj, bm_tftp_stats);

static const mp_rom_map_elem_t bm_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_bm) },
    { MP_ROM_QSTR(MP_QSTR_init), MP_ROM_PTR(&bm_init_obj) },
    { MP_ROM_QSTR(MP_QSTR_pub), MP_ROM_PTR(&bm_pub_obj) },
    { MP_ROM_QSTR(MP_QSTR_sub), MP_ROM_PTR(&bm_sub_obj) },
    { MP_ROM_QSTR(MP_QSTR_spotter_log), MP_ROM_PTR(&bm_spotter_log_obj) },
    { MP_ROM_QSTR(MP_QSTR_recv), MP_ROM_PTR(&bm_recv_obj) },
    { MP_ROM_QSTR(MP_QSTR_log), MP_ROM_PTR(&bm_log_obj) },
    { MP_ROM_QSTR(MP_QSTR_stats), MP_ROM_PTR(&bm_stats_obj) },
    { MP_ROM_QSTR(MP_QSTR_reset_gap), MP_ROM_PTR(&bm_reset_gap_obj) },
    { MP_ROM_QSTR(MP_QSTR_tftp_file), MP_ROM_PTR(&bm_tftp_file_obj) },
    { MP_ROM_QSTR(MP_QSTR_tftp_config), MP_ROM_PTR(&bm_tftp_config_obj) },
    { MP_ROM_QSTR(MP_QSTR_tftp_stats), MP_ROM_PTR(&bm_tftp_stats_obj) },
};
static MP_DEFINE_CONST_DICT(bm_globals, bm_globals_table);

const mp_obj_module_t bm_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&bm_globals,
};

MP_REGISTER_MODULE(MP_QSTR_bm, bm_module);
