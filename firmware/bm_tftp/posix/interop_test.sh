#!/usr/bin/env bash
# Interop: our server core on real UDP vs curl's stock TFTP client.
# Fetches several sizes over IPv6 loopback and compares sha256. Prints VERDICT.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
work="$(mktemp -d)"
port=6969
host="[::1]"; python3 -c "import socket;socket.socket(socket.AF_INET6)" 2>/dev/null || host=127.0.0.1
cc -std=c11 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -O1 \
  -o "$work/tftp_serve" "$here/tftp_serve.c" "$here/../tftp.c" || { echo "VERDICT: BUILD FAIL"; exit 1; }
mkdir -p "$work/files"
for n in 0 1 512 1024 53000 300000; do
  head -c "$n" /dev/urandom > "$work/files/f$n.bin"
done
"$work/tftp_serve" "$work/files" "$port" 2> "$work/server.log" &
pid=$!
sleep 0.3
fail=0
for n in 0 1 512 1024 53000 300000; do
  rm -f "$work/out.bin"; : > "$work/out.bin"
  curl -s --max-time 20 -o "$work/out.bin" "tftp://$host:$port/f$n.bin"; rc=$?
  a=$(sha256sum < "$work/files/f$n.bin" | cut -c1-16)
  b=$(sha256sum < "$work/out.bin" 2>/dev/null | cut -c1-16)
  if [ "$rc" = 0 ] && [ "$a" = "$b" ]; then echo "  ok   f$n.bin  $a"; else echo "  FAIL f$n.bin curl rc=$rc want $a got $b"; fail=1; fi
done
# Not found must be a TFTP error, not a hang.
curl -s --max-time 10 -o /dev/null "tftp://$host:$port/missing.bin"; rc=$?
if [ "$rc" = 68 ]; then echo "  ok   missing file -> curl rc=$rc (TFTP file not found)"; else echo "  FAIL missing file rc=$rc"; fail=1; fi
kill "$pid" 2>/dev/null
echo "--- server log"; cat "$work/server.log"
echo "VERDICT: $([ $fail = 0 ] && echo PASS || echo FAIL)"
exit $fail
