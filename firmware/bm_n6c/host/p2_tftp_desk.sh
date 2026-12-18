#!/bin/bash
# p2_tftp_desk.sh SIZE [DROP_PCT] [RUN_S] -- P2 desk test: two bm_n6c desk
# nodes on one pty link. A serves rand.bin (SIZE bytes of a known pattern)
# over the udp/<node> tunnel; B pulls it with the test client (the Spotter's
# part) and checks every byte. DROP_PCT drops that share of the tunnel
# packets B receives, so A's resend timer is exercised.
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$HERE/build/host/bm_n6c_host"
SIZE="$1"; DROP="${2:-0}"; RUN="${3:-40}"
A=0xbe9c00000000c0a1; B=0xbe9c00000000c0b2
T=$(mktemp -d)
"$BIN" --node-id $A --pty "$T/link" --run-s "$RUN" --tftp-serve "$SIZE" > "$T/a.log" 2>&1 &
PA=$!
for i in $(seq 1 50); do [ -e "$T/link" ] && break; sleep 0.1; done
"$BIN" --node-id $B --tty "$T/link" --run-s "$((RUN - 1))" --tftp-get $A \
    --tftp-bytes "$SIZE" --drop-pct "$DROP" > "$T/b.log" 2>&1
wait $PA
grep -E "TFTP_GET|TFTP (final)|NEIGHBOR_UP" "$T/b.log"
grep -E "TFTP_(OPEN|DONE|ABORT|NOTFOUND)|TFTP (final)" "$T/a.log"
if grep -q "TFTP_GET_RESULT PASS" "$T/b.log" && grep -q "TFTP_DONE" "$T/a.log"; then
    echo "VERDICT PASS size=$SIZE drop=$DROP"; rm -rf "$T"
else
    echo "VERDICT FAIL size=$SIZE drop=$DROP logs $T"; exit 1
fi
