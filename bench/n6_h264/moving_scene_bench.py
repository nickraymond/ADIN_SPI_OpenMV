# N6 H.264 vs MJPEG on a MOVING scene, at 1080p and 1280x960.
#
# Runs ON the N6 (PR #3247 firmware: needs `import codec`). Owed since S31,
# whose ratios were static-scene ceilings (DEV_LOG 2026-09-07 night).
#
# The lens cap is on, so the scene is synthetic: ~40 seeded shapes and text
# strings panning left 6 px/frame, a bouncing ball, and a frame-counter
# overlay. Two variants bracket reality:
#   clean - flat background, so no sensor noise at all (a CEILING for H.264)
#   noisy - shapes drawn over the live capped-lens frame at max gain, so
#           roughly 40% of each frame is real, uncorrelated sensor noise
#           (S31: noise, not motion, is what costs P-frames)
#
# Timing is split so the numbers are honest:
#   gen_ms   capture + scene drawing (same for both codecs; not codec cost)
#   enc_ms   JPEG compress / H.264 encode only
#   wr_ms    SD write only
# enc_fps = 1000/enc_ms is what the encoder sustains; e2e_fps is the whole
# loop including our synthetic drawing, which a real camera would not pay.
#
# H.264 rate control follows the timestamps it is given; we feed exact
# 33333 us steps (S31's trap: real ticks at a lower loop rate inflate the
# per-frame bit budget and flatter both size and picture).
#
# Bytes/5 s = mean bytes/frame * 150 (30 fps). Clips go to /sdcard/h264b/ as
# raw Annex-B (.h264, SPS/PPS from the SAME encoder first) and concatenated
# JPEG (.mjpeg); mp4.py is skipped because it cannot mux HD at 30 fps (S31).
#
# Quality: H.264 luma MSE comes from the encoder hardware (encoder.mse());
# JPEG luma MSE is measured on-board on every 15th frame by decoding the JPEG
# and differencing it against the source in grayscale. Both become PSNR (dB).
import gc, os, time, math, csi, image, codec

NFRAMES = 150            # 5 s at 30 fps
STEP_US = 33333
PSNR_EVERY = 15
OUT = "/sdcard/h264b"
RESOLUTIONS = ((1920, 1080), (1280, 960))
SCENES = ("clean", "noisy")
JPEG_Q = (50, 70, 90)
H264 = (("br", 4000000), ("br", 8000000), ("br", 16000000),
        ("q", 50), ("q", 75))


def log(*a):
    print(*a)
    with open(OUT + "/log.txt", "a") as f:
        f.write(" ".join(str(x) for x in a) + "\n")


def lcg(seed):
    s = seed
    while True:
        s = (s * 1103515245 + 12345) & 0x7FFFFFFF
        yield s


def make_shapes(w, h):
    r = lcg(1234)
    shapes = []
    span = w + 400
    for i in range(40):
        kind = next(r) % 3
        x = next(r) % span
        y = next(r) % h
        sw = 40 + next(r) % 300
        sh = 30 + next(r) % 220
        col = (next(r) % 256, next(r) % 256, next(r) % 256)
        shapes.append((kind, x, y, sw, sh, col, i))
    return shapes, span


