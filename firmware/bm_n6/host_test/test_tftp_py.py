# Unit checks for n6_tftp.Server (the MicroPython port of bm_tftp/tftp.c).
import os, sys, struct
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(here, ".."))
import n6_tftp as t
sent = []
srv = t.Server(lambda tid, peer, pkt: sent.append((tid, peer, bytes(pkt))),
               t.MemFiles({"a.bin": bytes(range(256)) * 4}))   # 1024 B = 2 full blocks + empty
P = (0x12, 50069); ok = 0
def check(n, c):
    global ok; print(("PASS " if c else "FAIL ") + n); assert c, n; ok += 1
rrq = lambda name: struct.pack(">H", t.RRQ) + name + b"\0octet\0"
srv.rx(69, P, rrq(b"nope.jpg"), 0)
check("missing file -> ERROR 1 from port 69", sent[-1][0] == 0 and sent[-1][2][:4] == b"\0\x05\0\x01")
srv.rx(69, P, rrq(b"a.bin"), 0)
check("RRQ -> DATA 1 from TID", sent[-1][0] == t.TID_PORT and sent[-1][2][:4] == b"\0\x03\0\x01" and len(sent[-1][2]) == 516)
srv.tick(3500)
check("timeout -> retransmit DATA 1", sent[-1][2][:4] == b"\0\x03\0\x01" and srv.n["retx"] == 1)
srv.rx(t.TID_PORT, (0x99, 1), struct.pack(">HH", t.ACK, 1), 3600)
check("wrong peer -> ERROR 5", sent[-1][2][:4] == b"\0\x05\0\x05")
srv.rx(t.TID_PORT, P, struct.pack(">HH", t.ACK, 1), 3600); n = len(sent)
srv.rx(t.TID_PORT, P, struct.pack(">HH", t.ACK, 1), 3601)
check("duplicate ACK ignored", len(sent) == n)
srv.rx(t.TID_PORT, P, struct.pack(">HH", t.ACK, 2), 3700)
check("1024 B ends with empty DATA 3", sent[-1][2] == b"\0\x03\0\x03")
srv.rx(t.TID_PORT, P, struct.pack(">HH", t.ACK, 3), 3800)
check("done counted", srv.n["done"] == 1 and not srv.busy)
srv.rx(69, P, struct.pack(">H", t.WRQ) + b"x\0octet\0", 4000)
check("WRQ -> ERROR 2", sent[-1][2][:4] == b"\0\x05\0\x02")
srv.rx(69, P, rrq(b"../etc"), 4000)
check("path traversal -> ERROR 2", sent[-1][2][:4] == b"\0\x05\0\x02")
print("RESULT: %d passed" % ok)
