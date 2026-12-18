#!/usr/bin/env python3
"""pi_n6c_demo.py [--install] -- run Nick's morning demo end to end from the
Spotter console, the way he will: `bm pub n6/cmd photo|clip`, wait for the
N6's "done" line, pull the file with the `tftp` command it prints, then check
the Spotter SD copy byte for byte. Stdlib + ~/mpv/bin/mpremote only.

--install  copies n6/demo/main.py to the N6 as /sdcard/main.py (the old one
           is kept once as /sdcard/main_mpy_demo.py), checks it by sha256 ON
           the board, and resets the N6 so the demo boots.
Logs ~/bm_bench/n6c/demo_<tag>_spotter.log ; prints CHECK / VERDICT lines."""
import glob, hashlib, json, os, re, select, subprocess as sp, sys, termios, time
HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.join(HERE, "..", "demo", "main.py")
SPOT = "/dev/serial/by-id/usb-Sofar_Ocean_Technologies_Spotter_SPOT-31593C-if00"
MPR = os.path.expanduser("~/mpv/bin/mpremote")
OUT = os.path.expanduser("~/bm_bench/n6c")
MNT = "/mnt/spotsd"
NODE = "be9c000000000016"


def open_port(p):
    fd = os.open(p, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


class Console:
    def __init__(self, path, log):
        self.fd, self.log, self.buf = open_port(path), open(log, "wb"), b""

    def send(self, line):
        self.pump(0.2)
        os.write(self.fd, (line + "\r\n").encode())
        print(">>", line, flush=True)

    def pump(self, t):
        end = time.time() + t
        while time.time() < end:
            if select.select([self.fd], [], [], 0.2)[0]:
                d = os.read(self.fd, 4096)
                self.log.write(d)
                self.log.flush()
                self.buf += d

    def wait(self, pattern, timeout, fail=None):
        """-> regex match on new console text, or None on timeout/fail."""
        start = len(self.buf)
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.5)
            text = self.buf[start:].decode("latin-1")
            m = re.search(pattern, text)
            if m:
                return m
            if fail and re.search(fail, text):
                return None
        return None


def install(n6):
    src = open(DEMO, "rb").read()
    want = hashlib.sha256(src).hexdigest()
    keep = ("import os\ntry:\n os.stat('/sdcard/main_mpy_demo.py')\nexcept OSError:\n"
            " open('/sdcard/main_mpy_demo.py','wb').write(open('/sdcard/main.py','rb').read())\n"
            " print('kept old main as main_mpy_demo.py')\n")
    sp.run([MPR, "connect", n6, "exec", keep], check=True)
    sp.run([MPR, "connect", n6, "cp", DEMO, ":/sdcard/main.py"], check=True)
    r = sp.run([MPR, "connect", n6, "exec",
                "import hashlib, binascii; print(binascii.hexlify(hashlib.sha256("
                "open('/sdcard/main.py','rb').read()).digest()).decode())"],
               capture_output=True, text=True)
    got = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    print("INSTALL sha256 want %s got %s" % (want, got))
    if got != want:
        sys.exit("FAIL: /sdcard/main.py on the N6 does not match the demo")
    sp.run([MPR, "connect", n6, "reset"])


def sd_check(con, pulled):
    con.send("sd usb")
    for _ in range(40):
        r = sp.run("sudo blkid -s LABEL -o value /dev/sda1", shell=True, capture_output=True, text=True)
        if r.stdout.strip() == "SPOT-31593C":
            break
        time.sleep(1)
    else:
        return {"error": "SD not visible"}
    sp.run(["sudo", "mkdir", "-p", MNT], check=True)
    sp.run(["sudo", "mount", "-t", "vfat", "-o", "ro", "/dev/sda1", MNT], check=True)
    res = {}
    try:
        for name, (size, sha16) in pulled.items():
            hits = sorted(glob.glob(os.path.join(MNT, name)))
            res[name] = False
            for f in hits[-1:]:
                d = open(f, "rb").read()
                print("SDFILE", f[len(MNT) + 1:], len(d), hashlib.sha256(d).hexdigest()[:16])
                res[name] = len(d) == size and hashlib.sha256(d).hexdigest()[:16] == sha16
        node_dir = os.path.join(MNT, "bm", NODE)
        for f in sorted(glob.glob(os.path.join(node_dir, "*media.log")))[-1:]:
            print("MEDIA_LOG", f[len(MNT) + 1:])
            print(open(f, "rb").read()[-600:].decode("latin-1"))
        print("NODE_DIR", sorted(os.listdir(node_dir))[-12:] if os.path.isdir(node_dir) else "missing")
    finally:
        sp.run(["sudo", "umount", MNT])
        con.send("reset")
    return res