def draw_scene(img, shapes, span, t, clean, w, h):
    if clean:
        img.draw_rectangle(0, 0, w, h, color=(40, 70, 90), fill=True)
    off = t * 6
    for kind, x, y, sw, sh, col, i in shapes:
        xx = (x - off) % span - 200
        if kind == 0:
            img.draw_rectangle(xx, y, sw, sh, color=col, fill=True)
        elif kind == 1:
            img.draw_circle(xx, y, sh // 2, color=col, fill=True)
        else:
            img.draw_string(xx, y, "N6 H264 %d" % i, color=col, scale=4)
    # bouncing ball: local motion on a different vector
    period = 2 * (h - 120)
    by = (t * 11) % period
    by = by if by < (h - 120) else period - by
    img.draw_circle((t * 17) % w, 60 + by, 60, color=(255, 220, 0), fill=True)
    img.draw_string(16, 16, "frame %05d" % t, color=(255, 255, 255), scale=3)


def luma_mse(src, jpg):
    g = src.to_grayscale(copy=True)
    d = jpg.to_grayscale(copy=True)      # decodes the JPEG
    g.difference(d)
    bins = g.get_histogram(bins=256).bins()
    d = None
    g = None
    return sum(i * i * b for i, b in enumerate(bins))


def psnr(mse):
    return 99.0 if mse <= 0 else 10 * math.log10(65025.0 / mse)


def setup(c, w, h, clean):
    c.reset()
    c.pixformat(csi.RGB565)
    c.framesize((w, h))
    c.framerate(30)
    # Auto gain stays on: with the cap on, AGC climbs to max gain, which is
    # what makes the 'noisy' background real sensor noise.
    for _ in range(15):
        c.snapshot()
    return c.width(), c.height()


def run(c, w, h, scene, codec_kind, val, shapes, span):
    clean = scene == "clean"
    name = "%dx%d_%s_%s%s" % (w, h, scene, codec_kind,
                              val // 1000000 if codec_kind == "br" else val)
    path = OUT + "/" + name + (".mjpeg" if codec_kind == "jpeg" else ".h264")
    enc = None
    if codec_kind == "br":
        enc = codec.H264Encoder(w, h, fps=30, bitrate=val, keyframe_interval=30)
    elif codec_kind == "q":
        enc = codec.H264Encoder(w, h, fps=30, quality=val, keyframe_interval=30)
    gen = encd = wr = 0
    nbytes = 0
    mses = []
    first_err = None
    gc.collect()
    t0 = time.ticks_ms()
    with open(path, "wb") as f:
        if enc is not None:
            hdr = enc.sps_pps()
            f.write(hdr)
            nbytes += len(hdr)
        for t in range(NFRAMES):
            a = time.ticks_us()
            img = c.snapshot()
            draw_scene(img, shapes, span, t, clean, w, h)
            b = time.ticks_us()
            if enc is None:
                out = img.to_jpeg(quality=val, copy=True)
                data = out.bytearray()
            else:
                data = enc.encode(img, timestamp_us=t * STEP_US)
            e = time.ticks_us()
            f.write(data)
            n = len(data)
            g2 = time.ticks_us()
            gen += time.ticks_diff(b, a)
            encd += time.ticks_diff(e, b)
            wr += time.ticks_diff(g2, e)
            nbytes += n
            if t % PSNR_EVERY == 0 and t > 0:
                try:
                    if enc is None:
                        mses.append(luma_mse(img, out))
                    else:
                        mses.append(enc.mse())
                except Exception as ex:
                    if first_err is None:
                        first_err = repr(ex)
            out = None
            data = None
    total = time.ticks_diff(time.ticks_ms(), t0)
    if enc is not None:
        enc.deinit()
    sz = os.stat(path)[6]
    mse = sum(mses) / len(mses) if mses else -1
    row = {
        "name": name, "w": w, "h": h, "scene": scene, "codec": codec_kind,
        "setting": val, "frames": NFRAMES, "file_bytes": sz,
        "bytes_per_frame": nbytes // NFRAMES,
        "mb_per_5s": round(nbytes / NFRAMES * 150 / 1e6, 2),
        "mbit_s_at_30fps": round(nbytes / NFRAMES * 30 * 8 / 1e6, 2),
        "gen_ms": round(gen / NFRAMES / 1000, 1),
        "enc_ms": round(encd / NFRAMES / 1000, 1),
        "wr_ms": round(wr / NFRAMES / 1000, 1),
        "enc_fps": round(1e6 * NFRAMES / encd, 1) if encd else 0,
        "e2e_fps": round(1000 * NFRAMES / total, 1),
        "psnr_db": round(psnr(mse), 1) if mse >= 0 else None,
        "psnr_note": first_err,
    }
    if sz != nbytes:
        row["SIZE_MISMATCH"] = nbytes
    log("ROW", row)
    return row


def main():
    try:
        os.mkdir(OUT)
    except OSError:
        pass
    log("BEGIN", time.ticks_ms(), os.uname())
    c = csi.CSI(stream=False)
    for (w, h) in RESOLUTIONS:
        for scene in SCENES:
            gc.collect()
            fw, fh = setup(c, w, h, scene == "clean")
            if (fw, fh) != (w, h):
                log("SKIP framesize", (w, h), "got", (fw, fh))
                continue
            shapes, span = make_shapes(w, h)
            for q in JPEG_Q:
                try:
                    run(c, w, h, scene, "jpeg", q, shapes, span)
                except Exception as ex:
                    log("FAIL", w, h, scene, "jpeg", q, repr(ex))
            for kind, val in H264:
                try:
                    run(c, w, h, scene, kind, val, shapes, span)
                except Exception as ex:
                    log("FAIL", w, h, scene, kind, val, repr(ex))
    log("DONE")


main()
