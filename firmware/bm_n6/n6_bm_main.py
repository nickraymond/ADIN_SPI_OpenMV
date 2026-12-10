# n6_bm_main.py -- copy to the N6 as /flash/main.py: the N6 is a BM node from
# power-up, no laptop needed. Phase 3 MVP step 2b (Nick 2026-12-10):
# heartbeats + neighbor/ping replies, and every 10 s one line to the
# Spotter's SD card via spotter/fprintf (file /bm/be9c000000000016/NNNN_n6_test.log).
#
# Escape hatch: if /flash/NO_BM exists, main.py does nothing, so the board
# stays easy to reach with mpremote / OpenMV IDE. A crash is written to
# /flash/bm_crash.txt and the node stops (no reboot loop).
#
# Install (from firmware/bm_n6):
#   mpremote connect $N6 cp ../bm_bridge/uart_codec.py :uart_codec.py
#   mpremote connect $N6 cp ../bm_he/s10_peer.py :s10_peer.py
#   mpremote connect $N6 cp n6_bm_node.py :n6_bm_node.py
#   mpremote connect $N6 cp n6_bm_main.py :main.py
# Remove: mpremote connect $N6 rm :main.py   (or create :NO_BM)

import os


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


if _exists("/flash/NO_BM"):
    print("main.py: /flash/NO_BM present - BM node not started")
else:
    try:
        import n6_bm_node
        n6_bm_node.main(run_s=0, log_every_s=10)
    except KeyboardInterrupt:
        print("main.py: stopped by user")
    except Exception as e:
        import sys
        with open("/flash/bm_crash.txt", "w") as f:
            sys.print_exception(e, f)
        sys.print_exception(e)
