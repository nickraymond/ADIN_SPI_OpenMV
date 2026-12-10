# n6_bm_node.py -- Phase 3 MVP step 2: the N6 joins the bus as a BM node.
#
# Pure MicroPython, no bm_core (Nick 2026-12-10: Python MVP first). Speaks
# just enough BCMP over the mote's UART (uart_l2 framing) to show up in the
# Spotter's `bm topo`:
#   - heartbeat to ff02::1 every HB_LEASE_S (the mote adds us as neighbor)
#   - NeighborTableRequest (0x08) for us or for all -> NeighborTableReply
#     (0x09) sent to the request's own destination (ff03::1 from the
#     Spotter), like bm_core neighbors.c:86-95
#   - EchoRequest (0x02) for us -> EchoReply (0x03), so `bm ping` works
# Not answered yet: DeviceInfoRequest (0x04) - `bm topo` may show us without
# a version string; that is the next thing to add if it matters.
#
# Wiring/UART as n6_bm_sniff.py (UART3, P4 TX -> mote RX, P5 RX <- mote TX).
# Needs uart_codec.py + s10_peer.py on /flash. Ends with a VERDICT line.

import struct
import uart_codec
import s10_peer as bp

NODE_ID = 0xBE9C000000000016   # sandbox id, Nick's be9c... bench range
MOTE_NODE_ID = 0x29EE0F24D2EBF5CA
RUN_S = 120
UART_ID = 3
BAUD = 115200
PORT = 1                       # our only BM port: the UART to the mote
OFFLINE_AFTER_MS = 3 * bp.HB_LEASE_S * 1000


# ---- BM pub/sub over UDP (bm_core middleware/pubsub.c + integrations/spotter.c)
PUBSUB_PORT = 4321                     # pubsub.c resource_port, src and dst
GLOBAL_MCAST = b"\xff\x03" + b"\x00" * 13 + b"\x01"   # ff03::1
PUBSUB_VERSION = 2                     # BM_COMMON_PUB_SUB_VERSION
PRINT_TYPE = 1                         # spotter.c FPRINTF_TYPE / PRINTF_TYPE


def build_udp_frame(payload, sport=PUBSUB_PORT, dport=PUBSUB_PORT,
                    dst_ip=GLOBAL_MCAST, src_node=None):
    """Ethernet + IPv6 + UDP to a multicast group, laid out like bm_core's
    bm_udp_tx_perform (hop limit 64, checksum mandatory for IPv6)."""
    src_node = NODE_ID if src_node is None else src_node
    src_ip = bp.node_ll_ip(src_node, 0)   # global multicast: no egress nibble
    ulen = 8 + len(payload)
    udp = struct.pack(">HHHH", sport, dport, ulen, 0) + payload
    csum = bp.pseudo_csum(src_ip, dst_ip, udp, next_header=17) or 0xFFFF
    udp = udp[:6] + struct.pack(">H", csum) + udp[8:]
    eth = (b"\x33\x33" + dst_ip[12:16] + bp.node_mac(src_node) +
           struct.pack(">H", bp.ETH_IPV6))
    ipv6 = (b"\x60\x00\x00\x00" + struct.pack(">H", ulen) + bytes([17, 64]) +
            src_ip + dst_ip)
    return eth + ipv6 + udp


def build_pub(topic, data, ptype=PRINT_TYPE, version=PUBSUB_VERSION):
    """BmPubSubData: type, flags, topic_len, ext{type, version}, topic, data."""
    t = topic.encode() if isinstance(topic, str) else topic
    return build_udp_frame(bytes([0, 0, len(t), ptype, version]) + t + data)


def build_spotter_log(text, file_name=None, print_time=1, target=0):
    """spotter_log() / spotter_log_console() payload (bm_print_publication_t):
    <QHHB target, fname_len, data_len (no NUL), print_time; fname; text; NUL.
    With a file name it goes to spotter/fprintf (SD file + console),
    without one to spotter/printf (console only)."""
    d = text.encode()
    f = file_name.encode() if file_name else b""
    body = struct.pack("<QHHB", target, len(f), len(d), print_time) + f + d + b"\x00"
    return build_pub("spotter/fprintf" if file_name else "spotter/printf", body)


def build_neighbor_reply(dst_ip, neighbors, now_ms):
    """neighbors: {node_id: last_heard_ms}. Layout = messages.h
    BcmpNeighborTableReply (<QBH) + 1 BcmpPortInfo (state, type) +
    BcmpNeighborInfo (<QBB) per neighbor."""
    body = struct.pack("<QBH", NODE_ID, 1, len(neighbors))
    body += bytes([1, 0])                      # port 1 up, type 0
    for nid, last in neighbors.items():
        online = 1 if now_ms - last < OFFLINE_AFTER_MS else 0
        body += struct.pack("<QBB", nid, PORT, online)
    return bp.build_frame(bp.T_NEIGHBOR_TABLE_REPLY, body, NODE_ID, dst_ip)