def main():
    os.makedirs(OUT, exist_ok=True)
    n6 = (glob.glob("/dev/serial/by-id/usb-MicroPython_Pyboard*") or [None])[0]
    if not n6:
        sys.exit("FAIL: N6 not on USB")
    for p in (n6, SPOT):
        if sp.run(["fuser", p], capture_output=True).returncode == 0:
            sys.exit("FAIL: %s is held by another process (one owner per port)" % p)
    tag = time.strftime("%m%d%H%M%S")
    con = Console(SPOT, os.path.join(OUT, "demo_%s_spotter.log" % tag))
    checks = []
    if "--install" in sys.argv:
        install(n6)
    up = con.wait(r"n6: C node up", 90)
    checks.append(("N6 announced itself on the Spotter console", bool(up)))
    clock = con.wait(r"n6: clock set from Spotter: ([^\r\n]+)", 5)
    pulled = {}      # file on the SD (relative) -> (size, sha16)
    for cmd, push_s in (("photo", 420), ("clip", 1200)):
        t0 = time.time()
        con.send("bm pub n6/cmd %s 1 1" % cmd)
        m = con.wait(r"n6: saved (\S+) (\d+) B sha256 (\w+) to Spotter SD (\S+) in (\d+) s \(([\d.]+) kB/s\)",
                     push_s, fail=r"n6: (\w+ FAILED|WARNING)[^\r\n]*")
        checks.append(("%s recorded + pushed by the N6 (%s)" % (
            cmd, "%.0f s total, push %s s at %s kB/s" % (time.time() - t0, m.group(5), m.group(6)) if m else "no saved line"),
            bool(m)))
        if not m:
            continue
        name, size, sha16 = m.group(1), int(m.group(2)), m.group(3)
        pulled["bm/%s/*_%s" % (NODE, name)] = (size, sha16)
        if cmd == "photo":       # info: can the Spotter's tftp write into a folder?
            t1 = time.time()
            con.send("tftp %s %s bm/%s/t_%s" % (NODE, name, NODE, name))
            ok = con.wait(r"Tftp complete", 600, fail=r"No more retries|Got TFTP error|Error opening file")
            print("INFO tftp into folder bm/%s/: %s in %.0f s" % (NODE, "complete" if ok else "FAILED", time.time() - t1))
            if ok:
                pulled["bm/%s/t_%s" % (NODE, name)] = (size, sha16)
    con.send("bm pub n6/cmd status 1 1")
    st = con.wait(r"n6: status [^\r\n]+", 15)
    print("STATUS", st.group(0) if st else None)
    print("CLOCK", clock.group(1) if clock else "no 'clock set' line seen in this run")
    res = sd_check(con, pulled) if pulled else {"error": "nothing pulled"}
    for name, ok in res.items():
        checks.append(("Spotter SD copy of %s byte-identical" % name, ok is True))
    for name, ok in checks:
        print("CHECK", "PASS" if ok else "FAIL", name)
    v = all(ok for _, ok in checks)
    print("VERDICT", "PASS" if v else "FAIL", "log", con.log.name)
    json.dump(dict(tag=tag, verdict=v, checks=checks), open(os.path.join(OUT, "demo_%s.json" % tag), "w"))


main()
