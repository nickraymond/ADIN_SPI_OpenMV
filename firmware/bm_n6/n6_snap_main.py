# n6_snap_main.py -- Phase 3 step 3: copy to the N6 as /flash/main.py.
# The N6 boots as a BM node (port 1 = UART3 to the mote/Spotter, port 2 =
# UART4 to a test client such as nereus001) and serves a FRESH camera JPEG
# as "snap.jpg" over TFTP on BM UDP 69. Each RRQ for snap.jpg takes a new
# picture; its size and sha256 go to the Spotter's SD (n6_test.log) so the
# fetched copy can be checked against it.
#
# UART4: P2 = TX, P3 = RX (3.3 V, not 5 V tolerant; OpenMV N6 quickref).
# Needs on /flash: uart_codec.py, s10_peer.py, n6_bm_node.py, n6_tftp.py.
# Escape hatch: /flash/NO_BM. Crash -> /flash/bm_crash.txt, node stops.

import os
import gc

QUALITY = 60
FRAMESIZE = "VGA"


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


class Camera:
    def __init__(self):
        import csi
        self.csi = csi
        self.cam = csi.CSI()
        self.cam.reset()
        self.cam.pixformat(csi.RGB565)
        self.cam.framesize(getattr(csi, FRAMESIZE))
        for _ in range(8):            # let AE/AWB settle (S31: early frames are black)
            self.cam.snapshot()
        self.announce = None
        self.n = 0

    def capture(self):
        gc.collect()
        jpg = bytes(self.cam.snapshot().to_jpeg(quality=QUALITY))
        self.n += 1
        try:
            import hashlib, binascii
            h = binascii.hexlify(hashlib.sha256(jpg).digest()).decode()
        except Exception:
            h = "unavailable"
        self.announce = "snap #%d snap.jpg size=%d sha256=%s %s q=%d" % (
            self.n, len(jpg), h, FRAMESIZE, QUALITY)
        print("CAPTURE " + self.announce)
        return jpg


def _on_log(cam):
    def f(node, t):
        a, cam.announce = cam.announce, None
        return a
    return f


if _exists("/flash/NO_BM"):
    print("main.py: /flash/NO_BM present - BM node not started")
else:
    try:
        import n6_bm_node
        import n6_tftp
        cam = Camera()
        files = n6_tftp.MemFiles({"snap.jpg": cam.capture})
        n6_bm_node.main(run_s=0, log_every_s=30, uart_ids=(3, 4), files=files,
                        on_log=_on_log(cam))
    except KeyboardInterrupt:
        print("main.py: stopped by user")
    except Exception as e:
        import sys
        with open("/flash/bm_crash.txt", "w") as f:
            sys.print_exception(e, f)
        sys.print_exception(e)
