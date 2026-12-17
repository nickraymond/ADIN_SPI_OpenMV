#!/usr/bin/env python3
"""pi_demo_check.py -- after a reset, watch the N6 console (read-only) and have the Spotter pull snap.jpg once;
writes runs.jsonl with the FILE line size/sha so pi_sd_verify.py can check the Spotter SD copy."""
import json, os, re, select, threading, time
from pi_clip_power import SPOT, n6, open_port, pull
d = os.path.expanduser("~/bench_power/%s_democheck" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())); os.makedirs(d)
lines = []
def console(fd):
    buf = b""
    with open(d + "/n6_console.txt", "w", buffering=1) as f:
        while True:
            if select.select([fd], [], [], 0.5)[0]:
                buf += os.read(fd, 4096)
                *ls, buf = buf.split(b"\n")
                for l in ls:
                    s = l.decode(errors="replace").strip(); lines.append(s); f.write(s + "\n")
for i in range(60):
    try:
        cfd = open_port(n6()); break
    except BaseException:
        time.sleep(1)
threading.Thread(target=console, args=(cfd,), daemon=True).start()
time.sleep(25)
fd = open_port(SPOT); con = open(d + "/spotter.log", "wb")
local = "dc_%s.jpg" % time.strftime("%H%M%S", time.gmtime())
res, a, b = pull(fd, con, "snap.jpg", local, 300)
time.sleep(3)
f = [l for l in lines if l.startswith("FILE snap.jpg")]
print("pull", res, "%.1f s" % (b - a), f[-1:] , [l for l in lines if l.startswith("TFTP_")][-1:])
m = re.search(r"size=(\d+) sha256=(\w+)", f[-1]) if f else None
if m:
    open(d + "/runs.jsonl", "w").write(json.dumps({"name": "snap.jpg", "local": local, "size": int(m[1]), "sha256": m[2], "result": res}) + "\n")
print("run folder", d)
