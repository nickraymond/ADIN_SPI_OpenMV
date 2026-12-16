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


# ---- Sofar's UDP-over-pub/sub tunnel (Spotter v2.16.11 `tftp` command).
# Topic "udp/<destination node id>", payload = an RFC 768 header (big-endian:
# source port, dest port, length incl. these 8 bytes, checksum) + the datagram.
# Decoded from Spotter SPOT-31593C 2026-12-16: it sends type 1, version 1,
# checksum 0, and takes replies on udp/<the node id its request came from>.
TUNNEL_TYPE = 1
TUNNEL_VERSION = 1
# The Spotter's client waits ~1 s for a block and allows 4 retries for the WHOLE
# transfer, not per block: the 5th lost packet ends it (18 MB clip died at 64 %;
# reproduced by dropping ACKs, 2026-12-16). So resend well before its 1 s timer.
# A block round trip is ~85 ms on one 115200 UART.
TUNNEL_TIMEOUT_MS = 400
TUNNEL_RETRIES = 15


def tunnel_topic(node_id):
    return "udp/%016x" % node_id


def build_tunnel(dst_node, sport, dport, payload):
    return build_pub(tunnel_topic(dst_node),
                     struct.pack(">HHHH", sport, dport, 8 + len(payload), 0) + payload,
                     ptype=TUNNEL_TYPE, version=TUNNEL_VERSION)


OUR_TUNNEL = tunnel_topic(NODE_ID).encode()


def parse_tunnel(data):
    """-> (sport, dport, payload), or None if the length field is wrong."""
    if len(data) < 8:
        return None
    sport, dport, ulen = struct.unpack(">HHH", bytes(data[:6]))
    if ulen < 8 or ulen > len(data):
        return None
    return sport, dport, bytes(data[8:ulen])


def build_neighbor_reply(dst_ip, neighbors, now_ms, n_ports=1):
    """neighbors: {node_id: (port, last_heard_ms)}. Layout = messages.h
    BcmpNeighborTableReply (<QBH) + BcmpPortInfo (state, type) per port +
    BcmpNeighborInfo (<QBB) per neighbor."""
    body = struct.pack("<QBH", NODE_ID, n_ports, len(neighbors))
    body += bytes([1, 0]) * n_ports            # every port up, type 0
    for nid, (port, last) in neighbors.items():
        online = 1 if now_ms - last < OFFLINE_AFTER_MS else 0
        body += struct.pack("<QBB", nid, port, online)
    return bp.build_frame(bp.T_NEIGHBOR_TABLE_REPLY, body, NODE_ID, dst_ip)


def build_heartbeat(boot_us, port):
    body = struct.pack("<QI", boot_us, bp.HB_LEASE_S)
    return bp.build_frame(bp.T_HEARTBEAT, body, NODE_ID, egress_port=port)


