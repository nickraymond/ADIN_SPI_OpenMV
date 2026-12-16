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
# Bytes/5 s = mean bytes/frame * 150 (30 fps). The TFTP-rig N6 has NO SD card
# and /flash is ~3 MB, so nothing is written: each frame's bytes are counted
# and dropped (wr_ms is therefore 0). Header (SPS/PPS) bytes are counted too.
# mp4.py is skipped because it cannot mux HD at 30 fps (S31).
# Leaves UART3 alone (wired to a live BM mote on that rig).
#
# Quality: H.264 luma MSE comes from the encoder hardware (encoder.mse());
# it agreed with ffmpeg PSNR on the Mac to within about 1 dB.
# JPEG rows print psnr_db None: decoding a JPEG on this firmware to measure it
# is WRONG (8.5 dB on-board vs 42.5 dB on the Mac for the same frame). Instead
# the last frame of each JPEG run is dumped over USB (gray source + JPEG, in
# CRC-checked base64 chunks: DUMP / D / END lines). PSNR from that gray source
# is also unreliable (~36 dB where an RGB565 source gives 42-49 dB), so use an
# RGB565 source frame for JPEG quality.
#
# Changed 2026-12-16 for PR #3247 head 673e0f0c (v5.0.1-309):
#   - draw_rectangle/draw_circle/draw_string take coordinates as one tuple.
#   - draw_string needs /rom/RobotoMono-Regular.ttf, absent from the rig's
#     older ROMFS, so text() draws block text from framebuf's 8x8 font.
#   - the encoder is always closed, so one failed run cannot fail the rest.
# Resolutions, codec settings and frame counts are unchanged.
# Caveat: with the lens capped the "noisy" frames hold little real noise, so
# the H.264 ratios are a best case.
import binascii, framebuf, gc, os, time, math, csi, image, codec

NFRAMES = 150            # 5 s at 30 fps
STEP_US = 33333
PSNR_EVERY = 15
RESOLUTIONS = ((1920, 1080), (1280, 960))
SCENES = ("clean", "noisy")
JPEG_Q = (50, 70, 90)
H264 = (("br", 4000000), ("br", 8000000), ("br", 16000000),
        ("q", 50), ("q", 75))


def log(*a):
    print(*a)


RUNS = {}


def text(img, x0, y0, s, col, k, w, keep):
    # Block text from framebuf's 8x8 font: this firmware's draw_string() needs
    # /rom/RobotoMono-Regular.ttf, absent from the rig's (older) ROMFS.
    if x0 >= w or x0 + len(s) * 8 * k <= 0:
        return
    runs = RUNS.get(s)
    if runs is None:
        n = len(s) * 8
        fb = framebuf.FrameBuffer(bytearray(len(s) * 8), n, 8, framebuf.MONO_HLSB)
        fb.text(s, 0, 0, 1)
        runs = []
        for y in range(8):
            x = 0
            while x < n:
                if fb.pixel(x, y):
                    a = x
                    while x < n and fb.pixel(x, y):
                        x += 1
                    runs.append((a, y, x - a))
                x += 1
        if keep:
            RUNS[s] = runs
    for a, y, l in runs:
        img.draw_rectangle((x0 + a * k, y0 + y * k, l * k, k), color=col, fill=True)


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
        img.draw_rectangle((0, 0, w, h), color=(40, 70, 90), fill=True)
    off = t * 6
    for kind, x, y, sw, sh, col, i in shapes:
        xx = (x - off) % span - 200
        if kind == 0:
            img.draw_rectangle((xx, y, sw, sh), color=col, fill=True)
        elif kind == 1:
            img.draw_circle((xx, y, sh // 2), color=col, fill=True)
        else:
            text(img, xx, y, "N6 H264 %d" % i, col, 4, w, True)
    # bouncing ball: local motion on a different vector
    period = 2 * (h - 120)
    by = (t * 11) % period
    by = by if by < (h - 120) else period - by
    img.draw_circle(((t * 17) % w, 60 + by, 60), color=(255, 220, 0), fill=True)
    text(img, 16, 16, "frame %05d" % t, (255, 255, 255), 3, w, False)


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


def dump(tag, data):
    m = memoryview(data)
    print("DUMP", tag, len(m))
    for i in range(0, len(m), 1500):
        c = m[i:i + 1500]
        print("D", i, binascii.crc32(c), binascii.b2a_base64(c).decode().strip())
        time.sleep_ms(2)
    print("END", tag)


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


def run(*a):
    global ENC
    try:
        return _run(*a)
    finally:
        if ENC is not None:
            ENC.deinit()
            ENC = None


ENC = None
KEEP = []


def _run(c, w, h, scene, codec_kind, val, shapes, span):
    global ENC
    clean = scene == "clean"
    name = "%dx%d_%s_%s%s" % (w, h, scene, codec_kind,
                              val // 1000000 if codec_kind == "br" else val)
    enc = None
    if codec_kind == "br":
        enc = codec.H264Encoder(w, h, fps=30, bitrate=val, keyframe_interval=30)
    elif codec_kind == "q":
        enc = codec.H264Encoder(w, h, fps=30, quality=val, keyframe_interval=30)
    ENC = enc
    gen = encd = wr = 0
    nbytes = 0
    mses = []
    first_err = None
    gc.collect()
    t0 = time.ticks_ms()
    if True:
        if enc is not None:
            hdr = enc.sps_pps()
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
            n = len(data)
            g2 = time.ticks_us()
            gen += time.ticks_diff(b, a)
            encd += time.ticks_diff(e, b)
            wr += time.ticks_diff(g2, e)
            nbytes += n
            if t % PSNR_EVERY == 0 and t > 0:
                try:
                    if enc is None:
                        pass    # on-board JPEG decode misreads (checked off-board); see KEEP
                    else:
                        mses.append(enc.mse())
                except Exception as ex:
                    if first_err is None:
                        first_err = repr(ex)
            if enc is None and t == NFRAMES - 1:
                KEEP.append((name, img.to_grayscale(copy=True), bytes(data)))
            out = None
            data = None
    total = time.ticks_diff(time.ticks_ms(), t0)
    mse = sum(mses) / len(mses) if mses else -1
    row = {
        "name": name, "w": w, "h": h, "scene": scene, "codec": codec_kind,
        "setting": val, "frames": NFRAMES,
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
    log("ROW", row)
    return row


def main():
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
                    nm, g, j = KEEP.pop()
                    dump(nm + ".gray", g.bytearray())
                    dump(nm + ".jpg", j)
                    g = j = None
                    gc.collect()
                except Exception as ex:
                    log("FAIL", w, h, scene, "jpeg", q, repr(ex))
            for kind, val in H264:
                try:
                    run(c, w, h, scene, kind, val, shapes, span)
                except Exception as ex:
                    log("FAIL", w, h, scene, kind, val, repr(ex))
    log("DONE")


main()
