# n6c demo -- /sdcard/main.py on an N6 running the bm_n6c firmware (the C BM
# node). Commands come from the Spotter console over the BM bus:
#
#   bm pub n6/cmd photo 1 1     full-res JPEG, 2592x1944 q90
#   bm pub n6/cmd clip 1 1      5 s 1080p H.264 clip (8 Mbit/s, ~3 MB)
#   bm pub n6/cmd status 1 1    clock, files, link counters
#
# The N6 records to its own SD card (/sdcard/n6c/), then prints on the Spotter
# console that it is done, with the size, sha256 and the exact command that
# copies the file into the node's folder on the Spotter's SD card over TFTP:
#
#   tftp be9c000000000016 <file> bm/be9c000000000016/<file>
#
# and adds a line (name, size, sha256) to /bm/be9c000000000016/NNNN_media.log
# on the Spotter SD. The node cannot start that copy itself: the Spotter's
# tftp client is console-only, and the Spotter drops spotter/fappend data
# (bench 2026-12-18: 680 kB and 3 MB pushed, nothing written).
#
# The clock comes from the Spotter: the N6 listens to "spotter/utc-time" (the
# Spotter's UTC, GPS-backed when it has a fix) and sets its RTC from it. The
# RTC keeps running through a reset, so when no Spotter time arrives the N6
# falls back to it if it was set since power-up (year >= 2026). Otherwise file
# names use uptime (up<N>).
#
# HIL soak mode (file /sdcard/n6c/HIL present): on every boot the N6 runs one
# cycle with KNOWN media instead of the camera: it reads ref/barren.jpg
# (2592x1944) and ref/barren.h264 (1920x1080, 5 s) from /sdcard/n6c/, checks
# them against ref/SHA256, writes each to a new hil_NNNN_* file, reads it back
# and checks it, then serves it and prints the usual done/tftp line. When the
# Spotter switches the BM bus off (no frames from the mote for BUS_DOWN_S) it
# waits, and when the bus comes back it resets itself: one boot per Spotter
# power cycle. (On the bench the N6 is USB-powered, so the reset stands in for
# the power cut.) Delete the HIL file to get the plain demo back.
#
# Escape hatch: /flash/NO_BM. Crash -> /sdcard/n6c/crash.txt.
# The previous (MicroPython node) boot file is kept as /sdcard/main_mpy_demo.py.

import binascii, bm, gc, hashlib, machine, math, os, struct, sys, time

NODE = 0xBE9C000000000016
CMD_TOPIC = "n6/cmd"
UTC_TOPIC = "spotter/utc-time"
DIR = "/sdcard/n6c"
KEEP = 3                       # files kept registered for TFTP (RAM)
CLIP_S = 5
CLIP_BITRATE = 8000000
HIL_FLAG = DIR + "/HIL"
LIVE_FLAG = DIR + "/LIVE"      # live soak: real camera media each cycle (wins over HIL)
LIVE_VER = "live5"             # soak phase tag, said every cycle (Nick: mark the change)
LIVE_Q = (80, 70, 50)          # same JPEG quality for std and hdr (q90 at 2592x1944
                               # failed once at ~2.2 MB, cycle 132: unfair pair)
BADFRAMES = DIR + "/badframes.log"   # every BADFRAME/RXOVERRUN line, appended
LINK_LOG = DIR + "/hil_link"   # one line: link counters of the last cycle, whole bus window
REF = DIR + "/ref"
BUS_DOWN_S = 20
EPOCH_OFF = 0 if time.gmtime(0)[0] == 1970 else 946684800

clock_set = False
served = []                    # [(name, buf)] newest last


def say(text):
    print(text)
    try:
        bm.spotter_log("n6: " + text)
    except OSError:            # command ring full: try once more shortly
        time.sleep_ms(50)
        bm.spotter_log("n6: " + text)


def fprintf(fname, text):
    """One line to /bm/<node>/NNNN_<fname> on the Spotter SD (spotter/fprintf,
    the same payload bm_core's spotter_log() builds)."""
    f, d = fname.encode(), text.encode()
    bm.pub("spotter/fprintf", struct.pack("<QHHB", 0, len(f), len(d), 1) + f + d + b"\x00", 1, 2)


