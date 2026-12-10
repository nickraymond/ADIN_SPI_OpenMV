# CPython host test for n6_bm_sniff.Sniffer: real codec + real BCMP builders.
import os, sys, random
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import uart_codec, s10_peer, n6_bm_sniff as ns

MOTE = ns.MOTE_NODE_ID
ok = 0

def wire_hb(i, node=MOTE):
    return uart_codec.frame_encode(s10_peer.build_heartbeat(1000000 * i, src_node=node))

def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name
    ok += 1

# 1. clean stream, joined mid-frame, fed in random chunk sizes
stream = wire_hb(0)[7:] + b"".join(wire_hb(i) for i in range(1, 6))
s = ns.Sniffer(); r = random.Random(1); i = 0
while i < len(stream):
    n = r.randint(1, 40); s.feed(stream[i:i + n]); i += n
check("clean stream passes", s.verdict().startswith("PASS"))
check("5 mote heartbeats counted", s.nodes.get(MOTE) == 5)
check("one start error tolerated", s.split.errors == 1)

# 2. corrupted bytes -> CRC errors -> FAIL
bad = bytearray(b"".join(wire_hb(i) for i in range(6)))
for k in (30, 120, 200): bad[k] ^= 0x55
s = ns.Sniffer(); s.feed(bytes(bad))
check("corruption fails", s.verdict().startswith("FAIL") and s.split.errors >= 2)

# 3. silence and garbage
s = ns.Sniffer(); check("no bytes fails", "no bytes" in s.verdict())
s = ns.Sniffer(); s.feed(b"\x01\x02\x03" * 50)
check("garbage without delimiter fails", "no valid frame" in s.verdict())

# 4. heartbeats only from another node
s = ns.Sniffer(); s.feed(b"".join(wire_hb(i, node=0x1234) for i in range(4)))
check("wrong node fails", "heartbeats from mote" in s.verdict())
print("RESULT: %d passed" % ok)
