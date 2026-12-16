#!/usr/bin/env python3
"""Power while the standalone demo main.py serves snap.jpg x3 and max.jpg x1 to the Spotter. Opens the N6 console read-only."""
import os, re, select, signal, subprocess, sys, threading, time
from pi_clip_power import HERE, PY, SPOT, n6, open_port, pull
d = os.path.expanduser("~/bench_power/%s_demo" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())); os.makedirs(d)
lines, mk = [], open(d + "/markers.txt", "w", buffering=1)
def note(s, t=None):
    lines.append(s); mk.write("%.4f %s\n" % (t or time.monotonic(), s))
def console(fd):
    buf = b""
    while True:
        if select.select([fd], [], [], 0.5)[0]:
            buf += os.read(fd, 4096)
            *ls, buf = buf.split(b"\n")
            for l in ls: note(l.decode(errors="replace").strip())
log = subprocess.Popen([PY, HERE + "/log_power.py", "--out", d + "/power.csv"], stderr=open(d + "/logger.log", "w"))
threading.Thread(target=console, args=(open_port(n6()),), daemon=True).start()
time.sleep(3); note("#P 0 demo_idle"); time.sleep(40); note("#R 0 demo_idle")
fd = open_port(SPOT); con = open(d + "/spotter.log", "wb"); ok = True
for i, name in enumerate(["snap.jpg", "snap.jpg", "snap.jpg", "max.jpg"], 1):
    res, a, b = pull(fd, con, name, "dm%d_%s.jpg" % (i, time.strftime("%H%M%S", time.gmtime())), 900)
    note("#P 0 pull%d_%s" % (i, name[:-4]), a); note("#R 0 pull%d_%s" % (i, name[:-4]), b)
    time.sleep(2); ok &= res == "complete"
    print(name, res, "%.1f s" % (b - a), [l for l in lines if l.startswith("TFTP_")][-1:], flush=True)
note("#P 0 end"); log.send_signal(signal.SIGTERM); log.wait()
print(subprocess.run([sys.executable, HERE + "/power_windows.py", d + "/power.csv", d + "/markers.txt"], capture_output=True, text=True).stdout)
print("folder", d, "ok", ok)