def stamp():
    if clock_set:
        t = time.gmtime()
        return "%04d%02d%02dT%02d%02d%02dZ" % t[:6]
    return "up%d" % (time.ticks_ms() // 1000)


def sha(buf):
    return binascii.hexlify(hashlib.sha256(buf).digest()).decode()


def serve(name, buf):
    bm.tftp_file(name, buf)
    served.append((name, buf))
    while len(served) > KEEP:
        old = served[0][0]
        try:
            bm.tftp_file(old)          # stop serving the oldest
        except OSError:                # being sent right now: keep it for now
            break
        served.pop(0)
    gc.collect()


def set_clock(data):
    global clock_set
    if len(data) < 8:
        return
    utc_us = struct.unpack("<Q", bytes(data[:8]))[0]
    t = time.gmtime(utc_us // 1000000 - EPOCH_OFF)
    machine.RTC().datetime((t[0], t[1], t[2], t[6] + 1, t[3], t[4], t[5], 0))
    if not clock_set:
        clock_set = True
        say("clock set from Spotter: %04d-%02d-%02d %02d:%02d:%02d UTC" % t[:6])


def rtc_fallback():
    """The N6 RTC keeps running through machine.reset() (backup domain), so a
    clock the Spotter set before the reset is still good. Use it when the
    Spotter's time does not arrive (soak 2026-12-18: utc-time came only in
    cycles 1-3, later files were named up<N>). A year before 2026 means the
    RTC was never set since power-up."""
    global clock_set
    if clock_set:
        return
    t = time.gmtime()
    if t[0] >= 2026:
        clock_set = True
        say("clock from N6 RTC (set by Spotter before reset): %04d-%02d-%02d %02d:%02d:%02d UTC" % t[:6])
    else:
        say("clock not set: no Spotter time and N6 RTC unset (year %d)" % t[0])


_log_t = 0


def log_poll():
    """Drain the C stack's log ring (8 KB, drops new lines when full) once a
    second and pass on link faults: BADFRAME (why, sizes, first bytes) and
    RXOVERRUN lines from firmware 2026-12-20 on. Also kept in BADFRAMES."""
    global _log_t
    now = time.ticks_ms()
    if time.ticks_diff(now, _log_t) < 1000:
        return
    _log_t = now
    text = bm.log()
    if not text:
        return
    for ln in text.split("\n"):
        if "BADFRAME" in ln or "RXOVERRUN" in ln:
            stamp_ln = "%s %s" % (stamp(), ln)
            try:
                with open(BADFRAMES, "a") as f:
                    f.write(stamp_ln + "\n")
            except OSError:
                pass
            say("link " + stamp_ln)


def camera(size, fps=30, warm=30):
    import csi
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(size)
    if fps:
        cam.framerate(fps)
    for _ in range(warm):              # exposure settles
        cam.snapshot()
    return cam


def photo():
    say("photo: capturing 2592x1944")
    gc.collect()
    # Same setup as the MicroPython demo that served max.jpg (no framerate
    # call, short warm-up). Bench 2026-12-18: with framerate(30) the q90
    # compress of this frame failed ("Compression Failed!"), so step the
    # quality down rather than give up.
    cam = camera((2592, 1944), fps=0, warm=10)
    im = cam.snapshot()
    jpg = None
    for q in (90, 80, 70, 50):
        try:
            jpg = im.to_jpeg(quality=q).bytearray()
            break
        except OSError as e:
            say("photo: q%d compress failed (%s), retrying lower" % (q, e))
            gc.collect()
            im = cam.snapshot()
    if jpg is None:
        raise OSError("JPEG compress failed at every quality")
    name = "img_%s.jpg" % stamp()
    with open(DIR + "/" + name, "wb") as f:
        f.write(jpg)
    del cam
    return name, bytes(jpg)


def clip():
    import codec
    say("clip: recording %d s 1080p H.264" % CLIP_S)
    gc.collect()
    cam = camera((1920, 1080))
    enc = codec.H264Encoder(1920, 1080, fps=30, bitrate=CLIP_BITRATE, keyframe_interval=30)
    name = "clip_%s.h264" % stamp()
    path = DIR + "/" + name
    n = 0
    with open(path, "wb") as f:
        f.write(enc.sps_pps())
        t0 = time.ticks_ms()
        u0 = time.ticks_us()
        while time.ticks_diff(time.ticks_ms(), t0) < CLIP_S * 1000:
            # real capture time, not n * 33333: the encoder runs ~17-18 fps
            f.write(enc.encode(cam.snapshot(), timestamp_us=time.ticks_diff(time.ticks_us(), u0)))
            n += 1
            if n % 30 == 0:
                gc.collect()
        ms = time.ticks_diff(time.ticks_ms(), t0)
    del enc, cam
    gc.collect()
    size = os.stat(path)[6]
    buf = bytearray(size)
    with open(path, "rb") as f:
        f.readinto(buf)
    say("clip: %d frames in %d ms (%.1f fps)" % (n, ms, n * 1000 / ms))
    return name, buf


def done(name, buf, t0):
    serve(name, buf)
    digest = sha(buf)
    fprintf("media.log", "%s %d %s\n" % (name, len(buf), digest))
    say("done %s %d B sha256 %s in %d ms. Copy to Spotter SD: tftp %016x %s bm/%016x/%s"
        % (name, len(buf), digest[:16], time.ticks_diff(time.ticks_ms(), t0),
           NODE, name, NODE, name))


def read_file(path):
    size = os.stat(path)[6]
    buf = bytearray(size)
    with open(path, "rb") as f:
        f.readinto(buf)
    return buf


def jpeg(im, tag, qs=(90, 80, 70, 50)):
    """-> (bytes, quality used)."""
    for q in qs:
        try:
            # bytes(): to_jpeg() without a copy compresses into one shared
            # buffer, so the HDR JPEG overwrote the standard one (cycle 124:
            # the 2.2 MB std file was the 1.37 MB hdr file + old tail).
            return bytes(im.to_jpeg(quality=q).bytearray()), q
        except OSError as e:
            say("%s: q%d compress failed (%s), retrying lower" % (tag, q, e))
            gc.collect()
    raise OSError("%s: JPEG compress failed at every quality" % tag)


# PS5520 local tone mapping (LTM): bank 6, mode register 0x98 = 0x05 on /
# 0x04 off, 0xF1 = 0x01 latches it. Values from OpenMV PR #3380 (kwagyeman,
# "Add PS5520 LTM enable ioctls"); this build predates that ioctl, so the N6
# writes the registers itself and reads them back.
PS_BANK = 0xEF
PS_BANK_LTM = 0x06
PS_BANK_DEF = 0x01             # the driver leaves bank 1 selected
PS_LTM_MODE = 0x98
PS_LTM_ON = 0x05
PS_LTM_OFF = 0x04
PS_LTM_UPD = 0xF1
PS_LTM_VAL = 0x9A              # [7:4] dehaze, [3:0] brightness (driver table)
PS_LTM_BACKLIGHT = 0x99
LTM_SETTLE = 4                 # frames for an LTM change to land


def ltm_regs(cam):
    """-> (mode, val, backlight) read back from the sensor's LTM bank."""
    cam.__write_reg(PS_BANK, PS_BANK_LTM)
    r = (cam.__read_reg(PS_LTM_MODE), cam.__read_reg(PS_LTM_VAL),
         cam.__read_reg(PS_LTM_BACKLIGHT))
    cam.__write_reg(PS_BANK, PS_BANK_DEF)
    return r


def set_ltm(cam, on):
    cam.__write_reg(PS_BANK, PS_BANK_LTM)
    cam.__write_reg(PS_LTM_MODE, PS_LTM_ON if on else PS_LTM_OFF)
    cam.__write_reg(PS_LTM_UPD, 0x01)
    cam.__write_reg(PS_BANK, PS_BANK_DEF)
    for _ in range(LTM_SETTLE):
        cam.snapshot()
    mode = ltm_regs(cam)[0]
    want = PS_LTM_ON if on else PS_LTM_OFF
    if mode != want:
        raise OSError("PS5520 LTM mode reg 0x98 reads 0x%02x, wrote 0x%02x" % (mode, want))


def tone_stats(im):
    """Highlight/shadow clipping on the L channel (0..100): the HDR yardstick."""
    h = im.get_histogram()
    b = h.l_bins()
    n = len(b)
    return "L mean %d p1 %d p99 %d clip-hi %.2f%% clip-lo %.2f%%" % (
        im.get_statistics().l_mean(), h.get_percentile(0.01).l_value(),
        h.get_percentile(0.99).l_value(), 100 * sum(b[n - 2:]), 100 * sum(b[:2]))


def photo_pair():
    """A standard photo and an HDR photo of the same scene, 2592x1944.

    The PS5520 is a single-shot HDR sensor (85 dB, OpenMV docs) and OpenMV
    runs it in HDR mode all the time: its on-sensor local tone mapping (LTM)
    folds the wide range into the 10-bit output. So the camera's own photo
    IS the true HDR photo. The pair isolates that one variable:

      hdr = the camera as it ships: auto exposure, LTM on
      std = the same exposure and gain locked, LTM off (linear, no HDR)

    (live1-4 used a software exposure bracket here instead, with a std that
    was already sensor-HDR.) Returns [(kind, jpg, info)], std first."""
    say("photo: capturing sensor-HDR (LTM on) + standard (LTM off) 2592x1944")
    gc.collect()
    cam = camera((2592, 1944), fps=0, warm=10)
    out = []
    im = cam.snapshot()
    e_auto = cam.exposure_us()
    try:
        g_auto = cam.gain_db()
    except Exception:
        g_auto = 0.0
    regs = ltm_regs(cam)
    st = tone_stats(im)
    hdr_jpg, q = jpeg(im, "hdr", LIVE_Q)
    hdr_info = "q%d sensor HDR, LTM on (0x98=%02x 0x9a=%02x 0x99=%02x), exp %d us gain %.1f dB, %s" % (
        (q,) + regs + (e_auto, g_auto, st))
    del im
    gc.collect()
    try:
        cam.auto_gain(False, gain_db=g_auto)
        cam.auto_exposure(False, exposure_us=e_auto)
        set_ltm(cam, False)
        im = cam.snapshot()
        regs = ltm_regs(cam)
        st = tone_stats(im)
        jpg, qs = jpeg(im, "std", LIVE_Q[LIVE_Q.index(q):])
        if qs != q:
            say("photo: std needed q%d, hdr was q%d: pair qualities differ" % (qs, q))
        out.append(("std", jpg,
                    "q%d LTM off (0x98=%02x), exp %d us gain %.1f dB locked, %s"
                    % ((qs, regs[0], cam.exposure_us(), g_auto, st))))
        del jpg, im
    except Exception as e:                         # keep the HDR photo
        say("photo: LTM-off standard FAILED: %r" % (e,))
        sys.print_exception(e)
        im = None
    try:
        set_ltm(cam, True)
    except Exception as e:
        say("photo: LTM restore FAILED: %r (camera reset follows)" % (e,))
    out.append(("hdr", hdr_jpg, hdr_info))
    del hdr_jpg
    cam.auto_exposure(True)
    cam.auto_gain(True)
    del cam
    gc.collect()
    return out


def live_cycle():
    try:
        n = int(open(DIR + "/hil_count").read()) + 1
    except (OSError, ValueError):
        n = 1
    with open(DIR + "/hil_count", "w") as f:
        f.write(str(n))
    say("live: cycle %d start (%s), clock %s" % (n, LIVE_VER, stamp() if clock_set else "not set"))
    try:
        say("live: last cycle link " + open(LINK_LOG).read().strip())
    except OSError:
        pass
    st = stamp()
    t0 = time.ticks_ms()
    try:
        pair = photo_pair()
        if len(pair) == 2 and pair[0][1][:8192] == pair[1][1][:8192]:
            say("live: ERROR std and hdr photos have the same first 8 kB (buffer reuse?)")
        for kind, jpg, info in pair:
            name = "live_%04d_%s_%s.jpg" % (n, kind, st)
            with open(DIR + "/" + name, "wb") as f:
                f.write(jpg)
            say("live: %s %s" % (name, info))
            done(name, bytes(jpg), t0)
            del jpg
            gc.collect()
        del pair
    except Exception as e:
        say("live: photo FAILED: %r" % (e,))
        sys.print_exception(e)
    t0 = time.ticks_ms()
    try:
        cname, buf = clip()
        name = "live_%04d_clip_%s.h264" % (n, st)
        os.rename(DIR + "/" + cname, DIR + "/" + name)
        done(name, buf, t0)
        del buf
    except Exception as e:
        say("live: clip FAILED: %r" % (e,))
        sys.print_exception(e)
    gc.collect()
    say("live: cycle %d files ready" % n)


def hil_cycle():
    try:
        n = int(open(DIR + "/hil_count").read()) + 1
    except (OSError, ValueError):
        n = 1
    with open(DIR + "/hil_count", "w") as f:
        f.write(str(n))
    expect = {}
    for line in open(REF + "/SHA256"):
        parts = line.split()
        if len(parts) == 2:
            expect[parts[1]] = parts[0]
    say("hil: cycle %d start, clock %s" % (n, stamp() if clock_set else "not set"))
    try:                           # counters of the last cycle, saved at its bus-down
        say("hil: last cycle link " + open(LINK_LOG).read().strip())
    except OSError:
        pass
    for kind, ref in (("img", "barren.jpg"), ("clip", "barren.h264")):
        t0 = time.ticks_ms()
        try:
            src = read_file(REF + "/" + ref)
            if sha(src) != expect.get(ref):
                say("hil: ERROR reference %s on the N6 SD is corrupt (sha %s)" % (ref, sha(src)[:16]))
                continue
            name = "hil_%04d_%s_%s.%s" % (n, kind, stamp(), ref.split(".")[1])
            with open(DIR + "/" + name, "wb") as f:
                f.write(src)
            del src
            gc.collect()
            buf = read_file(DIR + "/" + name)
            if sha(buf) != expect[ref]:
                say("hil: ERROR %s read back from the N6 SD differs from %s" % (name, ref))
                continue
            done(name, bytes(buf), t0)
            del buf
            gc.collect()
        except Exception as e:
            say("hil: %s FAILED: %r" % (kind, e))
            sys.print_exception(e)
    say("hil: cycle %d files ready" % n)


def status():
    s, t = bm.stats(), bm.tftp_stats()
    say("status clock=%s files=%s link rx=%d bad=%d txdrop=%d tftp done=%d aborted=%d"
        % (stamp() if clock_set else "not set", ",".join(n for n, _ in served) or "-",
           s["rx_frames"], s["rx_bad_frames"], s["tx_dropped"], t["done"], t["aborted"]))


def command(data):
    cmd = bytes(data).strip(b"\x00 \r\n").decode().lower()
    t0 = time.ticks_ms()
    try:
        if cmd in ("photo", "image", "img"):
            done(*photo(), t0)
        elif cmd in ("clip", "video", "clip5"):
            done(*clip(), t0)
        elif cmd == "status":
            status()
        else:
            say("unknown command '%s' (photo | clip | status)" % cmd)
    except Exception as e:
        say("%s FAILED: %r" % (cmd, e))
        sys.print_exception(e)


def main():
    try:
        os.mkdir(DIR)
    except OSError:
        pass
    uart = machine.UART(3, 115200, rxbuf=8192)   # P4 TX / P5 RX to the mote
    bm.init(uart, NODE)
    bm.sub(CMD_TOPIC)
    bm.sub(UTC_TOPIC)
    time.sleep_ms(3000)                            # neighbor up, subs announced
    say("C node up. Commands: bm pub %s photo|clip|status 1 1" % CMD_TOPIC)
    pending = []
    live = _exists(LIVE_FLAG)
    hil = live or _exists(HIL_FLAG)
    if hil:
        t0 = time.ticks_ms()                       # give the Spotter's time a chance
        while not clock_set and time.ticks_diff(time.ticks_ms(), t0) < 20000:
            r = bm.recv()
            if r and r[1] == UTC_TOPIC:
                set_clock(r[2])
            elif r and r[1] == CMD_TOPIC:
                pending.append(r[2])
            else:
                time.sleep_ms(50)
        rtc_fallback()
        live_cycle() if live else hil_cycle()
    else:
        rtc_fallback()                             # Spotter time still wins when it comes
    last_rx, last_change, bus_down = bm.stats()["rx_frames"], time.ticks_ms(), False
    while True:
        if hil:
            rx = bm.stats()["rx_frames"]
            now = time.ticks_ms()
            if rx != last_rx:
                if bus_down:
                    print("hil: bus back, resetting for the next cycle")
                    time.sleep_ms(2000)            # let the bus settle
                    machine.reset()
                last_rx, last_change = rx, now
            elif not bus_down and time.ticks_diff(now, last_change) > BUS_DOWN_S * 1000:
                bus_down = True
                # The bus is off, so nothing can reach the Spotter now: keep the
                # whole window's counters on the N6 SD and report them next boot.
                s, t = bm.stats(), bm.tftp_stats()
                with open(LINK_LOG, "w") as f:
                    f.write("rx=%d bad=%d txdrop=%d tftp done=%d aborted=%d\n"
                            % (s["rx_frames"], s["rx_bad_frames"], s["tx_dropped"], t["done"], t["aborted"]))
                print("hil: bus down (no frames for %d s), waiting" % BUS_DOWN_S)
        log_poll()
        r = bm.recv()
        if r is None:
            time.sleep_ms(20)
            if pending:
                command(pending.pop(0))
            continue
        node, topic, data = r
        if topic == UTC_TOPIC:
            set_clock(data)
        elif topic == CMD_TOPIC:
            command(data)
            # Times that arrived while the command ran are seconds old by now:
            # drop them (setting the RTC from them set it back, bench
            # 2026-12-18), keep any commands that queued up.
            while True:
                r = bm.recv()
                if r is None:
                    break
                if r[1] == CMD_TOPIC:
                    pending.append(r[2])
        while pending:
            command(pending.pop(0))


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


if _exists("/flash/NO_BM"):
    print("main.py: /flash/NO_BM present - BM node not started")
else:
    try:
        main()
    except KeyboardInterrupt:
        print("main.py: stopped by user")
    except Exception as e:
        try:
            with open(DIR + "/crash.txt", "w") as f:
                sys.print_exception(e, f)
        except OSError:
            pass
        sys.print_exception(e)
