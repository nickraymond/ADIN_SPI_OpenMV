#!/usr/bin/env python3
"""pi_sd_verify.py RUN_FOLDER [...] -- compare the sha256 of every pulled clip on the Spotter's SD with the N6's own.

Puts the SD on USB (`sd usb`), mounts it read-only, copies the clips to RUN_FOLDER/sd/, unmounts, then RESETS the
Spotter (the only way back from `sd usb`). Run it only when no transfer is going. Writes RUN_FOLDER/verify.json."""
import hashlib, json, os, shutil, subprocess as sp, sys, time
from pi_clip_power import SPOT, open_port
M = "/mnt/spotsd"


def say(cmd, wait=3):
    fd = open_port(SPOT)
    os.write(fd, (cmd + "\r\n").encode()); time.sleep(wait); os.close(fd)


say("sd usb")
for _ in range(40):
    if sp.run("sudo blkid -s LABEL -o value /dev/sda1", shell=True, capture_output=True, text=True).stdout.strip() == "SPOT-31593C":
        break
    time.sleep(1)
else:
    sys.exit("SD not visible; the Spotter may need `reset`")
sp.run(["sudo", "mkdir", "-p", M], check=True)
sp.run(["sudo", "mount", "-t", "vfat", "-o", "ro", "/dev/sda1", M], check=True)
bad = 0
try:
    for root in sys.argv[1:]:
        out = []
        os.makedirs(os.path.join(root, "sd"), exist_ok=True)
        for l in open(os.path.join(root, "runs.jsonl")):
            r = json.loads(l)
            f = os.path.join(M, r.get("local", "?"))
            ok = False
            if os.path.exists(f):
                d = open(f, "rb").read()
                ok = len(d) == r["size"] and hashlib.sha256(d).hexdigest() == r["sha256"]
                r["sd_size"] = len(d)
                shutil.copy(f, os.path.join(root, "sd"))
            r["sha_ok"] = ok
            bad += not ok
            out.append(r)
            print(r.get("local"), r.get("size"), "sha_ok", ok)
        json.dump(out, open(os.path.join(root, "verify.json"), "w"), indent=1)
finally:
    sp.run(["sudo", "umount", M])
    say("reset", 1)
sys.exit(1 if bad else 0)
