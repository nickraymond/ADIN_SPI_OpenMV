#!/usr/bin/env python3
"""pi_clip_power.py KIND [KIND ...] -- on the bench Pi: for each kind, the N6 records a clip in RAM (n6_clip_tftp.py), then the
Spotter pulls it with its `tftp` command, with the INA3221 (log_power.py) logging throughout.

Writes ~/bench_power/<UTC>_clips/<kind>/{power.csv, markers.txt, spotter.log} and runs.jsonl. power_windows.py reads
them: windows record, node_idle (BM node up, no transfer) and transfer. Check the SD copy with pi_sd_verify.py.
Sends only the `tftp` command to the Spotter. Never touches its cellular commands."""
import glob, json, os, re, select, signal, subprocess, sys, termios, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
NODE = "be9c000000000016"
MPR = os.path.expanduser("~/mpv/bin/mpremote")
PY = os.path.expanduser("~/nereus-camera-test-rig/.venv/bin/python")
IDLE_S = 20


def n6():
    p = glob.glob("/dev/serial/by-id/usb-MicroPython_*")
    if len(p) != 1:
        sys.exit("expected one N6, found %s" % p)
    return p[0]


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
    t0 = time.monotonic()
    os.write(fd, ("tftp %s %s %s\r\n" % (NODE, name, local)).encode())
    buf = b""
    while time.monotonic() - t0 < timeout:
        if not select.select([fd], [], [], 0.5)[0]:
            continue
        d = os.read(fd, 4096)
        con.write(d); con.flush()
        buf = buf[-400:] + d
        if b"Tftp complete" in buf:
            return "complete", t0, time.monotonic()
        if b"No more retries" in buf or b"Got TFTP error" in buf or b"Error opening file" in buf:
            return "FAILED", t0, time.monotonic()
    return "TIMEOUT", t0, time.monotonic()


def one(kind, root):
    d = os.path.join(root, kind); os.makedirs(d)
    src = open(os.path.join(HERE, "n6_clip_tftp.py")).read().replace('KIND = "h1080" ', 'KIND = "%s" ' % kind)
    tmp = os.path.join(d, "board.py"); open(tmp, "w").write(src)
    log = subprocess.Popen([PY, os.path.join(HERE, "log_power.py"), "--out", os.path.join(d, "power.csv")],
                           stderr=open(os.path.join(d, "logger.log"), "w"))
    time.sleep(3)
    lines, mk = [], open(os.path.join(d, "markers.txt"), "w", buffering=1)

    def note(s, t=None):
        lines.append(s); mk.write("%.4f %s\n" % (t or time.monotonic(), s))
    proc = subprocess.Popen([MPR, "connect", n6(), "run", tmp], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    threading.Thread(target=lambda: [note(l.rstrip()) for l in proc.stdout], daemon=True).start()
    r = dict(kind=kind, t=time.strftime("%FT%TZ", time.gmtime()), result="NOT_STARTED")
    try:
        t = time.time()
        while not any("NEIGHBOR_UP" in l for l in lines):
            if proc.poll() is not None or time.time() - t > 120:
                raise RuntimeError("N6 not ready: " + " | ".join(lines[-4:]))
            time.sleep(0.5)
        m = re.search(r"FILE (\S+) size=(\d+) sha256=(\w+) (.*)", "\n".join(lines))
        r.update(name=m[1], size=int(m[2]), sha256=m[3], content=m[4],
                 local="%s_%s.%s" % (kind, time.strftime("%H%M%S", time.gmtime()), m[1].split(".")[1]))
        print("recorded", json.dumps(r), flush=True)
        note("#P 0 node_idle"); time.sleep(IDLE_S); note("#R 0 node_idle")
        fd = open_port(SPOT)
        try:
            with open(os.path.join(d, "spotter.log"), "wb") as con:
                res, a, b = pull(fd, con, m[1], r["local"], int(m[2]) / 4000 + 300)
        finally:
            os.close(fd)
        note("#P 0 transfer", a); note("#R 0 transfer", b); note("#P 0 end")
        time.sleep(2)
        end = [l for l in lines if l.startswith("TFTP_")]
        r.update(result=res, wall_s=round(b - a, 2), kBps=round(int(m[2]) / (b - a) / 1000, 2), n6=end[-1] if end else None)
    except Exception as e:
        r["error"] = repr(e)
    finally:
        proc.terminate(); proc.wait()
        log.send_signal(signal.SIGTERM); log.wait()
    open(os.path.join(root, "runs.jsonl"), "a").write(json.dumps(r) + "\n")
    print(json.dumps(r), flush=True)
    print(subprocess.run([sys.executable, os.path.join(HERE, "power_windows.py"), os.path.join(d, "power.csv"),
                          os.path.join(d, "markers.txt"), "--json", os.path.join(d, "windows.json")],
                         capture_output=True, text=True).stdout, flush=True)
    return r["result"] == "complete"


if __name__ == "__main__":
    root = os.path.expanduser("~/bench_power/%s_clips" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    os.makedirs(root)
    print("run folder", root, flush=True)
    ok = [one(k, root) for k in sys.argv[1:]]
    print("CLIPS END %d of %d complete" % (sum(ok), len(ok)), flush=True)
    sys.exit(0 if ok and all(ok) else 1)
