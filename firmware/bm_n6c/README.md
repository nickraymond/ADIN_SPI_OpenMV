# bm_n6c — the N6 Bristlemouth node in C (bm_core on a cooperative OS layer)

Successor to `../bm_n6` (the MicroPython node that works today). Plan and
option choice: the 2026-12-16 assessment "Porting the N6 Bristlemouth node to
C" (option A). Nick picked this as the next active work on 2026-12-18.

## What it is

Upstream **bm_core @ c77daa8**, compiled **unmodified**, on:

| Piece | File | Replaces |
|---|---|---|
| Cooperative `bm_os.h` | `src/bm_coop.c` | `bm_freertos.c` / `bm_posix.c` |
| Context switch seam | `src/coop_ctx.h` (+ `host/coop_ctx_host.c`) | FreeRTOS port |
| lwIP NO_SYS mapping | `src/lwip_nosys_shim.h` (force-included into `bm_lwip.c` only) | lwIP tcpip thread |
| uart_l2 network device | `src/uart_l2_dev.c` + `vendor/uart_l2` (bm_sbc's codec, byte-identical) | `../bm_bridge/uart_codec.py` |
| Init ladder + one poll | `src/bm_node.c` | bm_sbc `runtime.cpp` |
| Config/DFU/RTC backends | `src/bm_stubs.c` (from `../bm_he`) | |

### Deviation from the plan: coroutines, not step functions

The assessment proposed refactoring bm_core's six `while(1){wait; handle;}`
task loops into step functions. bm_coop instead runs each bm_core task as a
**stackful coroutine** that only yields inside a bm_os call that would block
(queue empty/full, semaphore taken, stream buffer, `bm_delay`). Effect:

- **zero bm_core source patches** (the plan expected ~6 loop refactors plus a
  `bm_lwip.c` NO_SYS patch; the lwIP delta is now a 3-macro force-include)
- the fork-drift risk in the assessment's risk table goes away: we build
  upstream as-is and can move the pin like any other node
- the cost is one stack per task (7 tasks; peaks measured below) and a small
  arch switch (`coop_ctx_cm55.c`, Phase 1)

Still true from the plan: everything runs in **one** context (desk: main
loop; N6: the PendSV dispatch slot), no locks between stack parts, Python
only enqueues.

## Phase 0 (desk) — PASSED 2026-12-18

```bash
./deps.sh                               # bm_core c77daa8, bm_sbc 49bb06c, lwIP 2.2.1
make -f Makefile.host -j4               # build/host/bm_n6c_host
make -f Makefile.host test              # bm_coop unit tests
host/p0_interop.sh <bm_sbc_multinode>   # vs a real bm_sbc node over a pty
python3 host/p0_vs_micropython.py       # vs the MicroPython node's code over a pty
```

(bm_sbc: `cd deps/bm_sbc && cmake --preset all && cmake --build --preset all`;
needs CMake >= 3.29.)

| Gate check | Result |
|---|---|
| bm_coop unit tests (queue FIFO/front, binary vs mutex semaphores, timers one-shot/auto/stop, priority order, stream buffer, delay, no-block outside a task) | 32/32 |
| vs bm_sbc: neighbors both ways, ping both ways, pub/sub both ways, neighbor-table reply, sys_info service reply, topology walk (2 nodes) | 10/10 |
| vs bm_sbc: 300 pubs at 20 ms, C → bm_sbc | 300/300 delivered, 0 uart_l2 bad frames, 0 TX drops |
| vs MicroPython node: C heartbeat **byte-identical** to `s10_peer.build_frame` for the same id/boot/lease/egress | yes |
| vs MicroPython node: neighbors both ways, C ping answered, pubs both ways, 0 checksum failures | 6/6 |
| Longest single poll / longest gap between polls (desk, 1 kHz loop) | 1 ms / 22 ms |

Per-task stack peaks on the desk (x86-64, so larger than on the M55):
L2 1.8 KB, BCMP 3.4 KB, Middleware 3.3 KB, DFU 3.1 KB, topology 3.1 KB,
timer_cb 0.3 KB, timers 0.25 KB.

Found on the way: `bcmp_topology_start()` reuses the single
`bcmp_request_neighbor_table()` callback slot, so a direct neighbor-table
request issued just before a topology walk silently loses its reply. Not a
port bug; the test spaces them 3 s apart.

## Phase 1 (N6 over UART) — next

`bm` module in the PR #3247 OpenMV N6 build: `coop_ctx_cm55.c`, a static
`bm_malloc` heap outside the GC, UART3 RX/TX rings as the link hooks, OpenMV's
lwIP (`BM_N6C_LWIP_ALREADY_INIT`), `bm_node_poll()` from a PendSV slot, and
the timing gate (heartbeats + TFTP resend timer on time while Python records
1080p H.264 and runs the detector; `bm_node_stats_t.max_gap_ms` is the
number).
