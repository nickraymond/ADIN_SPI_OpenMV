# n6_clip_tftp.py -- record one clip into N6 RAM, then serve it to the Spotter over TFTP (run by pi_clip_power.py).
# No SD card. The lens may be capped, so a moving ball, bars and a frame counter are drawn in.
# Frames get exact 1/30 s timestamps, so H.264 rate control holds bytes per frame, not bytes per real second.
# With a model, one 256 px tile per frame goes through it, stepping over the 40 tiles that cover a 1080p frame.
import binascii, codec, csi, framebuf, gc, hashlib, time
import n6_bm_node as nn
import n6_tftp

KIND = "h1080"                # replaced by the driver
RUN_S = 3600
KINDS = {                     # w, h, codec, setting, seconds, model
    "h1080": (1920, 1080, "h264", 8000000, 5, None),
    "h960": (1280, 960, "h264", 8000000, 5, None),
    "j1944": (2592, 1944, "mjpeg", 50, 2, None),
    "h1080det": (1920, 1080, "h264", 8000000, 5, "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"),
    "h1080seg": (1920, 1080, "h264", 8000000, 5, "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"),
}
RAM_KEEP = 1500000


def mark(kind, tag, *a):
    print(kind, time.ticks_ms(), tag, *a)


def grid(w, h, t=256):
    def axis(n):
        k = -(-n // t)
        return [round(i * (n - t) / (k - 1)) for i in range(k)]
    return [(x, y, t, t) for y in axis(h) for x in axis(w)]


def draw(im, i, w, h):
    for k in range(3):
        im.draw_rectangle(((i * 12 + k * w // 3) % (w - 200), 150 + k * h // 4, 180, 120),
                          color=(80 * k + 60, 200 - 60 * k, 90), fill=True)
    im.draw_circle(((i * 17) % w, 60 + (i * 11) % (h - 120), 60), color=(255, 220, 0), fill=True)
    s = "%04d" % i            # draw_string needs a font that this ROMFS lacks
    fb = framebuf.FrameBuffer(bytearray(32), 32, 8, framebuf.MONO_HLSB)
    fb.text(s, 0, 0, 1)
    for y in range(8):
        for x in range(32):
            if fb.pixel(x, y):
                im.draw_rectangle((16 + x * 6, 16 + y * 6, 6, 6), color=(255, 255, 255), fill=True)


class Chunks:
    def __init__(self, parts):
        self.parts, self.starts, self.size, self.i = parts, [], 0, 0
        h = hashlib.sha256()
        for p in parts:
            self.starts.append(self.size)
            self.size += len(p)
            h.update(p)
        self.sha = binascii.hexlify(h.digest()).decode()

    def read(self, off, n):
        while self.starts[self.i] > off:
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
    def __init__(self, name, f):
        self.name, self.f = name, f

    def open(self, name):
        if name != self.name:
            raise OSError(n6_tftp.E_NOTFOUND)
        return self.f.size, self.f.read


def record():
    w, h, kind, val, secs, mpath = KINDS[KIND]
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize((w, h))
    cam.framerate(30)
    assert (cam.width(), cam.height()) == (w, h)
    for _ in range(30):
        cam.snapshot()
    model = norms = None
    if mpath:
        import ml
        model = ml.Model(mpath)
        norms = [ml.preprocessing.Normalization(scale=(0, 255), roi=r) for r in grid(w, h)]
        model.predict([norms[0](cam.snapshot())])
    enc = codec.H264Encoder(w, h, fps=30, bitrate=val, keyframe_interval=30) if kind == "h264" else None
    parts = [bytes(enc.sps_pps())] if enc else []
    total, infs, why, i = 0, 0, "time", 0
    gc.collect()
    room = gc.mem_free() - RAM_KEEP
    gc.disable()
    mark("#P", "record")
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < secs * 1000:
        im = cam.snapshot()
        if model:                                    # before drawing: the model sees the camera frame
            model.predict([norms[i % len(norms)](im)])
            infs += 1
        draw(im, i, w, h)
        d = bytes(enc.encode(im, timestamp_us=i * 33333)) if enc else bytes(im.to_jpeg(quality=val).bytearray())
        if total + len(d) > room:
            why = "RAM full"
            break
        parts.append(d)
        total += len(d)
        i += 1
    ms = time.ticks_diff(time.ticks_ms(), t0)
    mark("#R", "record", "frames", i, "infs", infs, "ms", ms, "stop", why)
    gc.enable()
    if enc:
        enc.deinit()
    cam.shutdown(True)
    gc.collect()
    f = Chunks(parts)
    name = KIND + (".h264" if enc else ".mjpeg")
    print("FILE %s size=%d sha256=%s %dx%d %s%d frames=%d ms=%d fps=%.2f infs=%d stop=%s" % (
        name, f.size, f.sha, w, h, "br" if enc else "q", val, i, ms, i * 1000 / ms, infs, why))
    return name, f


for c in ("LED_RED", "LED_GREEN", "LED_BLUE"):
    try:
        __import__("machine").LED(c).off()
    except Exception:
        pass
name, f = record()
print("READY free=%d" % gc.mem_free())
nn.main(run_s=RUN_S, files=Files(name, f))