class Node:
    """Frames in -> (frame, exclude_port) out; exclude_port None = all ports.
    Host-testable (no machine import). Ports are numbered from 1."""

    def __init__(self, boot_ms=0, n_ports=1, files=None):
        self.boot_ms = boot_ms
        self.n_ports = n_ports
        self.next_hb_ms = boot_ms
        self.neighbors = {}      # node id -> (port, last heartbeat ms)
        self.n = {"hb_tx": 0, "hb_rx": 0, "nt_req": 0, "nt_reply": 0,
                  "echo": 0, "csum_bad": 0, "other": 0, "fwd": 0, "udp": 0,
                  "tun": 0, "tun_bad": 0}
        self.out = []
        self.peer_port = {}      # TFTP client node id -> port it was heard on
        self.on_pub = None       # callback(src_nid, topic_str, ptype, version, data, port)
        self.tftp = None
        if files is not None:
            import n6_tftp
            self.tftp = n6_tftp.Server(self._tftp_send, files)

    def _tftp_send(self, local_tid, peer, pkt):
        import n6_tftp
        sport = n6_tftp.TFTP_PORT if local_tid == 0 else local_tid
        # bm_core L2 drops unicast, so TFTP goes to ff03::1 (see bm_tftp/README),
        # but only out of the port the client was heard on: a 512 B block costs
        # ~50 ms per 115200 UART, so flooding every port would halve throughput
        port = self.peer_port.get(peer[0])
        if len(peer) > 2:              # (node, port, "tun"): came by the tunnel
            frame = build_tunnel(peer[0], sport, peer[1], pkt)
        else:
            frame = build_udp_frame(pkt, sport=sport, dport=peer[1])
        self.out.append((frame, -port if port else None))

    def tick(self, now_ms):
        out = []
        if now_ms - self.next_hb_ms >= 0:
            self.next_hb_ms = now_ms + bp.HB_LEASE_S * 1000
            for port in range(1, self.n_ports + 1):
                # a heartbeat is link-local: one per port, each its own egress
                out.append((build_heartbeat((now_ms - self.boot_ms) * 1000, port),
                            -port))
            self.n["hb_tx"] += 1
        if self.tftp:
            self.tftp.tick(now_ms)
            out += self.out
            self.out = []
        return out

    def on_frame(self, l2, now_ms, port=1):
        out = []
        if len(l2) >= 54 and l2[38] == 0xFF and l2[39] & 0x0F == 0x03:
            src_nid = struct.unpack(">Q", bytes(l2[30:38]))[0]
            if src_nid != NODE_ID and self.n_ports > 1:
                out.append((bytes(l2), port))     # flood ff03::/16 to other ports
                self.n["fwd"] += 1
        if len(l2) >= 62 and l2[20] == 17:
            return out + self._on_udp(l2, now_ms, port)
        d = bp.parse(l2)
        if "type" not in d:
            self.n["other"] += 1
            return out
        if not d["csum_ok"]:
            self.n["csum_bad"] += 1
            return out
        if d["src_node"] == NODE_ID:
            return out                             # our own frame echoed back
        k = d["kind"]
        if k == "heartbeat":
            self.n["hb_rx"] += 1
            if d["src_node"] not in self.neighbors:
                print("NEIGHBOR_UP %016x port %d" % (d["src_node"], port))
            self.neighbors[d["src_node"]] = (port, now_ms)
            return out
        body = l2[bp.BCMP_OFFSET + bp.BCMP_HDR_LEN:]
        if d["type"] == bp.T_NEIGHBOR_TABLE_REQUEST and len(body) >= 8:
            target = struct.unpack_from("<Q", body, 0)[0]
            self.n["nt_req"] += 1
            if target in (0, NODE_ID):
                self.n["nt_reply"] += 1
                print("NT_REQ from %016x -> reply" % d["src_node"])
                out.append((build_neighbor_reply(bytes(d["dst"]), self.neighbors,
                                                 now_ms, self.n_ports), None))
            return out
        if k == "echo_request" and d["node_id"] in (0, NODE_ID):
            self.n["echo"] += 1
            print("PING from %016x" % d["src_node"])
            # reply to the request's destination (ff03::1 from the Spotter);
            # s10_peer's builder defaults to ff02::1, which stops at the mote
            body = struct.pack("<QHHH", NODE_ID, d["id"], d["seq"],
                               len(d["payload"])) + d["payload"]
            out.append((bp.build_frame(bp.T_ECHO_REPLY, body, NODE_ID,
                                       bytes(d["dst"])), None))
        return out

    def _on_udp(self, l2, now_ms, port=1):
        src_nid = struct.unpack(">Q", bytes(l2[30:38]))[0]
        if src_nid == NODE_ID:
            return []
        sport, dport, ulen = struct.unpack(">HHH", bytes(l2[54:60]))
        if dport == PUBSUB_PORT:
            if ulen < 13 or not (self.on_pub or self.tftp):
                return []
            pl = bytes(l2[62:54 + ulen])       # BmPubSubData
            tl = pl[2]
            if 5 + tl > len(pl):
                return []
            topic, data = pl[5:5 + tl], pl[5 + tl:]
            if self.on_pub:
                self.on_pub(src_nid, topic.decode(), pl[3], pl[4], data, port)
            if self.tftp and topic == OUR_TUNNEL:
                return self._on_tunnel(src_nid, data, now_ms, port)
            return []
        if not self.tftp:
            return []
        import n6_tftp
        if dport not in (n6_tftp.TFTP_PORT, n6_tftp.TID_PORT):
            return []
        # no UDP checksum check: bm_sbc's Linux stack writes it byte-swapped
        self.n["udp"] += 1
        self.peer_port[src_nid] = port
        self.tftp.rx(dport, (src_nid, sport), bytes(l2[62:54 + ulen]), now_ms)
        out, self.out = self.out, []
        return out

    def _on_tunnel(self, src_nid, data, now_ms, port):
        import n6_tftp
        t = parse_tunnel(data)
        if t is None or t[1] not in (n6_tftp.TFTP_PORT, n6_tftp.TID_PORT):
            self.n["tun_bad"] += 1
            return []
        self.n["tun"] += 1
        self.peer_port[src_nid] = port
        self.tftp.timeout_ms = TUNNEL_TIMEOUT_MS
        self.tftp.max_retries = TUNNEL_RETRIES
        self.tftp.rx(t[1], (src_nid, t[0], "tun"), t[2], now_ms)
        out, self.out = self.out, []
        return out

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


