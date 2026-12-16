# n6_power_sweep.py -- speed and power windows for the N6 + PS5520 (H.264 firmware, urchin models in /rom).
# Run with run_power.sh. Nothing is stored or sent: encoded frames are counted and dropped.
# *_tile = one 256 px tile per frame (stepping over the frame); *_full = all 40 tiles of every 1080p frame.
# Raw predict only: no box or mask decode. H.264 gets exact 1/30 s timestamps, so bytes per frame are held.
import codec, csi, gc, machine, ml, time

WARM_S, RUN_S = 15, 120
DET = "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"
SEG = "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"
MAX, FHD, SXG = (2592, 1944), (1920, 1080), (1280, 960)
WINDOWS = (     # tag, size, codec, quality or bitrate, model, tiles per frame, draw overlay
    ("cap_1944", MAX, None, 0, None, 0, 0),
    ("cap_1080", FHD, None, 0, None, 0, 0),
    ("cap_960", SXG, None, 0, None, 0, 0),
    ("mjpeg50_1944", MAX, "jpeg", 50, None, 0, 0),
    ("mjpeg50_1080", FHD, "jpeg", 50, None, 0, 0),
    ("mjpeg50_960", SXG, "jpeg", 50, None, 0, 0),
    ("h264_1080", FHD, "h264", 8000000, None, 0, 0),
    ("h264_960", SXG, "h264", 8000000, None, 0, 0),
    ("h264_1080_overlay", FHD, "h264", 8000000, None, 0, 1),
    ("det_tile", FHD, None, 0, DET, 1, 0),
    ("det_full", FHD, None, 0, DET, 40, 0),
    ("seg_tile", FHD, None, 0, SEG, 1, 0),
    ("seg_full", FHD, None, 0, SEG, 40, 0),
    ("h264_1080_det_tile", FHD, "h264", 8000000, DET, 1, 0),
    ("h264_1080_det_full", FHD, "h264", 8000000, DET, 40, 0),
    ("h264_1080_seg_tile", FHD, "h264", 8000000, SEG, 1, 0),
    ("h264_1080_seg_full", FHD, "h264", 8000000, SEG, 40, 0),
)
U, D = time.ticks_us, time.ticks_diff


def mark(kind, tag, *a):
    print(kind, time.ticks_ms(), tag, *a)


def grid(w, h, t=256):
    def axis(n):
        k = -(-n // t)
        return [round(i * (n - t) / (k - 1)) for i in range(k)]
    return [(x, y, t, t) for y in axis(h) for x in axis(w)]


def overlay(im, i, w, h):
    for k in range(3):
        im.draw_rectangle(((i * 12 + k * w // 3) % (w - 200), 150 + k * h // 4, 180, 120),
                          color=(80 * k + 60, 200 - 60 * k, 90), fill=True)
    im.draw_circle(((i * 17) % w, 60 + (i * 11) % (h - 120), 60), color=(255, 220, 0), fill=True)


def loop(cam, tag, secs, enc, q, model, norms, tiles, draw, i):
    frames = infs = nbytes = enc_us = inf_us = errs = 0
    w, h = cam.width(), cam.height()
    t0 = time.ticks_ms()
    while D(time.ticks_ms(), t0) < secs * 1000:
        try:
            im = cam.snapshot()
        except RuntimeError as e:
            errs += 1
            mark("#E", tag, repr(e))
            if errs > 20:
                break
            continue
        if tiles:
            a = U()
            for k in range(tiles):
                model.predict([norms[(i * tiles + k) % len(norms)](im)])
            inf_us += D(U(), a)
            infs += tiles
        if draw:
            overlay(im, i, w, h)
        if q:
            a = U()
            d = enc.encode(im, timestamp_us=i * 33333) if enc else im.to_jpeg(quality=q).bytearray()
            enc_us += D(U(), a)
            nbytes += len(d)
            d = None
        frames += 1
        i += 1
        if frames % 30 == 0:
            gc.collect()
    ms = D(time.ticks_ms(), t0)
    mark("#R", tag, "frames", frames, "infs", infs, "ms", ms, "enc_ms %.2f" % (enc_us / 1000 / max(frames, 1)),
         "inf_ms %.2f" % (inf_us / 1000 / max(infs, 1)), "bytes_per_frame", nbytes // max(frames, 1))
    return i


def idle(tag):
    mark("#P", tag + "_warm")
    time.sleep(10)
    mark("#P", tag)
    time.sleep(60)
    mark("#R", tag)


for c in ("LED_RED", "LED_GREEN", "LED_BLUE"):
    try:
        machine.LED(c).off()
    except Exception:
        pass
cam = csi.CSI()
cam.reset()
cam.shutdown(True)
idle("idle")
models = {p: ml.Model(p) for p in (DET, SEG)}
size = None
for tag, sz, kind, q, mp, tiles, draw in WINDOWS:
    enc = None
    try:
        if sz != size:
            cam = csi.CSI()
            cam.reset()
            cam.pixformat(csi.RGB565)
            cam.framesize(sz)
            cam.framerate(30)
            size = sz
            assert (cam.width(), cam.height()) == sz
            norms = [ml.preprocessing.Normalization(scale=(0, 255), roi=r) for r in grid(*sz)]
        gc.collect()
        if kind == "h264":
            enc = codec.H264Encoder(sz[0], sz[1], fps=30, bitrate=q, keyframe_interval=30)
        mark("#P", tag + "_warm")
        i = loop(cam, tag + "_warm", WARM_S, enc, q, models.get(mp), norms, tiles, draw, 0)
        mark("#P", tag)
        loop(cam, tag, RUN_S, enc, q, models.get(mp), norms, tiles, draw, i)
    except Exception as e:
        mark("#E", tag, repr(e))
    finally:
        if enc:
            enc.deinit()
cam.shutdown(True)
idle("idle_end")
mark("#P", "end")
