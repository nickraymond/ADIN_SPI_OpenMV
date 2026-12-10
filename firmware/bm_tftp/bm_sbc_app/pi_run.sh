#!/usr/bin/env bash
# pi_run.sh - Phase 2B on nereus001: build tftp_node, loopback test, then a
# TFTP fetch with the server on the ebox bus (UART -> mote -> Spotter).
#
# Run ON nereus001 from this directory's checkout (any path):
#   ./pi_run.sh            # all steps
#   ./pi_run.sh build      # build + loopback test only
#
# Topology of the hardware step:
#   client be9c..12 --UDP 127.0.0.1--> server be9c..11 --UART ttyAMA0--> mote --> Spotter
# tftp_node sends every TFTP packet to ff03::1 (bm_core L2 drops unicast,
# see ../README.md), so the transfer also floods across the real bus.
# That is the point: prove the bus carries it without errors.
#
# Trust artifacts: the script ends with one VERDICT line. No VERDICT = failed.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
BMSBC="${BMSBC:-$HOME/bm_sbc_s15}"
BIN="$BMSBC/build/tftp/bm_sbc_tftp_node"
UART=/dev/ttyAMA0
SRV_ID=0xbe9c000000000011
CLI_ID=0xbe9c000000000012
W=/tmp/bm_tftp_pi; mkdir -p "$W"
fail() { echo "VERDICT: FAIL - $*"; exit 1; }

echo "=== 1. build ==="
"$HERE/install.sh" "$BMSBC" || fail "install.sh"
(cd "$BMSBC" && cmake -B build/tftp -DAPP=tftp_node >"$W/cmake.log" 2>&1 \
   && cmake --build build/tftp -j4 >>"$W/cmake.log" 2>&1) || { tail -20 "$W/cmake.log"; fail "build (log $W/cmake.log)"; }
[[ -x "$BIN" ]] || fail "binary missing: $BIN"
echo "built $BIN ($(stat -c %s "$BIN") B)"

echo "=== 2. loopback test (no hardware) ==="
"$HERE/bm_udp_test.sh" "$BIN" | tee "$W/loopback.log"
grep -q "RESULT: 7 passed, 0 failed" "$W/loopback.log" || fail "loopback test"
[[ "${1:-}" == build ]] && { echo "VERDICT: PASS (build + loopback only)"; exit 0; }

echo "=== 3. free $UART (one owner per port) ==="
for pid in $(fuser "$UART" 2>/dev/null); do
  cmd=$(tr '\0' ' ' </proc/$pid/cmdline)
  if [[ "$cmd" == *bm_sbc_* ]]; then
    echo "stopping pid $pid: $cmd"; kill "$pid"; sleep 2
  else
    fail "$UART held by non-bm_sbc pid $pid ($cmd) - not touching it"
  fi
done
fuser "$UART" >/dev/null 2>&1 && fail "$UART still busy"

echo "=== 4. server on the ebox bus ==="
mkdir -p "$HOME/tftp_srv" "$HOME/bm_bench/cfg_tftp"
IMG="$HOME/tftp_srv/img.jpg"
src=$(ls -S "$HOME"/*.jpg "$HOME"/*/*.jpg 2>/dev/null | awk '{print}' | while read -r f; do
        s=$(stat -c %s "$f"); [[ $s -ge 20000 && $s -le 200000 ]] && { echo "$f"; break; }; done)
if [[ -n "$src" ]]; then cp "$src" "$IMG"; else head -c 53000 /dev/urandom >"$IMG"; fi
SHA_SRC=$(sha256sum <"$IMG" | cut -c1-64)
echo "test file: ${src:-random} -> $IMG $(stat -c %s "$IMG") B sha256=$SHA_SRC"

cat >"$HOME/bm_bench/ebox_tftp.toml" <<EOF
# ebox_tftp.toml - tftp_node server: UART leg to the ebox (mote bridge) plus a
# localhost UDP leg for the test client. Written by pi_run.sh.
node-id       = "$SRV_ID"
cfg-dir       = "$HOME/bm_bench/cfg_tftp"
transport     = "udp"
udp-listen    = "127.0.0.1:27001"
udp-peers     = ["127.0.0.1:27002"]
udp-rate-mbps = 0
uart-device   = "$UART"
uart-baud     = 115200
pcap          = "$W/srv.pcap"
log-stdout    = true
log-level     = "info"
EOF
rm -f "$W"/srv.log "$W"/cli.log "$W"/fetched.jpg
TFTP_DIR="$HOME/tftp_srv" nohup "$BIN" --init "$HOME/bm_bench/ebox_tftp.toml" \
  --log-dir "$W/srvlogs" >"$W/srv.log" 2>&1 &
SRV=$!
echo "server pid $SRV; waiting 15 s for the bus"
sleep 15
kill -0 $SRV 2>/dev/null || { tail -20 "$W/srv.log"; fail "server exited"; }

echo "=== 5. client fetch ==="
TFTP_ROLE=client TFTP_FETCH_NODE=${SRV_ID#0x} TFTP_FETCH_NAME=img.jpg TFTP_OUT="$W/fetched.jpg" \
  BM_SBC_LOG_STDOUT=1 "$BIN" --node-id $CLI_ID --transport udp --udp-listen 127.0.0.1:27002 \
  --udp-peer 127.0.0.1:27001 --udp-rate-mbps 0 --log-dir "$W/clilogs" >"$W/cli.log" 2>&1 &
CLI=$!
for _ in $(seq 1 120); do grep -qE "TFTP_DONE|TFTP_FAIL" "$W/cli.log" && break; sleep 0.5; done
sleep 2; kill $CLI 2>/dev/null; wait $CLI 2>/dev/null

echo "=== 6. evidence ==="
grep -E "TFTP_DONE|TFTP_FAIL" "$W/cli.log" | cut -c28-
grep -E "TFTP_SERVE|TFTP_STATS" "$W/srv.log" | cut -c28-
UART_ERR=$(grep -ciE "uart_l2.*(error|crc)" "$W/srv.log")
SHA_OUT=$( [[ -f "$W/fetched.jpg" ]] && sha256sum <"$W/fetched.jpg" | cut -c1-64 )
echo "sha256 src=$SHA_SRC"
echo "sha256 out=${SHA_OUT:-<none>}"
echo "uart_l2 error lines in server log: $UART_ERR"
echo "server still running as pid $SRV (log $W/srv.log); stop with: kill $SRV"

grep -q TFTP_DONE "$W/cli.log" || fail "client did not finish"
[[ "$SHA_SRC" == "$SHA_OUT" ]] || fail "sha256 mismatch"
grep -q "TFTP_STATS done=1 aborted=0" "$W/srv.log" || fail "server stats"
[[ $UART_ERR -eq 0 ]] || fail "uart_l2 errors"
echo "VERDICT: PASS - fetch over BM with the server on the ebox bus; now check bm topo + console on the Spotter"