def deliver(uarts, items):
    """items from Node: (frame, x). x None = every port; x > 0 = every port
    except port x (forwarding); x < 0 = only port -x (link-local)."""
    for frame, x in items:
        wire = uart_codec.frame_encode(frame)
        for i, u in enumerate(uarts):
            port = i + 1
            if x is None or (x > 0 and port != x) or (x is not None and x < 0 and port == -x):
                u.write(wire)


def main(run_s=RUN_S, log_every_s=0, log_file="n6_test.log", uart_ids=(UART_ID,),
         files=None, on_log=None):
    """run_s = 0 runs forever (standalone main.py). log_every_s > 0 sends a
    spotter_log line to the Spotter's SD (/bm/<our id>/NNNN_<log_file>)
    every log_every_s seconds once the mote is a neighbor. uart_ids: port 1
    is the first (the mote). files: TFTP file table (n6_tftp.MemFiles)."""
    import time
    from machine import UART
    assert uart_codec.self_test()
    uarts = [UART(i, BAUD, timeout=0, rxbuf=4096) for i in uart_ids]
    splits = [uart_codec.StreamSplitter() for _ in uarts]
    t0 = time.ticks_ms()
    node = Node(boot_ms=0, n_ports=len(uarts), files=files)
    last_print = 0
    next_log = 0
    n_log = 0
    print("n6_bm_node %016x on UART%s %d, %s%s" % (
        NODE_ID, list(uart_ids), BAUD, ("%d s" % run_s) if run_s else "forever",
        ", TFTP on BM UDP 69" if files is not None else ""))

    def now():
        return time.ticks_diff(time.ticks_ms(), t0)

    while not run_s or now() < run_s * 1000:
        t = now()
        deliver(uarts, node.tick(t))
        idle = True
        for i, u in enumerate(uarts):
            k = u.any()
            if k:
                idle = False
                for l2 in splits[i].feed(u.read(k)):
                    deliver(uarts, node.on_frame(l2, t, i + 1))
        if idle:
            time.sleep_ms(2)
        if log_every_s and MOTE_NODE_ID in node.neighbors and t >= next_log:
            next_log = t + log_every_s * 1000
            n_log += 1
            line = "n6 #%d uptime=%ds hb_tx=%d hb_rx=%d nt_reply=%d crc_err=%d" % (
                n_log, t // 1000, node.n["hb_tx"], node.n["hb_rx"],
                node.n["nt_reply"], sum(sp.errors for sp in splits))
            if node.tftp:
                line += " tftp=%s" % node.tftp.n
            deliver(uarts, [(build_spotter_log(line + "\n", log_file), None)])
            print("SPOTTER_LOG " + line)
        if on_log:
            extra = on_log(node, t)
            if extra:
                deliver(uarts, [(build_spotter_log(extra + "\n", log_file), None)])
                print("SPOTTER_LOG " + extra)
        if t - last_print >= 10000:
            last_print = t
            print("t=%ds %s crc_err=%s logs=%d neighbors=%s tftp=%s" % (
                t // 1000, node.n, [sp.errors for sp in splits], n_log,
                ["%016x@%d" % (x, v[0]) for x, v in node.neighbors.items()],
                node.tftp.n if node.tftp else None))
    print("final %s crc_err=%s logs=%d" % (node.n, [sp.errors for sp in splits], n_log))
    print("VERDICT: " + node.verdict())


if __name__ == "__main__":
    main()
