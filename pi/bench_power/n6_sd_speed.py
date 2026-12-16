# n6_sd_speed.py -- sequential SD write / read-back speed on the N6; removes its own test file.
import gc, os, time
D = time.ticks_diff
print("uname", os.uname()[2:4]); s = os.statvfs("/sdcard")
print("sdcard total MB %.0f free MB %.0f cluster %d" % (s[0] * s[2] / 1e6, s[0] * s[3] / 1e6, s[0]))
print("files", os.listdir("/sdcard"))
p = "/sdcard/_speed.bin"
for chunk in (4096, 32768, 262144, 1000000, 5000000):
    gc.collect(); b = bytearray(chunk); n = max(1, 10000000 // chunk); worst = 0
    t0 = time.ticks_ms()
    with open(p, "wb") as f:
        for _ in range(n):
            a = time.ticks_ms(); f.write(b); worst = max(worst, D(time.ticks_ms(), a))
    w = D(time.ticks_ms(), t0); t0 = time.ticks_ms()
    with open(p, "rb") as f:
        while f.readinto(b): pass
    r = D(time.ticks_ms(), t0)
    print("chunk %7d x%d write %.2f MB/s worst %d ms, read %.2f MB/s" % (chunk, n, chunk * n / w / 1000, worst, chunk * n / r / 1000))
    del b
os.remove(p); print("done", os.listdir("/sdcard"))
