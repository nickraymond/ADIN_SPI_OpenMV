#!/usr/bin/env bash
# bm_udp_test.sh <bm_sbc_tftp_node binary> - TFTP over bm_sbc's UDP transport
# on 127.0.0.1 (no hardware). Same shape as bm_sbc's udp_multinode_test.sh.
#   t1  2 nodes: client fetches a 53 kB file from the server, sha256 match
#   t2  3-node chain S -- R -- C: fetch crosses a forwarding node
#   t3  missing file: client reports TFTP_FAIL code=1, server stays up
set -uo pipefail
BIN="${1:?usage: bm_udp_test.sh <bm_sbc_tftp_node>}"
W=$(mktemp -d /tmp/bm_tftp_test_XXXXXX); mkdir -p "$W/srv" "$W/logs"
head -c 53000 /dev/urandom >"$W/srv/img.jpg"
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
has() { grep -qF "$3" "$2" && ok "$1" || { bad "$1 ('$3' not in $2)"; }; }
node() { local log=$1; shift
  env BM_SBC_LOG_STDOUT=1 BM_SBC_LOG_LEVEL=info "$@" --log-dir "$W/logs" \
      --transport udp --udp-rate-mbps 0 >"$log" 2>&1 & echo $!; }
wait_for() { for _ in $(seq 1 ${3:-60}); do grep -qE "$2" "$1" && return 0; sleep 0.5; done; return 1; }
stop() { kill "$@" 2>/dev/null; wait "$@" 2>/dev/null; true; }
SHA=$(sha256sum <"$W/srv/img.jpg" | cut -c1-64)

echo "=== t1: 2-node fetch ==="
S=$(node "$W/s1.log" TFTP_ROLE=server TFTP_DIR="$W/srv" "$BIN" --node-id 0x00000000000000a1 \
     --udp-listen 127.0.0.1:24101 --udp-peer 127.0.0.1:24102)
C=$(node "$W/c1.log" TFTP_ROLE=client TFTP_FETCH_NODE=00000000000000a1 TFTP_FETCH_NAME=img.jpg \
     TFTP_OUT="$W/out1.jpg" "$BIN" --node-id 0x00000000000000c1 \
     --udp-listen 127.0.0.1:24102 --udp-peer 127.0.0.1:24101)
wait_for "$W/c1.log" "TFTP_DONE|TFTP_FAIL" 60
has "client done" "$W/c1.log" "TFTP_DONE img.jpg 53000 B"
[[ -f "$W/out1.jpg" && $(sha256sum <"$W/out1.jpg" | cut -c1-64) == "$SHA" ]] && ok "sha256 match" || bad "sha256 mismatch"
wait_for "$W/s1.log" "TFTP_STATS done=1" 10; has "server counted done" "$W/s1.log" "TFTP_STATS done=1 aborted=0"
stop $S $C

echo "=== t2: 3-node chain S -- R -- C ==="
S=$(node "$W/s2.log" TFTP_ROLE=server TFTP_DIR="$W/srv" "$BIN" --node-id 0x00000000000000a2 \
     --udp-listen 127.0.0.1:24201 --udp-peer 127.0.0.1:24202)
R=$(node "$W/r2.log" TFTP_ROLE=none "$BIN" --node-id 0x00000000000000b2 \
     --udp-listen 127.0.0.1:24202 --udp-peer 127.0.0.1:24201 --udp-peer 127.0.0.1:24203)
C=$(node "$W/c2.log" TFTP_ROLE=client TFTP_FETCH_NODE=00000000000000a2 TFTP_FETCH_NAME=img.jpg \
     TFTP_START_S=8 TFTP_OUT="$W/out2.jpg" "$BIN" --node-id 0x00000000000000c2 \
     --udp-listen 127.0.0.1:24203 --udp-peer 127.0.0.1:24299 --udp-peer 127.0.0.1:24202)
# ^ the fork's UDP transport stamps the SENDER's port slot into each datagram
#   and the receiver uses it as its ingress port, so slots must match on both
#   ends of a link: R knows C as slot 2, so C must send to R from slot 2
#   (slot 1 is a dead placeholder). With C on slot 1, R took C's ff03::1
#   frames as arriving from S and flooded them back to C: a broadcast storm
#   (27k frames in 3 s, measured 2026-12-10).
wait_for "$W/c2.log" "TFTP_DONE|TFTP_FAIL" 80
has "client done via relay" "$W/c2.log" "TFTP_DONE img.jpg 53000 B"
[[ -f "$W/out2.jpg" && $(sha256sum <"$W/out2.jpg" | cut -c1-64) == "$SHA" ]] && ok "sha256 match via relay" || bad "sha256 mismatch via relay"
stop $S $R $C

echo "=== t3: missing file ==="
S=$(node "$W/s3.log" TFTP_ROLE=server TFTP_DIR="$W/srv" "$BIN" --node-id 0x00000000000000a3 \
     --udp-listen 127.0.0.1:24301 --udp-peer 127.0.0.1:24302)
C=$(node "$W/c3.log" TFTP_ROLE=client TFTP_FETCH_NODE=00000000000000a3 TFTP_FETCH_NAME=nope.jpg \
     TFTP_OUT="$W/out3.jpg" "$BIN" --node-id 0x00000000000000c3 \
     --udp-listen 127.0.0.1:24302 --udp-peer 127.0.0.1:24301)
wait_for "$W/c3.log" "TFTP_DONE|TFTP_FAIL" 60
has "client reports not found" "$W/c3.log" "TFTP_FAIL nope.jpg code=1"
kill -0 $S 2>/dev/null && ok "server still running" || bad "server died"
stop $S $C

echo "RESULT: $PASS passed, $FAIL failed (logs in $W)"
[[ $FAIL -eq 0 ]]
