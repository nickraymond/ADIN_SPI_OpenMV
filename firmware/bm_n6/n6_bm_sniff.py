# n6_bm_sniff.py -- Phase 3 MVP step 1: is the N6 <-> mote UART link good?
#
# Listens on the N6's UART3 (P4 = TX, P5 = RX, 3.3 V; OpenMV N6 quickref)
# wired to the dev kit mote running Sofar's native_serial_bridge, decodes
# bm_sbc `uart_l2` frames (COBS + 2-byte length + L2 + CRC-32C) and parses
# the BCMP inside. Transmits NOTHING: a pure listener cannot disturb the bus.
#
# The mote sends BCMP heartbeats out of its UART port on its own, so a good
# link shows heartbeats from node 29ee0f24d2ebf5ca with CRC and BCMP
# checksums passing.
#
# Needs on /flash (copy with mpremote cp): uart_codec.py
# (firmware/bm_bridge) and s10_peer.py (firmware/bm_he).
#
#   mpremote connect <N6 by-id> cp ../bm_bridge/uart_codec.py :uart_codec.py
#   mpremote connect <N6 by-id> cp ../bm_he/s10_peer.py :s10_peer.py
#   mpremote connect <N6 by-id> run n6_bm_sniff.py
#
# Ends with one VERDICT line. No VERDICT = it did not finish = failed.

import uart_codec
import s10_peer

MOTE_NODE_ID = 0x29EE0F24D2EBF5CA
RUN_S = 30
UART_ID = 3
BAUD = 115200

# One leading decode error is expected: we start listening mid-frame and
# COBS resyncs at the next 0x00. More than that means wiring/baud/noise.
MAX_START_ERRORS = 1


class Sniffer:
    """Byte stream in -> counters. Host-testable (no machine import)."""

    def __init__(self):
        self.split = uart_codec.StreamSplitter()
        self.bytes = 0
        self.kinds = {}
        self.bcmp_types = {}
        self.csum_bad = 0
        self.nodes = {}        # src node id -> heartbeat count
        self.last = None

    def feed(self, chunk):
        self.bytes += len(chunk)
        for l2 in self.split.feed(chunk):
            d = s10_peer.parse(l2)
            k = d["kind"]
            self.kinds[k] = self.kinds.get(k, 0) + 1
            if "type" in d:
                t = d["type"]
                self.bcmp_types[t] = self.bcmp_types.get(t, 0) + 1
                if not d["csum_ok"]:
                    self.csum_bad += 1
            if k == "heartbeat":
                n = d["src_node"]
                self.nodes[n] = self.nodes.get(n, 0) + 1
            self.last = d

    def summary(self):
        return ("bytes=%d frames=%d crc_err=%d kinds=%s bcmp_types=%s "
                "csum_bad=%d hb_nodes=%s" % (
                    self.bytes, self.split.frames, self.split.errors,
                    self.kinds, self.bcmp_types, self.csum_bad,
                    ["%016x:%d" % (n, c) for n, c in self.nodes.items()]))

    def verdict(self):
        hb = self.nodes.get(MOTE_NODE_ID, 0)
        if self.bytes == 0:
            return "FAIL - no bytes on UART%d: check wiring (P5 <- mote TX), GND, mote power" % UART_ID
        if self.split.frames == 0:
            return "FAIL - %d bytes but no valid frame: baud/wiring/inverted lines?" % self.bytes
        if self.split.errors > MAX_START_ERRORS:
            return "FAIL - %d CRC/COBS errors (max %d): noise or baud" % (
                self.split.errors, MAX_START_ERRORS)
        if self.csum_bad:
            return "FAIL - %d BCMP checksum failures" % self.csum_bad
        if hb < 2:
            return "FAIL - only %d heartbeats from mote %016x" % (hb, MOTE_NODE_ID)
        return "PASS - %d frames, %d mote heartbeats, %d start errors" % (
            self.split.frames, hb, self.split.errors)


def main(run_s=RUN_S):
    import time
    from machine import UART
    assert uart_codec.self_test()
    u = UART(UART_ID, BAUD, timeout=0, rxbuf=4096)
    s = Sniffer()
    t0 = time.ticks_ms()
    t_print = t0
    print("n6_bm_sniff: UART%d %d 8N1, %d s, listen only" % (UART_ID, BAUD, run_s))
    while time.ticks_diff(time.ticks_ms(), t0) < run_s * 1000:
        n = u.any()
        if n:
            s.feed(u.read(n))
        else:
            time.sleep_ms(5)
        if time.ticks_diff(time.ticks_ms(), t_print) >= 5000:
            t_print = time.ticks_ms()
            print(s.summary())
    print(s.summary())
    print("VERDICT: " + s.verdict())


if __name__ == "__main__":
    main()
