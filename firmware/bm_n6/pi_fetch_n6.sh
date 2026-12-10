#!/usr/bin/env bash
# pi_fetch_n6.sh - run ON nereus001, wired to the N6's UART4:
#   Pi pin 8 (GPIO14 TX) -> N6 P3 (UART4 RX)
#   Pi pin 10 (GPIO15 RX) <- N6 P2 (UART4 TX)
#   Pi pin 6 GND -> N6 GND
# Uses the tftp_node build from Phase 2B (pi_run.sh). A real bm_core node
# (be9c..12) fetches snap.jpg from the N6 (be9c..16) over TFTP on BM UDP.
# Ends with one VERDICT line.
set -uo pipefail
BIN="${BIN:-$HOME/bm_sbc_s15/build/tftp/bm_sbc_tftp_node}"
UART=/dev/ttyAMA0
W=/tmp/n6_fetch; mkdir -p "$W"; rm -f "$W"/snap.jpg "$W"/cli.log
fail() { echo "VERDICT: FAIL - $*"; exit 1; }
[[ -x "$BIN" ]] || fail "no $BIN (run bm_tftp/bm_sbc_app/pi_run.sh build first)"
for pid in $(fuser "$UART" 2>/dev/null); do
  cmd=$(tr '\0' ' ' </proc/$pid/cmdline)
  [[ "$cmd" == *bm_sbc_* ]] && { echo "stopping $pid: $cmd"; kill "$pid"; sleep 2; } \
    || fail "$UART held by non-bm_sbc pid $pid ($cmd)"
done
TFTP_ROLE=client TFTP_FETCH_NODE=be9c000000000016 TFTP_FETCH_NAME=snap.jpg \
  TFTP_OUT="$W/snap.jpg" TFTP_START_S=12 BM_SBC_LOG_STDOUT=1 \
  "$BIN" --node-id 0xbe9c000000000012 --uart "$UART" --log-dir "$W" >"$W/cli.log" 2>&1 &
CLI=$!
for _ in $(seq 1 120); do grep -qE "TFTP_DONE|TFTP_FAIL" "$W/cli.log" && break; sleep 0.5; done
sleep 1; kill $CLI 2>/dev/null; wait $CLI 2>/dev/null
grep -E "NEIGHBOR_UP|TFTP_|decode error" "$W/cli.log" | cut -c28-
grep -q TFTP_DONE "$W/cli.log" || fail "no TFTP_DONE (log $W/cli.log)"
head -c 2 "$W/snap.jpg" | xxd -p | grep -q ffd8 || fail "not a JPEG (no FFD8)"
tail -c 2 "$W/snap.jpg" | xxd -p | grep -q ffd9 || fail "JPEG truncated (no FFD9)"
echo "fetched $(stat -c %s "$W/snap.jpg") B sha256=$(sha256sum <"$W/snap.jpg" | cut -c1-64)"
echo "VERDICT: PASS - compare sha256 with the 'snap #N' row in the Spotter's n6_test.log"
