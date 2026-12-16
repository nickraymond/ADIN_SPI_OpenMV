# CPython host test for n6_bm_node.Node against the real BCMP builders/parser.
import os, sys, struct
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import uart_codec, s10_peer as bp, n6_bm_node as nn

ok = 0
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name); assert cond, name; ok += 1

SPOTTER = 0x0E582DD12C1E1480
GLOBAL = b"\xff\x03" + b"\x00" * 13 + b"\x01"
n = nn.Node()

out = [f for f, _ in n.tick(0)]
d = bp.parse(out[0])
check("first tick sends a heartbeat", d["kind"] == "heartbeat" and d["src_node"] == nn.NODE_ID and d["csum_ok"])
check("no second heartbeat before lease", n.tick(5000) == [])
check("heartbeat again after lease", len(n.tick(10000)) == 1)
check("heartbeat survives uart_l2 round trip",
      uart_codec.frame_decode(uart_codec.frame_encode(out[0])[:-1]) == out[0])

n.on_frame(bp.build_heartbeat(5_000_000, src_node=nn.MOTE_NODE_ID), 11000)
check("mote heartbeat -> neighbor", nn.MOTE_NODE_ID in n.neighbors)

# Spotter's topology request goes to ff03::1 (topology.c:228)
req = bp.build_frame(bp.T_NEIGHBOR_TABLE_REQUEST, struct.pack("<Q", nn.NODE_ID), SPOTTER, GLOBAL)
rep = [f for f, _ in n.on_frame(req, 12000)]
r = bp.parse(rep[0])
check("targeted request -> one reply", len(rep) == 1 and r["kind"] == "neighbor_reply")
check("reply csum ok and to ff03::1", r["csum_ok"] and bytes(r["dst"]) == GLOBAL)
check("reply lists our id, 1 port up", r["node_id"] == nn.NODE_ID and r["ports"] == [{"state": 1, "type": 0}])
check("reply lists mote online on port 1", r["neighbors"] == [{"node_id": nn.MOTE_NODE_ID, "port": 1, "online": 1}])

req0 = bp.build_frame(bp.T_NEIGHBOR_TABLE_REQUEST, struct.pack("<Q", 0), SPOTTER, GLOBAL)
check("wildcard request answered", len(n.on_frame(req0, 12000)) == 1)
reqx = bp.build_frame(bp.T_NEIGHBOR_TABLE_REQUEST, struct.pack("<Q", 0x1234), SPOTTER, GLOBAL)
check("request for another node ignored", n.on_frame(reqx, 12000) == [])

echo = bp.build_frame(bp.T_ECHO_REQUEST, struct.pack("<QHHH", nn.NODE_ID, 7, 3, 2) + b"hi", SPOTTER, GLOBAL)
e = bp.parse(n.on_frame(echo, 12000)[0][0])
check("ping answered", e["kind"] == "echo_reply" and e["node_id"] == nn.NODE_ID and e["seq"] == 3 and e["payload"] == b"hi" and e["csum_ok"] and bytes(e["dst"]) == GLOBAL)

r = bp.parse(nn.build_neighbor_reply(GLOBAL, n.neighbors, 12000 + 31000))
check("mote marked offline after 3 missed leases", r["neighbors"][0]["online"] == 0)
check("verdict PASS", n.verdict().startswith("PASS"))
print("RESULT: %d passed" % ok)
# pub/sub rx hook (used by n6_udp_probe.py for Sofar's udp/<node_id> tunnel)
got = []
n.on_pub = lambda *a: got.append(a)
f = nn.build_udp_frame(bytes([0, 0, 20, 1, 2]) + b"udp/be9c000000000016" + b"XYZ",
                       src_node=SPOTTER)
n.on_frame(f, 13000)
check("pub/sub rx hook sees udp/ topic", got and got[0][0] == SPOTTER and got[0][1] == "udp/be9c000000000016" and got[0][4] == b"XYZ")
print("RESULT: %d passed" % ok)
