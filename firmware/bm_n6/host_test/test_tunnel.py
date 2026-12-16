# Sofar udp/<node_id> tunnel: the node must answer the exact bytes Spotter
# SPOT-31593C (v2.16.11) sent on 2026-12-16 for `tftp be9c000000000016 snap.jpg snap.jpg`.
import os, sys, struct
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import n6_bm_node as nn, n6_tftp
BRIDGE = 0x0E582DD12C1E1480
RRQ = bytes.fromhex("c0000045001900000001736e61702e6a7067006f6374657400")  # captured
ok = 0
def check(n, c):
    global ok; print(("PASS " if c else "FAIL ") + n); assert c, n; ok += 1
def from_bridge(data, topic="udp/be9c000000000016"):
    f = nn.build_pub(topic, data, ptype=1, version=1)
    return f[:30] + struct.pack(">Q", BRIDGE) + f[38:]          # as if the bridge sent it
def unpub(f):
    pl = f[62:]; tl = pl[2]
    return pl[3], pl[4], pl[5:5 + tl].decode(), pl[5 + tl:]
img = bytes(range(256)) * 5                                     # 1280 B = 2.5 blocks
node = nn.Node(files=n6_tftp.MemFiles({"snap.jpg": img}))
check("parse captured RRQ", nn.parse_tunnel(RRQ) == (49152, 69, b"\0\x01snap.jpg\0octet\0"))
got = b""; out = node.on_frame(from_bridge(RRQ), 100)
for blk in (1, 2, 3):
    check("block %d: one frame, only out of the port it came in on" % blk, len(out) == 1 and out[0][1] == -1)
    ty, ver, topic, d = unpub(out[0][0])
    sp, dp, ln, cs = struct.unpack(">HHHH", d[:8])
    check("block %d: topic, type, version, header" % blk,
          (ty, ver, topic, sp, dp, ln, cs) == (1, 1, "udp/0e582dd12c1e1480", n6_tftp.TID_PORT, 49152, len(d), 0))
    check("block %d: DATA" % blk, d[8:12] == struct.pack(">HH", 3, blk)); got += d[12:]
    ack = struct.pack(">HHHH", 49152, sp, 12, 0) + struct.pack(">HH", 4, blk)
    out = node.on_frame(from_bridge(ack), 100 + blk * 50)
check("file intact, transfer done", got == img and node.tftp.n["done"] == 1 and out == [])
check("timing recorded", node.tftp.last == ("snap.jpg", 1280, 150, 0, True))
out = node.on_frame(from_bridge(RRQ), 400)                      # its ACK gets lost
node.tftp.tick(700); early = list(node.out); node.tftp.tick(850)
check("lost ACK: block resent inside the Spotter's 1 s timer", early == [] and node.out == out and node.tftp.n["retx"] == 1)
node.out = []; node.tftp.busy = False
check("other node's tunnel ignored", node.on_frame(from_bridge(RRQ, "udp/be9c000000000011"), 900) == [] and not node.tftp.busy)
check("bad length dropped", node.on_frame(from_bridge(RRQ[:4] + b"\0\xff" + RRQ[6:]), 900) == [] and node.n["tun_bad"] == 1)
raw = nn.build_udp_frame(RRQ[8:], sport=50000, dport=69)
out = node.on_frame(raw[:30] + struct.pack(">Q", 0x12) + raw[38:], 1000)
check("raw UDP path still answers raw", len(out) == 1 and struct.unpack(">HH", out[0][0][54:58]) == (n6_tftp.TID_PORT, 50000))
print("RESULT: %d passed" % ok)
