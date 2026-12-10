# bm_n6 — the N6 as a MicroPython Bristlemouth node (Phase 3 MVP)

Nick 2026-12-10: MicroPython BM node first (prove the bus end to end),
bm_core C port after, on a known-good link. Sandbox code, not production.

Why not bm_core straight away: the N6 is one Cortex-M55 running OpenMV's
MicroPython stm32 port with no RTOS. On the AE3, bm_core had the HE core and
FreeRTOS to itself (`firmware/bm_he`); the N6 has nothing like that, so a C
port needs a bm_os shim under MicroPython. That is the open risk.

Link: N6 UART3, **P4 = TX, P5 = RX, 3.3 V, not 5 V tolerant**
([OpenMV N6 quickref](https://docs.openmv.io/openmvcam/quickref/openmv-n6.html)).
P4/P5 are also I2C2 for the `fir` driver: don't use both. Wiring to the dev
kit mote (native_serial_bridge, 115200 8N1) = the same wires the Pi used:

| was on nereus001 | goes to N6 |
|---|---|
| pin 8 GPIO14 TXD (to mote RX) | P4 (UART3 TX) |
| pin 10 GPIO15 RXD (from mote TX) | P5 (UART3 RX) |
| pin 6 GND | GND |

Reused, unchanged: `../bm_bridge/uart_codec.py` (byte-exact `uart_l2`
codec, MicroPython + CPython) and `../bm_he/s10_peer.py` (BCMP frame
builders/parser).

## Step 1: `n6_bm_sniff.py` — listen only

Decodes frames on UART3 for 30 s and checks CRC-32C, BCMP checksums and
heartbeats from the mote (29ee0f24d2ebf5ca). Sends nothing. Ends with a
VERDICT line. Host test: `python3 host_test/test_sniff.py` (7/7, 2026-12-10).
Not yet verified on the board: that uart_codec's viper paths compile on the
N6's MicroPython (they did on the AE3).

Run (the N6 is on nereus000's USB; check the workbench runner/preflight
first — one owner per port):

    N6=/dev/serial/by-id/usb-MicroPython_Pyboard_Virtual_Comm_Port_in_FS_Mode_10003500025043364d343000-if00
    mpremote connect $N6 cp ../bm_bridge/uart_codec.py :uart_codec.py
    mpremote connect $N6 cp ../bm_he/s10_peer.py :s10_peer.py
    mpremote connect $N6 run n6_bm_sniff.py

Step 1 result (2026-12-10, N6 on the Mac's USB): **PASS**. In 30 s: 26,358 B, 135
frames, 0 CRC errors, 0 BCMP checksum errors, 3 mote heartbeats. The first
wiring had TX and RX crossed; pin probing showed it, and swapping them fixed it.

## Step 2: `n6_bm_node.py` — the N6 transmits

Node id `be9c000000000016` (sandbox). Sends a heartbeat every 10 s. Answers
NeighborTableRequest (to its own id, or 0 = all nodes) with a
NeighborTableReply sent to the request's destination, and answers
EchoRequest (ping). It does not yet answer DeviceInfoRequest. Runs 120 s and
ends with a VERDICT line. Run `bm topo` on the Spotter while it runs. Host
test: `python3 host_test/test_node.py` (14/14).

    mpremote connect $N6 run n6_bm_node.py

Step 2 result (2026-12-10): **PASS**. 12 heartbeats each way, 0 CRC errors,
and both of the bridge's neighbor-table requests answered. The bridge's topology
sampler listed `be9c000000000016`. The console `bm topo` printed a stale,
cached list. `bm ping` printed nothing (syntax unknown).

## Step 2b: standalone, logging to the Spotter's SD — `n6_bm_main.py`

Copy as `/flash/main.py` (install lines in the file's header). From power-up
it is the BM node, and every 10 s it sends one `spotter_log` line to
`spotter/fprintf`, file `n6_test.log`. The Spotter writes it to
`/bm/be9c000000000016/NNNN_n6_test.log` and echoes it on its console.
Escape hatch: create `/flash/NO_BM` to stop main.py from starting the node.

The pub/sub frames were checked against frames bm_core itself sent
(`host_test/test_pub.py`, captured from a bm_sbc app calling `spotter_log`).
They match except for the source MAC and the UDP checksum. bm_sbc's Linux stack writes the
UDP checksum byte-swapped (not RFC-valid). Ours is RFC-valid. The
Spotter accepted bm_sbc's swapped value in Phase 1, so it does not appear
to check UDP checksums. Host tests: node 14/14, pub 2/2, main-loop smoke
pass, sniff 7/7.

Step 2b result (2026-12-10): **PASS**. After a hard reset, with nothing on the
Mac touching it, the N6 wrote a row every 10 s to
`/bm/be9c000000000016/0055_n6_test.log`. The Spotter does NOT echo
`spotter/fprintf` lines to its console; only `spotter/printf` shows there.

## Step 3: the N6 serves a JPEG over TFTP — `n6_snap_main.py` + `n6_tftp.py`

`n6_tftp.py` ports `../bm_tftp/tftp.c` (server side) to MicroPython, with a
3 s block timeout (Phase 2B saw 1 s retransmits behind the UART). The node
now takes several UARTs as BM ports. It forwards ff03::/16 frames between
ports and sends TFTP replies to ff03::1 out of the client's own port only.
`n6_snap_main.py` (as `/flash/main.py`) uses UART3 to the mote and UART4
(P2 = TX, P3 = RX) to a test client. Each RRQ for `snap.jpg` takes a fresh
VGA JPEG (q=60), and its size and sha256 go to the Spotter's SD.

Cloud end-to-end, 2026-12-10: `host_test/e2e_pty.py` runs this node under
CPython on a pty, and a **real bm_sbc node** (bm_core + uart_l2, tftp_node
client) fetches from it. 53,000 B and 93,253 B both matched sha256, with 0
retransmits and 0 CRC errors. Unit tests: `test_tftp_py.py` 9/9. Not yet run
on the N6, and the camera path (`csi`) is untested here.

Bench: wire nereus001 to the N6's UART4 (Pi pin 8 → P3, pin 10 ← P2, GND),
install the files and `n6_snap_main.py` as `main.py`, then on the Pi run
`pi_fetch_n6.sh`.
