#!/usr/bin/env python3
"""pi_n6c_p2.py [N_PULLS] -- P2 gate: Spotter pulls files from the C stack's
TFTP server on the N6 (node be9c000000000017), then the Spotter SD is
checked byte for byte. Stdlib + ~/mpv/bin/mpremote only. Runs n6c_p2.py on
the N6 (it starts 1080p H.264 + detector load after 20 completed pulls).
  pulls: N_PULLS x rand130k.bin, then 1 x rand1m.bin
Logs ~/bm_bench/n6c/p2_<tag>_{n6,spotter}.log, p2_<tag>.json; VERDICT lines.
Gate: every pull completes and is sha-identical on the SD; mean rate of the
130 kB pulls >= 6.0 kB/s (the MicroPython node's 6.06)."""
import glob, hashlib, json, os, re, select, subprocess as sp, sys, termios, time
HERE = os.path.dirname(os.path.abspath(__file__))
SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
MPR = os.path.expanduser("~/mpv/bin/mpremote")
OUT = os.path.expanduser("~/bm_bench/n6c")
NODE = "be9c000000000017"
MNT = "/mnt/spotsd"


def open_port(p):
    fd = os.open(p, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


def pull(fd, con, name, local, timeout):
    while select.select([fd], [], [], 0.2)[0]:
        con.write(os.read(fd, 4096))
    t0 = time.time()
    os.write(fd, ("tftp %s %s %s\r\n" % (NODE, name, local)).encode())
    buf, res = b"", "TIMEOUT"
    while time.time() - t0 < timeout:
        if not select.select([fd], [], [], 0.5)[0]:
            continue
        d = os.read(fd, 4096)
        con.write(d)
        con.flush()
        buf = buf[-600:] + d
        if b"Tftp complete" in buf:
            res = "complete"
            break
        if b"No more retries" in buf or b"Got TFTP error" in buf or b"Error opening file" in buf:
            res = "FAILED"
            break
    return res, time.time() - t0


def sd_check(fd, runs, files):
    os.write(fd, b"sd usb\r\n")
    for _ in range(40):
        r = sp.run("sudo blkid -s LABEL -o value /dev/sda1", shell=True, capture_output=True, text=True)
        if r.stdout.strip() == "SPOT-31593C":
            break
        time.sleep(1)
    else:
        return "SD not visible"
    sp.run(["sudo", "mkdir", "-p", MNT], check=True)
    sp.run(["sudo", "mount", "-t", "vfat", "-o", "ro", "/dev/sda1", MNT], check=True)
    try:
        for r in runs:
            f = os.path.join(MNT, r["local"])
            r["sha_ok"] = False
            if os.path.exists(f):
                d = open(f, "rb").read()
                r["sd_size"] = len(d)
                size, sha = files[r["name"]]
                r["sha_ok"] = len(d) == size and hashlib.sha256(d).hexdigest() == sha
    finally:
        sp.run(["sudo", "umount", MNT])
        os.write(fd, b"reset\r\n")
    return None


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    os.makedirs(OUT, exist_ok=True)
    n6 = (glob.glob("/dev/serial/by-id/usb-MicroPython_Pyboard*") or [None])[0]
    if not n6:
        sys.exit("FAIL: N6 not on USB")
    for p in (n6, SPOT):
        if sp.run(["fuser", p], capture_output=True).returncode == 0:
            sys.exit("FAIL: %s is held by another process (one owner per port)" % p)
    tag = time.strftime("%m%d%H%M%S")
    n6log = os.path.join(OUT, "p2_%s_n6.log" % tag)
    proc = sp.Popen([MPR, "connect", n6, "run", os.path.join(HERE, "n6c_p2.py")],
                    stdout=open(n6log, "w"), stderr=sp.STDOUT)
    for _ in range(120):
        if "READY" in open(n6log).read() or proc.poll() is not None:
            break
        time.sleep(1)
    t = open(n6log).read()
    print(t, flush=True)
    files = {m[0]: (int(m[1]), m[2]) for m in re.findall(r"^FILE (\S+) size=(\d+) sha256=(\w+)", t, re.M)}
    if "READY" not in t or len(files) != 2:
        proc.kill()
        sys.exit("FAIL: N6 script did not get READY")
    fd = open_port(SPOT)
    con = open(os.path.join(OUT, "p2_%s_spotter.log" % tag), "wb")
    plan = [("rand130k.bin", "p2_%s_%02d.bin" % (tag[4:], i), 150) for i in range(1, n + 1)]
    plan.append(("rand1m.bin", "p2_%s_1m.bin" % tag[4:], 600))
    runs = []
    for i, (name, local, tmo) in enumerate(plan, 1):
        res, wall = pull(fd, con, name, local, tmo)
        size = files[name][0]
        r = dict(i=i, name=name, local=local, result=res, wall_s=round(wall, 2), size=size,
                 kBps=round(size / wall / 1000, 2) if res == "complete" else None,
                 load="load" if i > 20 else "idle")
        runs.append(r)
        print(json.dumps(r), flush=True)
        time.sleep(1)
    time.sleep(12)                        # one more TSTATS/LOADSTAT from the N6
    proc.kill()
    sp.run([MPR, "connect", n6, "exec", "import bm; print('TSTATS_END', bm.tftp_stats()); print('STATS_END', bm.stats())"],
           stdout=open(n6log, "a"), stderr=sp.STDOUT)
    err = sd_check(fd, runs, files)
    os.close(fd)
    con.close()
    n6t = open(n6log).read()
    print("\n".join(l for l in n6t.splitlines() if l.startswith(("LOAD", "TSTATS", "STATS", "LOG TFTP_ABORT"))))
    small = [r for r in runs if r["name"] == "rand130k.bin"]
    ok_small = [r for r in small if r["result"] == "complete" and r.get("sha_ok")]
    rates = [r["kBps"] for r in ok_small]
    mean = sum(rates) / len(rates) if rates else 0
    by = {}
    for r in ok_small:
        by.setdefault(r["load"], []).append(r["kBps"])
    big = runs[-1]
    checks = [
        ("sd_check %s" % (err or "ok"), err is None),
        ("130k pulls sha-ok %d/%d" % (len(ok_small), len(small)), len(ok_small) == len(small)),
        ("1m pull %s sha_ok=%s %s kB/s" % (big["result"], big.get("sha_ok"), big["kBps"]),
         big["result"] == "complete" and bool(big.get("sha_ok"))),
        ("mean 130k rate %.2f kB/s >= 6.0 (idle %s, load %s)" % (
            mean, "%.2f" % (sum(by["idle"]) / len(by["idle"])) if by.get("idle") else "-",
            "%.2f" % (sum(by["load"]) / len(by["load"])) if by.get("load") else "-"), mean >= 6.0),
    ]
    for name, ok in checks:
        print("CHECK", "PASS" if ok else "FAIL", name)
    v = all(ok for _, ok in checks)
    print("VERDICT", "PASS" if v else "FAIL", "logs", n6log)
    json.dump(dict(tag=tag, verdict=v, checks={a: b for a, b in checks}, runs=runs),
              open(os.path.join(OUT, "p2_%s.json" % tag), "w"), indent=1)


main()
