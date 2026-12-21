# n6c_hdr_probe.py -- run ON THE N6 (mpremote run) in a bus-off gap of the soak.
# Loads the candidate main.py's functions (without starting the BM node), takes
# the live5 photo pair once (std = PS5520 LTM off, hdr = LTM on, same exposure)
# and saves both to /sdcard/n6c/probe_{std,hdr}.jpg with their info lines.
# Usage: mpremote cp n6/demo/main.py :/sdcard/n6c/main_cand.py
#        mpremote run n6/bench/n6c_hdr_probe.py ; mpremote reset
import gc

SRC = "/sdcard/n6c/main_cand.py"
src = open(SRC).read()
g = {"__name__": "probe"}
exec(src[:src.index('if _exists("/flash/NO_BM")')], g)
del src
gc.collect()
g["say"] = print                     # no BM bus here: log to USB only
for kind, jpg, info in g["photo_pair"]():
    p = "/sdcard/n6c/probe_%s.jpg" % kind
    with open(p, "wb") as f:
        f.write(jpg)
    print("PROBE %s %d B %s" % (p, len(jpg), info))
print("PROBE DONE")
