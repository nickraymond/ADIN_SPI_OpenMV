# n6c_utc_listen.py -- how often does the Spotter publish spotter/utc-time?
# Run with mpremote run (interrupts /sdcard/main.py). Subscribes as the demo
# node and prints one UTC line per message with uptime and the gap since the
# last one, for LISTEN_S seconds. Bench 2026-12-18: the soak got utc-time only
# in cycles 1-3 within 20 s of boot. Lines: UP, UTC <up_s> <gap_s> <iso>, END.
import bm, machine, struct, time

NODE = 0xBE9C000000000016
TOPIC = "spotter/utc-time"
LISTEN_S = 2400
EPOCH_OFF = 0 if time.gmtime(0)[0] == 1970 else 946684800

print("RTC now", "%04d-%02d-%02d %02d:%02d:%02d" % time.gmtime()[:6])
bm.init(machine.UART(3, 115200, rxbuf=8192), NODE)
bm.sub(TOPIC)
t0 = time.ticks_ms()
print("UP")
last = None
n = 0
while time.ticks_diff(time.ticks_ms(), t0) < LISTEN_S * 1000:
    r = bm.recv()
    if r is None:
        time.sleep_ms(50)
        continue
    if r[1] != TOPIC or len(r[2]) < 8:
        continue
    now = time.ticks_ms()
    us = struct.unpack("<Q", bytes(r[2][:8]))[0]
    t = time.gmtime(us // 1000000 - EPOCH_OFF)
    gap = -1 if last is None else time.ticks_diff(now, last) // 1000
    print("UTC %d %d %04d-%02d-%02dT%02d:%02d:%02dZ" % ((time.ticks_diff(now, t0) // 1000, gap) + t[:6]))
    last = now
    n += 1
s = bm.stats()
print("END n=%d rx=%d bad=%d" % (n, s["rx_frames"], s["rx_bad_frames"]))
