#!/usr/bin/env python3
"""pi_tftp_bench.py -- drive N6 -> Spotter TFTP tests from the Pi (stdlib only).

  pi_tftp_bench.py stills            max.jpg x1, snap.jpg x3, fix.jpg x20
  pi_tftp_bench.py clip BYTES        one clip.mjpeg of about BYTES
Wall time = `tftp` command sent -> "Tftp complete" on the Spotter console.
Appends one JSON line per pull to ~/bm_bench/tftp_runs.jsonl."""
import json, os, re, select, subprocess, sys, termios, time
HERE = os.path.dirname(os.path.abspath(__file__))
BY = "/dev/serial/by-id/"
SPOT = BY + "usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
N6 = BY + "usb-MicroPython_Pyboard_Virtual_Comm_Port_in_FS_Mode_020023000450433547373200-if00"
MPR = os.path.expanduser("~/mpv/bin/mpremote")
OUT = os.path.expanduser("~/bm_bench")
NODE = "be9c000000000016"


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
        con.write(d); con.flush()
        buf = buf[-400:] + d
        if b"Tftp complete" in buf:
            res = "complete"; break
        if b"No more retries" in buf or b"Got TFTP error" in buf or b"Error opening file" in buf:
            res = "FAILED"; break
    return res, time.time() - t0


def main():
    mode = sys.argv[1]
    size = int(sys.argv[2]) if mode == "clip" else 0
    tag = time.strftime("%m%d%H%M%S")
    if mode == "clip":
        plan = [("clip.mjpeg", "clip_%s.mjpeg" % tag[4:], size / 3000 + 300)]
        run_s = int(plan[0][2]) + 60
    else:
        plan = ([("max.jpg", "max_%s.jpg" % tag[4:], 900)] +
                [("snap.jpg", "snap%d_%s.jpg" % (i, tag[4:]), 120) for i in range(1, 4)] +
                [("fix.jpg", "fix%02d_%s.jpg" % (i, tag[4:]), 200) for i in range(1, 21)])
        run_s = 3000
    src = open(os.path.join(HERE, "n6_tftp_bench.py")).read()
    src = src.replace('MODE = "stills"', 'MODE = "%s"' % mode).replace("RUN_S = 600", "RUN_S = %d" % run_s)
    if size:
        src = src.replace("CLIP_BYTES = 3000000", "CLIP_BYTES = %d" % size)
    tmp = "/tmp/n6_bench_%s.py" % tag
    open(tmp, "w").write(src)
    n6log = os.path.join(OUT, "bench_%s_%s_n6.log" % (mode, tag))
    n6 = subprocess.Popen([MPR, "connect", N6, "run", tmp], stdout=open(n6log, "w"), stderr=subprocess.STDOUT)
    for _ in range(120):
        t = open(n6log).read()
        if "NEIGHBOR_UP" in t or n6.poll() is not None:
            break
        time.sleep(1)
    print(re.sub(r"(?m)^t=.*\n", "", open(n6log).read()), flush=True)
    if n6.poll() is not None:
        sys.exit("N6 script ended early")
    fd = open_port(SPOT)
    con = open(os.path.join(OUT, "bench_%s_%s_spotter.log" % (mode, tag)), "wb")
    for name, local, tmo in plan:
        before = open(n6log).read().count("TFTP_")
        res, wall = pull(fd, con, name, local, tmo)
        for _ in range(20):
            lines = open(n6log).read().splitlines()
            ends = [x for x in lines if x.startswith("TFTP_")]
            if len(ends) > before: break
            time.sleep(0.5)
        fl = [x for x in lines if x.startswith("FILE " + name)]
        m = re.search(r"size=(\d+) sha256=(\w+) (.*)", fl[-1]) if fl else None
        r = dict(t=time.strftime("%FT%TZ", time.gmtime()), name=name, local=local, result=res, wall_s=round(wall, 2),
                 size=int(m[1]) if m else None, sha256=m[2] if m else None, content=m[3] if m else None,
                 kBps=round(int(m[1]) / wall / 1000, 2) if m and res == "complete" else None, n6=ends[-1] if len(ends) > before else None)
        open(os.path.join(OUT, "tftp_runs.jsonl"), "a").write(json.dumps(r) + "\n")
        print(json.dumps({k: r[k] for k in ("local", "result", "size", "wall_s", "kBps", "n6")}), flush=True)
        time.sleep(1)
    os.close(fd)
    n6.terminate(); n6.wait()
    subprocess.run([MPR, "connect", N6, "reset"])       # main.py runs again
    print("BENCH END", flush=True)


main()
