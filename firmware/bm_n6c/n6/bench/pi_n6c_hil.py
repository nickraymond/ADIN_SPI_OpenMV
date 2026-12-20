#!/usr/bin/env python3
"""pi_n6c_hil.py [--until HH:MM] -- overnight HIL soak driver (runs on the Pi,
owns the Spotter console only; never touches the N6 port).

The Spotter power-cycles the BM bus (bridge power controller). On every bus-up
the N6 (HIL mode, n6/demo/main.py) resets, runs one cycle with the known
reference media and prints "n6: done <file> ... Copy to Spotter SD: tftp ...".
This script plays the operator: it types each tftp line in order, one at a
time, and records what happened. Morning check: pi_n6c_hil_verify.py.

Logs in ~/bm_bench/n6c/hil/: console.log (raw Spotter console),
events.jsonl (one line per event). Stop: --until (Pi local time) or touch
~/bm_bench/n6c/hil/STOP."""
import json, os, re, select, sys, termios, time

SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
OUT = os.path.expanduser("~/bm_bench/n6c/hil")
DONE = re.compile(rb"n6: done (\S+) (\d+) B sha256 (\w+) in (\d+) ms\. Copy to Spotter SD: (tftp [^\r\n]+)")
N6EVT = re.compile(rb"n6: ((?:hil|live): [^\r\n]+|link [^\r\n]+|C node up[^\r\n]*|clock set[^\r\n]*|[^\r\n]*(?:FAILED|ERROR)[^\r\n]*)")
OK = re.compile(rb"Tftp complete")
BAD = re.compile(rb"No more retries|Got TFTP error|Error opening file")
PULL_TIMEOUT_S = 900


def open_port(p):
    fd = os.open(p, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


def main():
    os.makedirs(OUT, exist_ok=True)
    until = None
    if "--until" in sys.argv:
        hh, mm = map(int, sys.argv[sys.argv.index("--until") + 1].split(":"))
        t = time.localtime()
        until = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, mm, 0, 0, 0, -1))
        if until < time.time():
            until += 86400
    fd = open_port(SPOT)
    con = open(os.path.join(OUT, "console.log"), "ab")
    ev = open(os.path.join(OUT, "events.jsonl"), "a")

    def log(kind, **kw):
        kw.update(t=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), kind=kind)
        ev.write(json.dumps(kw) + "\n")
        ev.flush()
        print(json.dumps(kw), flush=True)

    log("start", until=time.strftime("%H:%M", time.localtime(until)) if until else None)
    queue, active, buf, line = [], None, b"", b""
    while True:
        if until and time.time() > until or os.path.exists(os.path.join(OUT, "STOP")):
            log("stop", queued=len(queue), active=bool(active))
            break
        if select.select([fd], [], [], 0.5)[0]:
            d = os.read(fd, 4096)
            con.write(d)
            con.flush()
            buf += d
            *lines, buf = buf.split(b"\n")
            for ln in lines:
                m = DONE.search(ln)
                if m:
                    item = dict(name=m.group(1).decode(), size=int(m.group(2)),
                                sha16=m.group(3).decode(), cmd=m.group(5).decode().strip())
                    queue.append(item)
                    log("ready", **item)
                    continue
                m = N6EVT.search(ln)
                if m:
                    log("n6", text=m.group(1).decode("latin-1"))
                if active and OK.search(ln):
                    wall = time.time() - active["t0"]
                    log("pulled", name=active["name"], size=active["size"], wall_s=round(wall, 1),
                        kBps=round(active["size"] / wall / 1000, 2))
                    active = None
                elif active and BAD.search(ln):
                    log("pull_failed", name=active["name"], line=ln.decode("latin-1").strip()[-120:])
                    active = None
        if active and time.time() - active["t0"] > PULL_TIMEOUT_S:
            log("pull_timeout", name=active["name"])
            active = None
        if not active and queue:
            active = queue.pop(0)
            active["t0"] = time.time()
            os.write(fd, (active["cmd"] + "\r\n").encode())
            log("pull_start", name=active["name"])
    os.close(fd)


main()
