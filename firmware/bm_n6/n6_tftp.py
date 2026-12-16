# n6_tftp.py -- RFC 1350 read-only TFTP server, MicroPython port of
# ../bm_tftp/tftp.c (same rules, same counters). Transport-agnostic: the
# node feeds it datagrams and sends what it returns.
#
# send(local_tid, peer, pkt): local_tid 0 = from port 69, else from TID_PORT.
# files: object with open(name) -> (size, read(off, n) -> bytes) or raise
#        OSError(TFTP error code).

import struct

TFTP_PORT = 69
TID_PORT = 49169          # same transfer port as the bm_sbc tftp_node server
BLOCK = 512
MAX_FILE = 65535 * BLOCK - 1
RRQ, WRQ, DATA, ACK, ERROR = 1, 2, 3, 4, 5
E_UNDEF, E_NOTFOUND, E_ACCESS, E_FULL, E_ILLEGAL, E_TID = 0, 1, 2, 3, 4, 5


def error_pkt(code, msg):
    return struct.pack(">HH", ERROR, code) + msg.encode()[:63] + b"\x00"


class Server:
    def __init__(self, send, files, timeout_ms=3000, max_retries=5):
        self.send = send
        self.files = files
        self.timeout_ms = timeout_ms   # 3 s: Phase 2 saw 1 s retx behind a 115200 UART
        self.max_retries = max_retries
        self.busy = False
        self.peer = None               # (node_id, port)
        self.size = 0
        self.read = None
        self.block = 0
        self.pkt = b""
        self.sent_at = 0
        self.retries = 0
        self.name = ""
        self.n = {"done": 0, "aborted": 0, "retx": 0, "bad": 0}
        self.now = 0
        self.t_start = 0
        self.retx0 = 0
        self.last = None               # (name, size, ms, retransmits, ok)

    def _finish(self, ok):
        ms = self.now - self.t_start
        self.last = (self.name, self.size, ms, self.n["retx"] - self.retx0, ok)
        print("TFTP_%s %s size=%d ms=%d B/s=%d retx=%d block=%d" % (
            "DONE" if ok else "ABORT", self.name, self.size, ms,
            self.size * 1000 // max(1, ms), self.last[3], self.block))
        self.busy = False
        self.read = None
        self.n["done" if ok else "aborted"] += 1

    def _send_block(self, now):
        off = (self.block - 1) * BLOCK
        n = max(0, min(BLOCK, self.size - off))
        data = self.read(off, n) if n else b""
        if len(data) != n:
            return False
        self.pkt = struct.pack(">HH", DATA, self.block) + data
        self.sent_at = now
        self.send(TID_PORT, self.peer, self.pkt)
        return True

    def _rrq(self, peer, pkt, now):
        parts = bytes(pkt[2:]).split(b"\x00")
        if len(parts) < 3 or not parts[0] or len(parts[0]) >= 128:
            self.n["bad"] += 1
            self.send(0, peer, error_pkt(E_ILLEGAL, "bad RRQ"))
            return
        name, mode = parts[0].decode(), parts[1].decode().lower()
        if self.busy:
            if peer == self.peer and self.block == 1:
                self.n["retx"] += 1        # client resent RRQ: resend DATA 1
                self.send(TID_PORT, self.peer, self.pkt)
            else:
                self.send(0, peer, error_pkt(E_UNDEF, "busy, retry later"))
            return
        if mode != "octet":
            self.send(0, peer, error_pkt(E_ILLEGAL, "octet mode only"))
            return
        try:
            size, read = self.files.open(name)
        except OSError as e:
            code = e.args[0] if e.args and isinstance(e.args[0], int) and e.args[0] < 8 else E_NOTFOUND
            self.send(0, peer, error_pkt(code, "cannot open file"))
            return
        if size > MAX_FILE:
            self.send(0, peer, error_pkt(E_FULL, "file too large"))
            return
        self.busy, self.peer, self.size, self.read = True, peer, size, read
        self.block, self.retries, self.name = 1, 0, name
        self.t_start, self.retx0 = now, self.n["retx"]
        if not self._send_block(now):
            self.send(TID_PORT, peer, error_pkt(E_UNDEF, "read failed"))
            self._finish(False)

    def rx(self, local_port, peer, pkt, now):
        self.now = now
        if len(pkt) < 4:
            self.n["bad"] += 1
            return
        op = (pkt[0] << 8) | pkt[1]
        if local_port == TFTP_PORT:
            if op == RRQ:
                self._rrq(peer, pkt, now)
            elif op == WRQ:
                self.send(0, peer, error_pkt(E_ACCESS, "read only"))
            else:
                self.n["bad"] += 1
                self.send(0, peer, error_pkt(E_ILLEGAL, "expected RRQ"))
            return
        if not self.busy:
            self.n["bad"] += 1
            return
        if peer != self.peer:
            self.n["bad"] += 1
            self.send(TID_PORT, peer, error_pkt(E_TID, "unknown transfer ID"))
            return
        if op == ERROR:
            self._finish(False)
            return
        if op != ACK:
            self.n["bad"] += 1
            return
        blk = (pkt[2] << 8) | pkt[3]
        if blk != self.block:
            return                          # duplicate ACK: never resend on it
        if len(self.pkt) - 4 < BLOCK:
            self._finish(True)              # final block acknowledged
            return
        self.block += 1
        self.retries = 0
        if not self._send_block(now):
            self.send(TID_PORT, self.peer, error_pkt(E_UNDEF, "read failed"))
            self._finish(False)

    def tick(self, now):
        self.now = now
        if not self.busy or now - self.sent_at < self.timeout_ms:
            return
        self.retries += 1
        if self.retries > self.max_retries:
            self.send(TID_PORT, self.peer, error_pkt(E_UNDEF, "timeout"))
            self._finish(False)
            return
        self.n["retx"] += 1
        self.sent_at = now
        self.send(TID_PORT, self.peer, self.pkt)


class MemFiles:
    """name -> bytes, or name -> callable returning bytes (fresh capture)."""

    def __init__(self, table):
        self.table = table

    def open(self, name):
        if "/" in name or ".." in name:
            raise OSError(E_ACCESS)
        src = self.table.get(name)
        if src is None:
            raise OSError(E_NOTFOUND)
        data = src() if callable(src) else src
        mv = memoryview(data)
        return len(data), lambda off, n: bytes(mv[off:off + n])
