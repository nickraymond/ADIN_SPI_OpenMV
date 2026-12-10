# Byte-compare n6_bm_node's spotter_log frames with frames bm_core itself sent
# (bm_sbc app calling spotter_log/spotter_log_console as node be9c..16,
# captured with --pcap 2026-12-10). Source MAC is excluded: bm_sbc's Linux
# stack derives 02:00:.. while the embedded stack (s10_peer) uses 00:00:..;
# receivers do not use it. UDP checksum is also excluded and checked on its
# own: bm_sbc's Linux stack writes it BYTE-SWAPPED (its frame sums to 0x8e71,
# not 0xffff), while ours is RFC 768/2460-correct. The Spotter accepted
# bm_sbc's swapped value in Phase 1, so it does not seem to verify UDP
# checksums; the correct one is safe either way.
import os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import n6_bm_node as nn
REF_FPRINTF = bytes.fromhex("33330000000102000000001686dd60000000003d1140fe80000000000000be9c000000000016ff03000000000000000000000000000110e110e1003d8afc00000f010273706f747465722f667072696e746600000000000000000b000800016e365f746573742e6c6f6768656c6c6f20370a00")
REF_PRINTF = bytes.fromhex("33330000000102000000001686dd6000000000381140fe80000000000000be9c000000000016ff03000000000000000000000000000110e110e10038f92e00000e010273706f747465722f7072696e7466000000000000000000000f000168656c6c6f20636f6e736f6c65203700")
def s16(b):
    b = b + b"\0" * (len(b) % 2)
    return sum((b[i] << 8) | b[i + 1] for i in range(0, len(b), 2))
def rfc_ok(f):
    ip = f[14:]; udp = ip[40:]
    t = s16(ip[8:24]) + s16(ip[24:40]) + len(udp) + 17 + s16(udp)
    while t >> 16: t = (t & 0xffff) + (t >> 16)
    return t == 0xffff
def same(a, b):  # skip src MAC (6:12) and UDP checksum (14+40+6 .. +8)
    c = 14 + 40 + 6
    return a[:6] == b[:6] and a[12:c] == b[12:c] and a[c + 2:] == b[c + 2:] and rfc_ok(a)
ok = 0
for name, mine, ref in (("fprintf", nn.build_spotter_log("hello 7\n", "n6_test.log"), REF_FPRINTF),
                        ("printf", nn.build_spotter_log("hello console 7"), REF_PRINTF)):
    good = same(mine, ref)
    print(("PASS " if good else "FAIL ") + name + " matches bm_core (all bytes except src MAC + UDP csum)")
    if not good:
        print(" mine", mine.hex()); print(" ref ", ref.hex())
    ok += good
print("RESULT: %d/2 passed" % ok); assert ok == 2
