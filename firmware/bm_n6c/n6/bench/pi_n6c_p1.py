#!/usr/bin/env python3
"""pi_n6c_p1.py -- run the P1 gate (n6c_p1.py) on the N6 and watch the
Spotter console at the same time. Stdlib + ~/mpv/bin/mpremote only.
Logs: ~/bm_bench/n6c/p1_<tag>_{n6,spotter}.log ; one JSON line appended to
~/bm_bench/n6c/p1_runs.jsonl ; prints VERDICT lines.
Gate (P1): neighbors seen; every hello reaches the Spotter console;
0 bad frames / overruns / tx drops / heap failures / fatal; bm slot
max gap <= GAP_MS under load; load fps with bm >= 90 % of fps without."""
import glob, json, os, re, select, subprocess, sys, termios, time
HERE = os.path.dirname(os.path.abspath(__file__))
SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
MPR = os.path.expanduser("~/mpv/bin/mpremote")
OUT = os.path.expanduser("~/bm_bench/n6c")
GAP_MS = 100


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
    n6 = (glob.glob("/dev/serial/by-id/usb-MicroPython_Pyboard*") or [None])[0]
    if not n6:
        sys.exit("FAIL: N6 not on USB")
    for p in (n6, SPOT):
        if subprocess.run(["fuser", p], capture_output=True).returncode == 0:
            sys.exit("FAIL: %s is held by another process (one owner per port)" % p)
    tag = time.strftime("%m%d%H%M%S")
    n6log = os.path.join(OUT, "p1_%s_n6.log" % tag)
    splog = os.path.join(OUT, "p1_%s_spotter.log" % tag)
    fd = open_port(SPOT)
    con = open(splog, "wb")
    proc = subprocess.Popen([MPR, "connect", n6, "run", os.path.join(HERE, "n6c_p1.py")],
                            stdout=open(n6log, "w"), stderr=subprocess.STDOUT)
    t0 = time.time()
    while proc.poll() is None and time.time() - t0 < 400:
        if select.select([fd], [], [], 0.5)[0]:
            d = os.read(fd, 4096)
            con.write(d)
            con.flush()
    if proc.poll() is None:
        proc.kill()
    end = time.time() + 5                     # late console lines
    while time.time() < end:
        if select.select([fd], [], [], 0.5)[0]:
            con.write(os.read(fd, 4096))
    con.close()
    os.close(fd)
    n6t = open(n6log).read()
    spt = open(splog, "rb").read().decode("latin-1")
    print(n6t)
    hellos = re.findall(r"^HELLO \d+ (n6c-p1 \S+ #\d+)", n6t, re.M)
    got = [h for h in hellos if h in spt]
    st = {}
    for m in re.finditer(r"^STATS (\{.*\})", n6t, re.M):
        s = json.loads(m.group(1))
        st[s["tag"]] = s
    ph = {m.group(1): (float(m.group(2)), int(m.group(3)))
          for m in re.finditer(r"^PHASE \d+ (\S+) end frames \d+ ms \d+ fps ([\d.]+) frame_max_ms (\d+)", n6t, re.M)}
    b, c = st.get("B_idle", {}), st.get("C_load", {})
    fa = ph.get("A_load_no_bm", (0, 0))[0]
    fc = ph.get("C_load_with_bm", (0, 0))[0]
    checks = [
        ("finished", "DONE" in n6t),
        ("neighbors", bool(b.get("neighbors"))),
        ("hellos_on_spotter %d/%d" % (len(got), len(hellos)), bool(hellos) and len(got) == len(hellos)),
        ("link_clean", bool(c) and all(c.get(k, 1) == 0 for k in
                                       ("rx_bad_frames", "rx_overruns", "tx_dropped", "heap_failures", "fatal", "nonblock_fails"))),
        ("gap_load %s<=%d" % (c.get("max_gap_ms"), GAP_MS), bool(c) and c.get("max_gap_ms", 1e9) <= GAP_MS),
        ("fps %.2f vs %.2f" % (fc, fa), fa > 0 and fc >= 0.9 * fa),
    ]
    for name, ok in checks:
        print("CHECK", "PASS" if ok else "FAIL", name)
    verdict = all(ok for _, ok in checks)
    print("VERDICT", "PASS" if verdict else "FAIL", "logs", n6log, splog)
    rec = {"tag": tag, "verdict": verdict, "checks": {n: o for n, o in checks},
           "fps_no_bm": fa, "fps_bm": fc, "phases": ph, "stats": st,
           "hellos": len(hellos), "hellos_seen": len(got)}
    with open(os.path.join(OUT, "p1_runs.jsonl"), "a") as f:
        f.write(json.dumps(rec) + "\n")


main()
