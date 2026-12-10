# Smoke-run n6_bm_node.main() under CPython with fake `machine` and
# MicroPython `time` functions: a simulated mote sends heartbeats and one
# neighbor-table request; check the loop answers and emits spotter_log lines.
import os, sys, types, time as _t, struct
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import uart_codec, s10_peer as bp

clock = [0]
_t.ticks_ms = lambda: clock[0]
_t.ticks_diff = lambda a, b: a - b
def _sleep_ms(ms): clock[0] += ms
_t.sleep_ms = _sleep_ms

import n6_bm_node as nn
GLOBAL = b"\xff\x03" + b"\x00" * 13 + b"\x01"
SPOTTER = 0x0E582DD12C1E1480

class FakeUART:
    def __init__(self, *a, **k):
        self.inbox = b""; self.out = b""; self.sent_req = False; self.next_hb = 0
    def any(self):
        if clock[0] >= self.next_hb:
            self.next_hb = clock[0] + 10000
            self.inbox += uart_codec.frame_encode(bp.build_heartbeat(clock[0] * 1000, src_node=nn.MOTE_NODE_ID))
        if clock[0] > 15000 and not self.sent_req:
            self.sent_req = True
            self.inbox += uart_codec.frame_encode(bp.build_frame(
                bp.T_NEIGHBOR_TABLE_REQUEST, struct.pack("<Q", nn.NODE_ID), SPOTTER, GLOBAL))
        return len(self.inbox)
    def read(self, n):
        d, self.inbox = self.inbox[:n], self.inbox[n:]; return d
    def write(self, b):
        self.out += b; clock[0] += 1

m = types.ModuleType("machine"); m.UART = FakeUART; sys.modules["machine"] = m
fake = {}
orig = FakeUART.__init__
def keep(self, *a, **k): orig(self, *a, **k); fake["u"] = self
FakeUART.__init__ = keep

nn.main(run_s=45, log_every_s=10)
sp = uart_codec.StreamSplitter(); frames = sp.feed(fake["u"].out)
kinds = [bp.parse(f).get("kind") for f in frames]
pubs = [f for f in frames if f[20] == 17]
print("tx frames:", len(frames), "heartbeats:", kinds.count("heartbeat"),
      "nt replies:", kinds.count("neighbor_reply"), "spotter_log pubs:", len(pubs))
assert sp.errors == 0 and kinds.count("heartbeat") >= 4
assert kinds.count("neighbor_reply") == 1 and len(pubs) >= 4
assert b"spotter/fprintf" in pubs[0] and b"n6_test.log" in pubs[0]
print("RESULT: main loop smoke PASS")
