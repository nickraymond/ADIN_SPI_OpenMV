# n6c demo -- /sdcard/main.py on an N6 running the bm_n6c firmware (the C BM
# node). Commands come from the Spotter console over the BM bus:
#
#   bm pub n6/cmd photo 1 1     full-res JPEG, 2592x1944 q90
#   bm pub n6/cmd clip 1 1      5 s 1080p H.264 clip (8 Mbit/s, ~3 MB)
#   bm pub n6/cmd status 1 1    clock, files, link counters
#
# The N6 records to its own SD card (/sdcard/n6c/), then prints on the Spotter
# console that it is done, with the size, sha256 and the exact command that
# copies the file to the Spotter's SD card over TFTP:
#
#   tftp be9c000000000016 <file> <name on the Spotter SD>
#
# The clock comes from the Spotter: the N6 listens to "spotter/utc-time" (the
# Spotter's UTC, GPS-backed when it has a fix) and sets its RTC from it. Until
# then file names use uptime.
#
# Escape hatch: /flash/NO_BM. Crash -> /sdcard/n6c/crash.txt.
# The previous (MicroPython node) boot file is kept as /sdcard/main_mpy_demo.py.

import binascii, bm, gc, hashlib, machine, os, struct, sys, time

NODE = 0xBE9C000000000016
CMD_TOPIC = "n6/cmd"
UTC_TOPIC = "spotter/utc-time"
DIR = "/sdcard/n6c"
KEEP = 3                       # files kept registered for TFTP (RAM)
CLIP_S = 5
CLIP_BITRATE = 8000000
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


def camera(size):
    import csi
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(size)
    cam.framerate(30)
    for _ in range(30):                # exposure settles
        cam.snapshot()
    return cam


def photo():
    say("photo: capturing 2592x1944")
    gc.collect()
    cam = camera((2592, 1944))
    jpg = cam.snapshot().to_jpeg(quality=90).bytearray()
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
        while time.ticks_diff(time.ticks_ms(), t0) < CLIP_S * 1000:
            f.write(enc.encode(cam.snapshot(), timestamp_us=n * 33333))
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
    say("done %s %d B sha256 %s in %d ms. Copy to Spotter SD: tftp %016x %s %s"
        % (name, len(buf), sha(buf)[:16], time.ticks_diff(time.ticks_ms(), t0),
           NODE, name, name))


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
    while True:
        r = bm.recv()
        if r is None:
            time.sleep_ms(20)
            continue
        node, topic, data = r
        if topic == UTC_TOPIC:
            set_clock(data)
        elif topic == CMD_TOPIC:
            command(data)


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
