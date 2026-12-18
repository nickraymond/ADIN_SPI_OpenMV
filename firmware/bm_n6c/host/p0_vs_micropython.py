#!/usr/bin/env python3
"""p0_vs_micropython.py -- Phase 0 gate, second half: the bm_coop C node
against the MicroPython node's own code (firmware/bm_n6/n6_bm_node.py, run
under CPython, the same code that works on the N6 today) over a pty.

Proves the C node says on the wire what the MicroPython node says:
  * the C node's heartbeat is BYTE-IDENTICAL to the MicroPython builder's
    frame for the same node id, boot time, lease and egress port
  * both sides list each other as neighbors
  * the C node's multicast ping is answered by the Python node
  * pubs cross both ways on bm_sbc/test (Python parser decodes C's pub;
    C's bm_core decodes the Python builder's pub)

  python3 host/p0_vs_micropython.py [run_s]
Prints PASS/FAIL per check and a VERDICT line; exit code 1 on any FAIL.
"""
import os, sys, time, select, struct, subprocess

here = os.path.dirname(os.path.abspath(__file__))
fw = os.path.join(here, "..", "..")
sys.path[:0] = [os.path.join(fw, "bm_n6"), os.path.join(fw, "bm_bridge"),
                os.path.join(fw, "bm_he")]
import uart_codec, s10_peer as bp, n6_bm_node as nn

RUN_S = float(sys.argv[1]) if len(sys.argv) > 1 else 15
C_ID = 0xBE9C00000000C001
W = "/tmp/bm_n6c_p0_mpy"
os.makedirs(W, exist_ok=True)
pty_link = W + "/n6c.pty"
binary = os.path.join(here, "..", "build", "host", "bm_n6c_host")

clog = open(W + "/n6c.log", "w")
p = subprocess.Popen([binary, "--node-id", "0x%016x" % C_ID, "--pty", pty_link,
                      "--run-s", str(RUN_S)], stdout=clog, stderr=subprocess.STDOUT)
for _ in range(50):
    if os.path.exists(pty_link):
        break
    time.sleep(0.05)
fd = os.open(pty_link, os.O_RDWR | os.O_NOCTTY)

pubs_rx = []
node = nn.Node(boot_ms=0, n_ports=1)
node.on_pub = lambda src, topic, ptype, ver, data, port: pubs_rx.append((src, topic, data))
split = uart_codec.StreamSplitter()


class U:
    def write(self, b):
        os.write(fd, b)


uarts = [U()]
c_heartbeats, c_echo_seen, frames = [], [], 0
t0 = time.monotonic()
py_pub_sent = False
while time.monotonic() - t0 < RUN_S - 1:
    t = int((time.monotonic() - t0) * 1000)
    nn.deliver(uarts, node.tick(t))
    if not py_pub_sent and t > 4000:
        py_pub_sent = True
        nn.deliver(uarts, [(nn.build_pub("bm_sbc/test", b"hello_from_mpy", 0), None)])
    r, _, _ = select.select([fd], [], [], 0.005)
    if not r:
        continue
    for l2 in split.feed(os.read(fd, 4096)):
        frames += 1
        d = bp.parse(l2)
        if d.get("kind") == "heartbeat" and d["src_node"] == C_ID:
            c_heartbeats.append((bytes(l2), d))
        nn.deliver(uarts, node.on_frame(l2, t, 1))
p.wait()
os.close(fd)
clog.close()
c_log = open(W + "/n6c.log").read()

fails = 0


def check(desc, ok, extra=""):
    global fails
    print(("PASS  " if ok else "FAIL  ") + desc + (("  " + extra) if extra else ""))
    fails += 0 if ok else 1


check("C node heartbeats received by MicroPython parser", len(c_heartbeats) >= 2,
      "%d heartbeats, %d frames" % (len(c_heartbeats), frames))
if c_heartbeats:
    raw, d = c_heartbeats[0]
    check("C heartbeat BCMP checksum valid (MicroPython rule)", d["csum_ok"])
    check("C heartbeat lease = %d s" % bp.HB_LEASE_S, d["lease_s"] == bp.HB_LEASE_S,
          "lease %d" % d["lease_s"])
    egress = raw[22 + 2] & 0x0F   # egress nibble in src addr byte 2
    ref = bp.build_frame(bp.T_HEARTBEAT, struct.pack("<QI", d["boot_us"], d["lease_s"]),
                         C_ID, egress_port=egress, hdr_seq=d["hdr_seq"])
    same = ref == raw
    diff = "" if same else "first diff at byte %d of %d" % (
        next(i for i in range(min(len(ref), len(raw))) if ref[i] != raw[i]) if
        any(a != b for a, b in zip(ref, raw)) else min(len(ref), len(raw)), len(raw))
    check("C heartbeat byte-identical to MicroPython builder", same, diff)
check("MicroPython node lists C node as neighbor", C_ID in node.neighbors)
check("C node lists MicroPython node as neighbor",
      "NEIGHBOR_UP node=%016x" % nn.NODE_ID in c_log)
check("C multicast ping answered by MicroPython node",
      "bytes from %016x bcmp_seq=" % nn.NODE_ID in c_log)
check("MicroPython parser decoded C pub",
      any(s == C_ID and t == "bm_sbc/test" and d == b"hello_from_n6c" for s, t, d in pubs_rx))
check("C bm_core decoded MicroPython pub",
      "PUBSUB_RX from=%016x topic=bm_sbc/test" % nn.NODE_ID in c_log and "hello_from_mpy" in c_log)
check("MicroPython node saw no BCMP checksum failures", node.n["csum_bad"] == 0,
      "csum_bad=%d" % node.n["csum_bad"])
check("C node exited cleanly", p.returncode == 0, "rc=%d" % p.returncode)
print("logs: " + W)
print("VERDICT " + ("PASS" if fails == 0 else "FAIL"))
sys.exit(1 if fails else 0)
