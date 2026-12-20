#!/usr/bin/env python3
"""pi_n6c_hil_verify.py REF_DIR -- morning check of the overnight HIL soak.

REF_DIR holds barren.jpg, barren.h264 and SHA256 (the same reference files
the N6 has). Puts the Spotter SD on USB, mounts it read-only, and checks every
bm/be9c000000000016/hil_* file against the reference by size and sha256, then
unmounts and resets the Spotter. Joins that with ~/bm_bench/n6c/hil/events.jsonl
(cycles started, files ready, pulls ok / failed) and prints a per-cycle table
and a summary. Writes ~/bm_bench/n6c/hil/verify.json. Only run it when the
soak driver is stopped (it needs the Spotter console)."""
import glob, hashlib, json, os, re, subprocess as sp, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
OUT = os.path.expanduser("~/bm_bench/n6c/hil")
NODE = "be9c000000000016"
MNT = "/mnt/spotsd"


def say(cmd, wait=3):
    import termios
    fd = os.open(SPOT, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, a)
    os.write(fd, (cmd + "\r\n").encode())
    time.sleep(wait)
    os.close(fd)


def main():
    ref = sys.argv[1]
    expect = {}
    for line in open(os.path.join(ref, "SHA256")):
        sha, name = line.split()
        expect[name.split(".")[1]] = (os.path.getsize(os.path.join(ref, name)), sha)
    events = [json.loads(l) for l in open(os.path.join(OUT, "events.jsonl"))]
    say("sd usb")
    for _ in range(40):
        r = sp.run("sudo blkid -s LABEL -o value /dev/sda1", shell=True, capture_output=True, text=True)
        if r.stdout.strip() == "SPOT-31593C":
            break
        time.sleep(1)
    else:
        sys.exit("SD not visible; the Spotter may need `reset`")
    sp.run(["sudo", "mkdir", "-p", MNT], check=True)
    sp.run(["sudo", "mount", "-t", "vfat", "-o", "ro", "/dev/sda1", MNT], check=True)
    files, sd_free = {}, None
    try:
        for f in sorted(glob.glob(os.path.join(MNT, "bm", NODE, "*_*"))):
            d = open(f, "rb").read()
            files[os.path.basename(f)] = (len(d), hashlib.sha256(d).hexdigest())
        df = sp.run(["df", "-B1", "--output=size,avail", MNT], capture_output=True, text=True).stdout.split()
        sd_free = dict(size_B=int(df[-2]), avail_B=int(df[-1])) if len(df) >= 4 else None
    finally:
        sp.run(["sudo", "umount", MNT])
        say("reset", 1)
    # live_* files (camera media, no reference): check them against what the
    # N6 said in its done line (size + first 16 hex of sha256).
    said = {e["name"]: (e["size"], e["sha16"]) for e in events if e["kind"] == "ready"}
    live = {}
    for name, (size, sha) in files.items():
        m = re.match(r"live_(\d+)_(std|hdr|clip)_", name)
        if not m:
            continue
        want = said.get(name)
        v = "OK" if want == (size, sha[:16]) else ("BAD %d B %s" % (size, sha[:16]) if want else "no done line")
        live.setdefault(int(m.group(1)), {})[m.group(2)] = v
    if live:
        print("live cycle | std | hdr | clip")
        for c in sorted(live):
            print("%5d | %s | %s | %s" % (c, live[c].get("std", "missing"), live[c].get("hdr", "missing"),
                                          live[c].get("clip", "missing")))
    live_ok = sum(v == "OK" for c in live.values() for v in c.values())
    live_bad = sum(v != "OK" for c in live.values() for v in c.values())
    cycles = {}
    for name, (size, sha) in files.items():
        m = re.match(r"hil_(\d+)_(img|clip)_", name)
        if not m:
            continue
        ext = "jpg" if m.group(2) == "img" else "h264"
        ok = (size, sha) == expect[ext]
        cycles.setdefault(int(m.group(1)), {})[m.group(2)] = "OK" if ok else "BAD %d B %s" % (size, sha[:16])
    ready = {e["name"] for e in events if e["kind"] == "ready"}
    pulled = {e["name"] for e in events if e["kind"] == "pulled"}
    failed = [e for e in events if e["kind"] in ("pull_failed", "pull_timeout")]
    errors = [e["text"] for e in events if e["kind"] == "n6" and ("ERROR" in e["text"] or "FAILED" in e["text"])]
    starts = [e["text"] for e in events if e["kind"] == "n6" and e["text"].startswith("hil: cycle") and "start" in e["text"]]
    live_starts = [e["text"] for e in events if e["kind"] == "n6" and e["text"].startswith("live: cycle") and "start" in e["text"]]
    print("cycle | img | clip")
    for c in sorted(cycles):
        print("%5d | %s | %s" % (c, cycles[c].get("img", "missing"), cycles[c].get("clip", "missing")))
    n_ok = sum(v == "OK" for c in cycles.values() for v in c.values())
    n_bad = sum(v.startswith("BAD") for c in cycles.values() for v in c.values())
    summary = dict(cycles_started=len(starts), files_ready=len(ready), pulls_ok=len(pulled),
                   pulls_failed=len(failed), sd_files=len(files), sd_ok=n_ok, sd_bad=n_bad,
                   n6_errors=errors, failed=failed[:20], sd_free=sd_free,
                   live_cycles=len(live), live_ok=live_ok, live_bad=live_bad)
    print(json.dumps(summary, indent=1))
    json.dump(dict(summary=summary, cycles=cycles), open(os.path.join(OUT, "verify.json"), "w"), indent=1)
    print("VERDICT", "PASS" if n_bad == 0 and live_bad == 0 and not errors and not failed
          and n_ok == 2 * len(starts) and live_ok == 3 * len(live_starts) else "CHECK")


main()
