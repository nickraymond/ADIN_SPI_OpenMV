# n6_tftp_bench.py -- TFTP speed/stress server for the Spotter's `tftp` command
# (run with mpremote; driver: pi_tftp_bench.py). Node + tunnel: n6_bm_node.py.
#
# MODE "stills": snap.jpg (live VGA q60), max.jpg (live, full sensor, q90) and
#                fix.jpg (one full-sensor JPEG taken at start, then fixed).
# MODE "clip":   clip.mjpeg, CLIP_S seconds at full sensor size, recorded into
#                RAM at start (the N6 has no SD card). JPEG quality is searched
#                so the clip lands near CLIP_BYTES. Raw MJPEG: ffplay -f mjpeg.
#
# The lens may be capped, so every frame gets random rectangles and a frame
# number drawn in; sensor noise at full gain supplies the rest of the detail.
# Each file's size and sha256 is printed as a FILE line, to check the SD copy.

import binascii, csi, gc, hashlib, random, time
import n6_bm_node as nn
import n6_tftp

MODE = "stills"
CLIP_S = 5
CLIP_BYTES = 3000000
RUN_S = 600
RAM_KEEP = 1200000            # heap left for the node while the clip is held

cam = csi.CSI()


def setup(size):
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(getattr(csi, size))
    for _ in range(30):       # let exposure settle: first frames are black
        cam.snapshot()


def frame(q, n_rect, label):
    im = cam.snapshot()
    w, h = cam.width(), cam.height()
    for _ in range(n_rect):
        rw, rh = random.randint(w // 80, w // 10), random.randint(h // 80, h // 10)
        im.draw_rectangle((random.randint(0, w - rw), random.randint(0, h - rh), rw, rh),
                          color=(random.getrandbits(8), random.getrandbits(8),
                                 random.getrandbits(8)), fill=True)
    im.draw_string((20, 20), label, color=(255, 255, 255), scale=max(1, w // 320))
    return bytes(im.to_jpeg(quality=q).bytearray())


class Chunks:
    """List of bytes objects served as one file."""

    def __init__(self, name, parts, note):
        self.parts, self.starts, self.size = parts, [], 0
        h = hashlib.sha256()
        for p in parts:
            self.starts.append(self.size)
            self.size += len(p)
            h.update(p)
        self.i = 0
        print("FILE %s size=%d sha256=%s %s" % (
            name, self.size, binascii.hexlify(h.digest()).decode(), note))

    def read(self, off, n):
        while self.starts[self.i] > off:          # new transfer / retransmit
            self.i -= 1
        out = b""
        while n:
            while off >= self.starts[self.i] + len(self.parts[self.i]):
                self.i += 1
            a = off - self.starts[self.i]
            piece = self.parts[self.i][a:a + n]
            out += piece
            off += len(piece)
            n -= len(piece)
        return out


class Files:
    def __init__(self):
        self.fixed = {}
        self.n = 0

    def open(self, name):
        f = self.fixed.get(name)
        if f is None and MODE == "stills" and name in ("snap.jpg", "max.jpg"):
            self.n += 1
            size, q, r = ("VGA", 60, 60) if name == "snap.jpg" else ("WQXGA2", 90, 300)
            setup(size)
            f = Chunks(name, [frame(q, r, "N6 #%d" % self.n)],
                       "%dx%d q%d rects=%d" % (cam.width(), cam.height(), q, r))
        if f is None:
            raise OSError(n6_tftp.E_NOTFOUND)
        return f.size, f.read


def record(target):
    setup("WQXGA2")
    per = target // (CLIP_S * 9)                  # ~9-10 fps measured, JPEG-limited
    lo, hi = 2, 90
    while lo < hi:                                # highest quality that fits
        mid = (lo + hi + 1) // 2
        if len(frame(mid, 1, "probe")) <= per:
            lo = mid
        else:
            hi = mid - 1
    gc.collect()
    room = gc.mem_free() - RAM_KEEP
    parts, total, why = [], 0, "time"
    gc.disable()                                  # a full-heap collect costs frames
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < CLIP_S * 1000:
        j = frame(lo, 1, "frame %d" % len(parts))
        if total + len(j) > room:
            why = "RAM full"
            break
        parts.append(j)
        total += len(j)
    ms = time.ticks_diff(time.ticks_ms(), t0)
    gc.enable()
    gc.collect()
    return Chunks("clip.mjpeg", parts, "%dx%d q%d frames=%d ms=%d fps=%.1f stop=%s" % (
        cam.width(), cam.height(), lo, len(parts), ms, len(parts) * 1000 / ms, why))


files = Files()
if MODE == "clip":
    files.fixed["clip.mjpeg"] = record(CLIP_BYTES)
else:
    setup("WQXGA2")
    files.fixed["fix.jpg"] = Chunks("fix.jpg", [frame(20, 60, "fixed")],
                                    "%dx%d q20 rects=60" % (cam.width(), cam.height()))
cam.shutdown(True) if MODE == "clip" else None
print("READY free=%d" % gc.mem_free())
nn.main(run_s=RUN_S, files=files)
