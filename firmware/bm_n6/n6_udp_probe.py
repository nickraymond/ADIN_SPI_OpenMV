# n6_udp_probe.py -- learn Sofar's "udp/<node_id>" pub/sub tunnel (v2.16.11).
#
# Victor (Sofar, 2026-12-15): the Spotter's TFTP client reaches a node's
# TFTP server through the pub/sub topic "udp/<node_id>"; the firmware has
# the format string "udp/%016llx" and logs "UDP packet not for our port,
# expected_dest: %hu, received_dest: %hu". The payload layout is not
# documented, so this probe runs the normal BM node (heartbeats, topology)
# and hex-dumps EVERY pub/sub message whose topic starts with "udp/".
# Run it, then on the Spotter console: tftp be9c000000000016 snap.jpg snap.jpg
# The dumps show the header (ports, lengths) in front of the TFTP RRQ.
#
#   mpremote connect $N6 run n6_udp_probe.py     (helpers on /flash as before)

import binascii
import n6_bm_node as nn

RUN_S = 180
seen = []


def on_pub(src, topic, ptype, version, data, port):
    if not topic.startswith("udp/"):
        return
    seen.append(topic)
    print("UDP_PUB from=%016x port=%d topic=%s type=%d ver=%d len=%d" % (
        src, port, topic, ptype, version, len(data)))
    for i in range(0, len(data), 32):
        print("  %04x %s" % (i, binascii.hexlify(data[i:i + 32]).decode()))
    rrq = data.find(b"octet\x00")
    if rrq > 0:
        print("  (contains 'octet' at %d: TFTP RRQ is probably at the first 00 01 before it)" % rrq)


_orig = nn.Node.__init__


def _init(self, *a, **k):
    _orig(self, *a, **k)
    self.on_pub = on_pub


nn.Node.__init__ = _init
nn.main(run_s=RUN_S)
print("udp/ messages seen: %d %s" % (len(seen), sorted(set(seen))))
