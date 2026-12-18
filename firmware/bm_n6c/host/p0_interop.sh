#!/usr/bin/env bash
# p0_interop.sh -- Phase 0 gate: the bm_coop node (bm_n6c_host) and a real
# bm_sbc node (bm_sbc_multinode, upstream 49bb06c) on the two ends of a pty,
# uart_l2 framing, as the N6 and the mote's native_serial_bridge are.
#
#   host/p0_interop.sh [bm_sbc_multinode] [run_s] [pubs] [pub_ms]
#
# Verdict = every check line PASS; the script exits non-zero otherwise.
# Logs and the C node's pcap stay in $W for inspection.
set -uo pipefail
cd "$(dirname "$0")/.."
SBC=$(realpath "${1:-deps/bm_sbc/build/all/bm_sbc_multinode}")
RUN_S=${2:-25}
PUBS=${3:-300}
PUB_MS=${4:-20}
W=${W:-/tmp/bm_n6c_p0}
C_ID=be9c00000000c001
S_ID=0000000000000b02
rm -rf "$W"; mkdir -p "$W/sock" "$W/logs"
[ -x build/host/bm_n6c_host ] || { echo "build first: make -f Makefile.host"; exit 2; }
[ -x "$SBC" ] || { echo "no bm_sbc binary at $SBC"; exit 2; }

./build/host/bm_n6c_host --node-id 0x$C_ID --pty "$W/n6c.pty" \
    --run-s "$RUN_S" --pcap "$W/n6c.pcap" --pubs "$PUBS" --pub-ms "$PUB_MS" \
    >"$W/n6c.log" 2>&1 &
CPID=$!
sleep 1
( cd "$W" && timeout $((RUN_S - 2)) env BM_SBC_LOG_STDOUT=1 BM_SBC_LOG_LEVEL=debug \
    "$SBC" --node-id 0x$S_ID --socket-dir "$W/sock" \
    --log-dir "$W/logs" --uart "$W/n6c.pty" >"$W/sbc.log" 2>&1 )
wait $CPID; CRC=$?

FAIL=0
check() {  # desc file pattern
    if grep -qE "$3" "$2"; then echo "PASS  $1"; else echo "FAIL  $1  ($3 not in $(basename "$2"))"; FAIL=1; fi
}
check "C node exited cleanly (rc=$CRC)"        /dev/stdin "rc=0" <<<"rc=$CRC"
check "C node saw bm_sbc as neighbor"           "$W/n6c.log" "NEIGHBOR_UP node=$S_ID"
check "bm_sbc saw C node as neighbor"           "$W/sbc.log" "NEIGHBOR_UP node=$C_ID"
check "C ping answered by bm_sbc"               "$W/n6c.log" "bytes from $S_ID bcmp_seq="
check "bm_sbc ping answered by C"               "$W/sbc.log" "bytes from $C_ID bcmp_seq="
check "C received bm_sbc pub"                   "$W/n6c.log" "PUBSUB_RX from=$S_ID topic=bm_sbc/test.*hello_from_multinode"
check "bm_sbc received C pub"                   "$W/sbc.log" "PUBSUB_RX from=$C_ID topic=bm_sbc/test data=hello_from_n6c"
check "neighbor table reply from bm_sbc"        "$W/n6c.log" "NEIGHBOR_TABLE_REPLY from=$S_ID"
check "sys_info service reply from bm_sbc"      "$W/n6c.log" "SYS_INFO_REPLY .*node=$S_ID app=multinode"
check "topology walk completed"                 "$W/n6c.log" "TOPOLOGY nodes=2"
check "no uart_l2 bad frames / overruns / drops" "$W/n6c.log" "STATS final.*bad=0 ovr=0 .*tx_drop=0"

got=$(grep -c "PUBSUB_RX from=$C_ID topic=bm_sbc/test data=seq=" "$W/sbc.log")
echo "INFO  stress pubs: sent $PUBS at ${PUB_MS} ms, bm_sbc received $got"
if [ "$got" -eq "$PUBS" ]; then echo "PASS  stress pubs all delivered"; else echo "FAIL  stress pubs lost $((PUBS - got))"; FAIL=1; fi
grep -E "STATS final|STACK" "$W/n6c.log" | tail -7 | sed 's/^/INFO  /'
echo "logs: $W"
[ $FAIL -eq 0 ] && echo "VERDICT PASS" || echo "VERDICT FAIL"
exit $FAIL
