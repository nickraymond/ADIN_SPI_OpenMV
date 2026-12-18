# n6c_p1.py -- P1 gate for the C BM node on the N6 (run with mpremote run,
# driven by pi_n6c_p1.py). Three phases, one variable at a time:
#   A  load WITHOUT bm: 1080p H.264 encode + one detector tile per frame
#      (frames discarded, nothing written) -> baseline fps
#   B  bm.init on UART3, idle IDLE_S: neighbors, pubs, spotter_log hellos
#   C  the same load as A WITH bm running -> fps + bm slot max gap
# spotter_log("n6c-p1 <phase> #<n>") every HELLO_MS; the Pi checks they all
# reach the Spotter console. Lines: PHASE, HELLO, STATS <json>, RX, LOG, DONE.
import bm, codec, csi, gc, json, machine, ml, time

NODE = 0xBE9C000000000017      # not ..16 (MicroPython node): proves it is this stack
LOAD_S = 30
IDLE_S = 60
HELLO_MS = 2000
DET = "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"
T = time.ticks_ms
D = time.ticks_diff
hello_n = 0
bm_up = False


def stats(tag):
    s = bm.stats()
    s["neighbors"] = ["%016x" % n for n in s["neighbors"]]
    s["tag"] = tag
    print("STATS", json.dumps(s))


def drain():
    while True:
        r = bm.recv()
        if not r:
            break
        print("RX", "%016x" % r[0], r[1], bytes(r[2]))
    l = bm.log()
    if l:
        for ln in l.split("\n"):
            if ln:
                print("LOG", ln)


def hello(phase):
    global hello_n
    hello_n += 1
    txt = "n6c-p1 %s #%d" % (phase, hello_n)
    bm.spotter_log(txt)
    bm.pub("bm_n6c/test", txt.encode(), 1, 2)
    print("HELLO", T(), txt)


def load(tag):
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize((1920, 1080))
    cam.framerate(30)
    for _ in range(30):
        cam.snapshot()
    norm = ml.preprocessing.Normalization(scale=(0, 255), roi=(832, 412, 256, 256))
    model = ml.Model(DET)
    model.predict([norm(cam.snapshot())])
    enc = codec.H264Encoder(1920, 1080, fps=30, bitrate=8000000, keyframe_interval=30)
    enc.sps_pps()
    gc.collect()
    print("PHASE", T(), tag, "start")
    t0 = last_h = T()
    n = nbytes = fr_max = 0
    prev = T()
    while D(T(), t0) < LOAD_S * 1000:
        im = cam.snapshot()
        model.predict([norm(im)])
        nbytes += len(enc.encode(im, timestamp_us=n * 33333))
        n += 1
        now = T()
        fr_max = max(fr_max, D(now, prev))
        prev = now
        if n % 30 == 0:
            gc.collect()
        if bm_up and D(now, last_h) >= HELLO_MS:
            last_h = now
            hello(tag)
            drain()
    ms = D(T(), t0)
    print("PHASE", T(), tag, "end frames", n, "ms", ms, "fps %.2f" % (n * 1000 / ms),
          "frame_max_ms", fr_max, "bytes", nbytes)
    del enc, model
    cam.deinit() if hasattr(cam, "deinit") else None
    gc.collect()


load("A_load_no_bm")

u = machine.UART(3, 115200, rxbuf=8192)
bm.init(u, NODE)
bm_up = True
bm.sub("bm_n6c/echo")
print("PHASE", T(), "B_idle start node %016x" % NODE)
bm.reset_gap()
t0 = last_h = T()
seen = False
while D(T(), t0) < IDLE_S * 1000:
    time.sleep_ms(50)
    if D(T(), last_h) >= HELLO_MS:
        last_h = T()
        hello("B")
    drain()
    s = bm.stats()
    if s["neighbors"] and not seen:
        seen = True
        print("NEIGHBOR_UP", T(), ["%016x" % n for n in s["neighbors"]])
stats("B_idle")
print("PHASE", T(), "B_idle end")

bm.reset_gap()
load("C_load_with_bm")
drain()
stats("C_load")
print("DONE", T())