class Node:
    """Frames in -> frames out. Host-testable (no machine import)."""

    def __init__(self, boot_ms=0):
        self.boot_ms = boot_ms
        self.next_hb_ms = boot_ms
        self.neighbors = {}      # node id -> last heartbeat ms
        self.n = {"hb_tx": 0, "hb_rx": 0, "nt_req": 0, "nt_reply": 0,
                  "echo": 0, "csum_bad": 0, "other": 0}

    def tick(self, now_ms):
        out = []
        if now_ms - self.next_hb_ms >= 0:
            self.next_hb_ms = now_ms + bp.HB_LEASE_S * 1000
            out.append(bp.build_heartbeat((now_ms - self.boot_ms) * 1000,
                                          src_node=NODE_ID))
            self.n["hb_tx"] += 1
        return out

    def on_frame(self, l2, now_ms):
        d = bp.parse(l2)
        if "type" not in d:
            self.n["other"] += 1
            return []
        if not d["csum_ok"]:
            self.n["csum_bad"] += 1
            return []
        if d["src_node"] == NODE_ID:
            return []                          # our own frame echoed back
        k = d["kind"]
        if k == "heartbeat":
            self.n["hb_rx"] += 1
            if d["src_node"] not in self.neighbors:
                print("NEIGHBOR_UP %016x" % d["src_node"])
            self.neighbors[d["src_node"]] = now_ms
            return []
        body = l2[bp.BCMP_OFFSET + bp.BCMP_HDR_LEN:]
        if d["type"] == bp.T_NEIGHBOR_TABLE_REQUEST and len(body) >= 8:
            target = struct.unpack_from("<Q", body, 0)[0]
            self.n["nt_req"] += 1
            if target in (0, NODE_ID):
                self.n["nt_reply"] += 1
                print("NT_REQ from %016x -> reply" % d["src_node"])
                return [build_neighbor_reply(bytes(d["dst"]), self.neighbors,
                                             now_ms)]
            return []
        if k == "echo_request" and d["node_id"] in (0, NODE_ID):
            self.n["echo"] += 1
            print("PING from %016x" % d["src_node"])
            # reply to the request's destination (ff03::1 from the Spotter);
            # s10_peer's builder defaults to ff02::1, which stops at the mote
            body = struct.pack("<QHHH", NODE_ID, d["id"], d["seq"],
                               len(d["payload"])) + d["payload"]
            return [bp.build_frame(bp.T_ECHO_REPLY, body, NODE_ID,
                                   bytes(d["dst"]))]
        return []

    def verdict(self):
        if self.n["hb_tx"] < 2:
            return "FAIL - sent %d heartbeats" % self.n["hb_tx"]
        if MOTE_NODE_ID not in self.neighbors:
            return "FAIL - never heard the mote's heartbeat"
        if self.n["csum_bad"]:
            return "FAIL - %d BCMP checksum failures" % self.n["csum_bad"]
        tail = ("answered %d neighbor-table requests" % self.n["nt_reply"]
                if self.n["nt_reply"] else
                "NO neighbor-table request seen: run `bm topo` on the Spotter while this runs")
        return "PASS - %d heartbeats out, mote is a neighbor, %s" % (
            self.n["hb_tx"], tail)


def main(run_s=RUN_S, log_every_s=0, log_file="n6_test.log"):
    """run_s = 0 runs forever (standalone main.py). log_every_s > 0 sends a
    spotter_log line to the Spotter's SD (/bm/<our id>/NNNN_<log_file>)
    every log_every_s seconds once the mote is a neighbor."""
    import time
    from machine import UART
    assert uart_codec.self_test()
    u = UART(UART_ID, BAUD, timeout=0, rxbuf=4096)
    split = uart_codec.StreamSplitter()
    t0 = time.ticks_ms()
    node = Node(boot_ms=0)
    last_print = 0
    next_log = 0
    n_log = 0
    print("n6_bm_node %016x on UART%d %d, %s" % (
        NODE_ID, UART_ID, BAUD, ("%d s" % run_s) if run_s else "forever"))

    def now():
        return time.ticks_diff(time.ticks_ms(), t0)

    def send(frames):
        for f in frames:
            u.write(uart_codec.frame_encode(f))

    while not run_s or now() < run_s * 1000:
        t = now()
        send(node.tick(t))
        k = u.any()
        if k:
            for l2 in split.feed(u.read(k)):
                send(node.on_frame(l2, t))
        else:
            time.sleep_ms(5)
        if log_every_s and MOTE_NODE_ID in node.neighbors and t >= next_log:
            next_log = t + log_every_s * 1000
            n_log += 1
            line = "n6 #%d uptime=%ds hb_tx=%d hb_rx=%d nt_reply=%d crc_err=%d\n" % (
                n_log, t // 1000, node.n["hb_tx"], node.n["hb_rx"],
                node.n["nt_reply"], split.errors)
            send([build_spotter_log(line, log_file)])
            print("SPOTTER_LOG " + line.strip())
        if t - last_print >= 10000:
            last_print = t
            print("t=%ds %s crc_err=%d logs=%d neighbors=%s" % (
                t // 1000, node.n, split.errors, n_log,
                ["%016x" % x for x in node.neighbors]))
    print("final %s crc_err=%d logs=%d" % (node.n, split.errors, n_log))
    print("VERDICT: " + node.verdict())


if __name__ == "__main__":
    main()
