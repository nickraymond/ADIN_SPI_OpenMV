#!/usr/bin/env python3
"""pi_sd_clip_power.py RUN RECORD_FOLDER NAME [NAME ...] -- Spotter pulls clips that n6_sd_record.py put in the N6's
/sdcard/<RUN>/, with the INA3221 logging. Sizes and sha256 come from the FILE lines in RECORD_FOLDER/markers.txt.
Writes ~/bench_power/<UTC>_sdclips/ (runs.jsonl after each clip). Check the copies with pi_sd_verify.py."""
import json, os, re, signal, subprocess, sys, threading, time
from pi_clip_power import HERE, MPR, PY, SPOT, n6, open_port, pull

run, rec, names = sys.argv[1], sys.argv[2], sys.argv[3:]
info = {m[1]: (int(m[2]), m[3], m[4]) for m in
        re.finditer(r"FILE (\S+) size=(\d+) sha256=(\w+) (.*)", open(os.path.join(rec, "markers.txt")).read())}
for n in names:
    if n not in info:
        sys.exit("%s has no FILE line in %s" % (n, rec))
d = os.path.expanduser("~/bench_power/%s_sdclips" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
os.makedirs(d)
src = open(os.path.join(HERE, "n6_sd_serve.py")).read().replace('RUN = "clips" ', 'RUN = "%s" ' % run)
open(d + "/board.py", "w").write(src)
log = subprocess.Popen([PY, HERE + "/log_power.py", "--out", d + "/power.csv"], stderr=open(d + "/logger.log", "w"))
lines, mk = [], open(d + "/markers.txt", "w", buffering=1)


def note(s, t=None):
    lines.append(s); mk.write("%.4f %s\n" % (t or time.monotonic(), s))


proc = subprocess.Popen([MPR, "connect", n6(), "run", d + "/board.py"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
threading.Thread(target=lambda: [note(l.rstrip()) for l in proc.stdout], daemon=True).start()
print("run folder", d, flush=True)
ok = 0
try:
    t = time.time()
    while not any("NEIGHBOR_UP" in l for l in lines):
        if proc.poll() is not None or time.time() - t > 60:
            raise RuntimeError("N6 not ready: " + " | ".join(lines[-4:]))
        time.sleep(0.5)
    note("#P 0 node_idle"); time.sleep(20); note("#R 0 node_idle")
    for n in names:
        size, sha, content = info[n]
        stem, ext = n.rsplit(".", 1)
        local = "%s_%s.%s" % (stem[:9].rstrip("_"), time.strftime("%H%M%S", time.gmtime()), ext)
        before = sum(l.startswith("TFTP_") for l in lines)
        fd = open_port(SPOT)
        try:
            with open(d + "/spotter.log", "ab") as con:
                res, a, b = pull(fd, con, n, local, size / 4000 + 300)
        finally:
            os.close(fd)
        tag = "tx_" + stem
        note("#P 0 " + tag, a); note("#R 0 " + tag, b)
        time.sleep(2)
        end = [l for l in lines if l.startswith("TFTP_")]
        r = dict(name=n, local=local, size=size, sha256=sha, content=content, result=res, wall_s=round(b - a, 2),
                 kBps=round(size / (b - a) / 1000, 2) if res == "complete" else None, n6=end[-1] if len(end) > before else None)
        open(d + "/runs.jsonl", "a").write(json.dumps(r) + "\n")
        print(json.dumps(r), flush=True)
        ok += res == "complete"
finally:
    note("#P 0 end")
    proc.terminate(); proc.wait()
    log.send_signal(signal.SIGTERM); log.wait()
print(subprocess.run([sys.executable, HERE + "/power_windows.py", d + "/power.csv", d + "/markers.txt", "--json", d + "/windows.json"],
                     capture_output=True, text=True).stdout)
print("SDCLIPS END %d of %d complete" % (ok, len(names)), flush=True)
