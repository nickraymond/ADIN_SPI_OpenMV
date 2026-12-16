# n6_demo_main.py -- copy to the N6 as /flash/main.py: a camera the Spotter can
# pull photos from, with no Pi or laptop. From power-up the N6 is a BM node and
# serves, over Sofar's udp/<node_id> TFTP tunnel (Spotter v2.16.11):
#   tftp be9c000000000016 snap.jpg demo1.jpg     fresh 640x480 photo, q60
#   tftp be9c000000000016 max.jpg  demo2.jpg     fresh 2592x1944 photo, q90
# (Spotter console; the last word is the file name on the Spotter's SD card.)
# Every request takes a new photo. Its size and sha256 go to the Spotter's SD
# in /bm/be9c000000000016/NNNN_n6_test.log, next to a heartbeat line every 10 s.
#
# Needs on /flash: uart_codec.py, s10_peer.py, n6_bm_node.py, n6_tftp.py.
# Escape hatch: /flash/NO_BM. Crash -> /flash/bm_crash.txt, node stops.
# Before this, /flash/main.py was n6_bm_main.py; kept as /flash/main_bm_log.py.

import os

PHOTOS = {"snap.jpg": ("VGA", 60), "max.jpg": ("WQXGA2", 90)}


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


class Camera:
    def __init__(self):
        import csi
        self.csi, self.cam, self.size = csi, csi.CSI(), None
        self.announce = []
        self.n = 0
        self._mode("VGA")

    def _mode(self, size):
        if size != self.size:
            self.cam.reset()
            self.cam.pixformat(self.csi.RGB565)
            self.cam.framesize(getattr(self.csi, size))
            self.size = size
        # Let exposure settle, and drop the frames that were buffered since the
        # last photo. Keep it short: the Spotter asks again after about 1 s.
        for _ in range(10):
            self.cam.snapshot()

    def capture(self, name):
        import binascii, gc, hashlib
        size, q = PHOTOS[name]
        gc.collect()
        self._mode(size)
        jpg = bytes(self.cam.snapshot().to_jpeg(quality=q).bytearray())
        self.n += 1
        line = "FILE %s #%d size=%d sha256=%s %dx%d q%d" % (
            name, self.n, len(jpg), binascii.hexlify(hashlib.sha256(jpg).digest()).decode(),
            self.cam.width(), self.cam.height(), q)
        self.announce.append(line)
        print(line)
        return jpg

    def on_log(self, node, t):
        return self.announce.pop(0) if self.announce else None


if _exists("/flash/NO_BM"):
    print("main.py: /flash/NO_BM present - BM node not started")
else:
    try:
        import n6_bm_node
        import n6_tftp
        cam = Camera()
        files = n6_tftp.MemFiles({k: (lambda k=k: cam.capture(k)) for k in PHOTOS})
        n6_bm_node.main(run_s=0, log_every_s=10, files=files, on_log=cam.on_log)
    except KeyboardInterrupt:
        print("main.py: stopped by user")
    except Exception as e:
        import sys
        with open("/flash/bm_crash.txt", "w") as f:
            sys.print_exception(e, f)
        sys.print_exception(e)
