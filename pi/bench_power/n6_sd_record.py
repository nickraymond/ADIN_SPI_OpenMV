# n6_sd_record.py -- record the camera scene straight to /sdcard/<RUN>/ (run with run_power.sh). Nothing is drawn in.
# One clip per entry; det / seg run one 256 px tile per frame, stepping over the 40 tiles of a 1080p frame.
# H.264 gets exact 1/30 s timestamps (bytes per frame held at 8 Mbit/s / 30), so a 19 fps clip averages ~5 Mbit/s.
# Prints FILE lines (size, sha256 read back from the card) that pi_sd_clip_power.py uses to pull and check.
import binascii, codec, csi, gc, hashlib, machine, ml, os, time

RUN = "clips"                 # replaced per run
DET = "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"
SEG = "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"
CLIPS = (
    ("h1080_30s.h264", (1920, 1080), "h264", 8000000, 30, None),
    ("h960_10s.h264", (1280, 960), "h264", 8000000, 10, None),
    ("j1944_3s.mjpeg", (2592, 1944), "jpeg", 50, 3, None),
    ("h1080det_10s.h264", (1920, 1080), "h264", 8000000, 10, DET),
    ("h1080seg_10s.h264", (1920, 1080), "h264", 8000000, 10, SEG),
)
TFTP_MAX = 65535 * 512 - 1
U, D = time.ticks_us, time.ticks_diff


def mark(kind, tag, *a):
    print(kind, time.ticks_ms(), tag, *a)


def grid(w, h, t=256):
    def axis(n):
        k = -(-n // t)
        return [round(i * (n - t) / (k - 1)) for i in range(k)]
    return [(x, y, t, t) for y in axis(h) for x in axis(w)]


def record(name, size, kind, q, secs, mp):
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(size)
    cam.framerate(30)
    for _ in range(60):       # exposure
        cam.snapshot()
    norms = [ml.preprocessing.Normalization(scale=(0, 255), roi=r) for r in grid(*size)]
    model = models.get(mp)
    if model:
        model.predict([norms[0](cam.snapshot())])
    enc = codec.H264Encoder(size[0], size[1], fps=30, bitrate=q, keyframe_interval=30) if kind == "h264" else None
    path, tag = DIR + "/" + name, name.split(".")[0]
    i = total = enc_us = wr_us = wr_max = fr_max = 0
    why = "time"
    gc.collect()
    f = open(path, "wb")
    try:
        if enc:
            total += f.write(enc.sps_pps())
        mark("#P", tag)
        t0 = time.ticks_ms()
        last = U()
        while D(time.ticks_ms(), t0) < secs * 1000:
            im = cam.snapshot()
            if model:
                model.predict([norms[i % len(norms)](im)])
            a = U()
            d = enc.encode(im, timestamp_us=i * 33333) if enc else im.to_jpeg(quality=q).bytearray()
            b = U()
            if total + len(d) > TFTP_MAX:
                why = "TFTP size cap"
                break
            total += f.write(d)
            c = U()
            enc_us += D(b, a)
            wr_us += D(c, b)
            wr_max = max(wr_max, D(c, b))
            fr_max = max(fr_max, D(c, last))
            last = c
            i += 1
            if i % 30 == 0:       # model outputs fill the heap in a few seconds
                gc.collect()
        ms = D(time.ticks_ms(), t0)
        mark("#R", tag, "frames", i, "infs", i if model else 0, "ms", ms, "stop", why)
    finally:
        f.close()
        if enc:
            enc.deinit()
        cam.shutdown(True)
    h, n, buf = hashlib.sha256(), 0, bytearray(32768)
    with open(path, "rb") as f:
        while True:
            k = f.readinto(buf)
            if not k:
                break
            h.update(memoryview(buf)[:k])
            n += k
    print("FILE %s size=%d sha256=%s %dx%d %s frames=%d ms=%d fps=%.2f enc_ms=%.1f write_ms=%.2f write_max_ms=%.1f frame_max_ms=%.1f on_card=%s" % (
        name, total, binascii.hexlify(h.digest()).decode(), size[0], size[1], kind, i, ms, i * 1000 / ms,
        enc_us / i / 1000, wr_us / i / 1000, wr_max / 1000, fr_max / 1000, "ok" if n == total else "SHORT %d" % n))


for c in ("LED_RED", "LED_GREEN", "LED_BLUE"):
    try:
        machine.LED(c).off()
    except Exception:
        pass
DIR = "/sdcard/" + RUN
cam = csi.CSI()
cam.reset()
cam.shutdown(True)           # idle means camera off
os.mkdir(DIR)                 # fails if the run exists: never overwrites a clip
models = {p: ml.Model(p) for p in (DET, SEG)}
mark("#P", "idle")
time.sleep(20)
mark("#R", "idle")
for c in CLIPS:
    try:
        record(*c)
    except Exception as e:
        mark("#E", c[0], repr(e))
    gc.collect()
mark("#P", "end")
os.sync() if hasattr(os, "sync") else None
print("free MB", os.statvfs("/sdcard")[0] * os.statvfs("/sdcard")[3] // 1000000)
