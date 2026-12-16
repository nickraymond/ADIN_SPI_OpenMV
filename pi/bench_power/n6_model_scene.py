# n6_model_scene.py -- detector and segmenter on the live 1080p scene, all 40 tiles of every frame: a power window of raw
# predict, then a few frames with the outputs turned into boxes and mask sizes (counts only, no accuracy claim).
# Decode as urchin_detector_pipeline app/train/yolox.py + app/evaluate/instance.py: score = objectness x class,
# sigmoids already applied, NMS over the whole frame; mask = coefficients x prototypes > 0 inside the box, on the 1/4 grid.
# Control: /sdcard/urchin_tile.bmp, a pipeline test tile with known urchins. Run with run_power.sh.
import csi, gc, image, math, ml, time

SCORE, IOU, SECS, FRAMES = 0.3, 0.5, 60, 5
M = (("det", "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"), ("seg", "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"))


def mark(kind, tag, *a):
    print(kind, time.ticks_ms(), tag, *a)


def grid(w, h, t=256):
    def axis(n):
        k = -(-n // t)
        return [round(i * (n - t) / (k - 1)) for i in range(k)]
    return [(x, y, t, t) for y in axis(h) for x in axis(w)]


def boxes(outs, ox, oy):
    protos = next((o for o in outs if o.shape[1] == 64), None)
    found, top = [], 0.0
    for o in outs:
        n = o.shape[1]
        if n == 64:
            continue
        a, s = o[0], 256 // n
        for y in range(n):
            r = a[y]
            for x in range(n):
                c = r[x][4] * r[x][5]
                top = max(top, c)
                if c < SCORE:
                    continue
                v = r[x]
                cx, cy, w, h = (v[0] + x) * s, (v[1] + y) * s, math.exp(v[2]) * s, math.exp(v[3]) * s
                found.append([c, ox + cx - w / 2, oy + cy - h / 2, w, h, [v[k] for k in range(6, len(v))], protos, ox, oy])
    return found, top


def iou(a, b):
    w = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    h = min(a[2] + a[4], b[2] + b[4]) - max(a[2], b[2])
    i = max(0, w) * max(0, h)
    return i / (a[3] * a[4] + b[3] * b[4] - i + 1e-9)


def nms(f):
    f.sort(key=lambda r: -r[0])
    keep = []
    for r in f:
        if all(iou(r, k) < IOU for k in keep):
            keep.append(r)
    return keep


def mask_share(r):                # share of the box's 1/4-grid cells that are mask
    p, n, t = r[6][0], 0, 0
    for y in range(max(0, int((r[2] - r[8]) / 4)), min(64, int((r[2] - r[8] + r[4]) / 4) + 1)):
        for x in range(max(0, int((r[1] - r[7]) / 4)), min(64, int((r[1] - r[7] + r[3]) / 4) + 1)):
            t += 1
            n += sum(c * q for c, q in zip(r[5], p[y][x])) > 0
    return n / max(t, 1)


def report(what, keep, top):
    print("DET", what, "n", len(keep), "top_score %.3f" % top, [
        (round(r[0], 2), int(r[1]), int(r[2]), int(r[3]), int(r[4])) + ((round(mask_share(r), 2),) if r[6] is not None else ())
        for r in keep[:12]])


cam = csi.CSI()
cam.reset()
cam.pixformat(csi.RGB565)
cam.framesize((1920, 1080))
cam.framerate(30)
for _ in range(60):
    cam.snapshot()
g = grid(1920, 1080)
norms = [ml.preprocessing.Normalization(scale=(0, 255), roi=r) for r in g]
models = [(k, ml.Model(p)) for k, p in M]
for k, m in models:
    tag = k + "_full_scene"
    mark("#P", tag)
    t0, fr = time.ticks_ms(), 0
    while time.ticks_diff(time.ticks_ms(), t0) < SECS * 1000:
        im = cam.snapshot()
        for n in norms:
            m.predict([n(im)])
        fr += 1
        gc.collect()
    mark("#R", tag, "frames", fr, "infs", fr * len(g))
    for f in range(FRAMES):
        im = cam.snapshot()
        found, top = [], 0.0
        for n, r in zip(norms, g):
            a, t = boxes(m.predict([n(im)]), r[0], r[1])
            found += a
            top = max(top, t)
            gc.collect()
        report("%s scene frame %d" % (k, f), nms(found), top)
mark("#P", "end")
try:
    im = image.Image("/sdcard/urchin_tile.bmp", copy_to_fb=False)
    n = ml.preprocessing.Normalization(scale=(0, 255), roi=(0, 0, 256, 256))
    for k, m in models:
        a, t = boxes(m.predict([n(im)]), 0, 0)
        report("%s control tile" % k, nms(a), t)
except Exception as e:
    print("control failed", repr(e))
cam.shutdown(True)
