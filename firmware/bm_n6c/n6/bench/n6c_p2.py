# n6c_p2.py -- P2 gate on the N6: the C stack serves TFTP over the udp/<node>
# tunnel while Python only registers buffers (run with mpremote run, driven by
# pi_n6c_p2.py). Files: rand130k.bin (photo-sized), rand1m.bin. After LOAD_AT
# completed transfers Python starts 1080p H.264 + one detector tile per frame
# (frames discarded) and keeps it up until the end: transfers must not care.
# Lines: FILE <name> size=<n> sha256=<hex>, READY, LOAD start|end, TSTATS
# <json>, LOG <stack log line>, DONE.
import binascii, bm, codec, csi, gc, hashlib, json, machine, ml, os, time

NODE = 0xBE9C000000000017
RUN_S = 1500
LOAD_AT = 20
DET = "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite"
T, D = time.ticks_ms, time.ticks_diff


def rand(n):
    b = bytearray(n)
    mv = memoryview(b)
    for i in range(0, n, 4096):
        mv[i:i + 4096] = os.urandom(min(4096, n - i))
    return b


def drain():
    l = bm.log()
    if l:
        for ln in l.split("\n"):
            if ln:
                print("LOG", ln)


u = machine.UART(3, 115200, rxbuf=8192)
bm.init(u, NODE)
files = {"rand130k.bin": rand(130000), "rand1m.bin": rand(1000000)}
for name, buf in files.items():
    bm.tftp_file(name, buf)
    print("FILE %s size=%d sha256=%s" % (name, len(buf),
          binascii.hexlify(hashlib.sha256(buf).digest()).decode()))
gc.collect()
print("READY", T(), "node %016x" % NODE, json.dumps(bm.tftp_stats()))

t0 = last = T()
cam = enc = model = None
frames = 0
while D(T(), t0) < RUN_S * 1000:
    st = bm.tftp_stats()
    if cam is None and st["done"] >= LOAD_AT:
        cam = csi.CSI()
        cam.reset()
        cam.pixformat(csi.RGB565)
        cam.framesize((1920, 1080))
        cam.framerate(30)
        norm = ml.preprocessing.Normalization(scale=(0, 255), roi=(832, 412, 256, 256))
        model = ml.Model(DET)
        enc = codec.H264Encoder(1920, 1080, fps=30, bitrate=8000000, keyframe_interval=30)
        enc.sps_pps()
        bm.reset_gap()
        lt0 = T()
        print("LOAD start", T(), "done", st["done"])
    if cam is not None:
        im = cam.snapshot()
        model.predict([norm(im)])
        enc.encode(im, timestamp_us=frames * 33333)
        frames += 1
        if frames % 30 == 0:
            gc.collect()
    else:
        time.sleep_ms(50)
    if D(T(), last) >= 10000:
        last = T()
        drain()
        print("TSTATS", T(), json.dumps(st))
        if cam is not None:
            s = bm.stats()
            print("LOADSTAT frames", frames, "fps %.2f" % (frames * 1000 / max(1, D(T(), lt0))),
                  "max_gap_ms", s["max_gap_ms"], "tx_dropped", s["tx_dropped"],
                  "rx_bad", s["rx_bad_frames"], "rx_ovr", s["rx_overruns"])
drain()
s = bm.stats()
s["neighbors"] = ["%016x" % n for n in s["neighbors"]]
print("STATS", json.dumps(s))
print("TSTATS", T(), json.dumps(bm.tftp_stats()))
print("DONE", T())
