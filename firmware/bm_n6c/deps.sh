#!/usr/bin/env bash
# deps.sh -- fetch the pinned upstreams into deps/ (git-ignored).
#   bm_core @ c77daa8  (upstream main 2026-12-16; has UART timeout/retry
#                       fixes #156/#159 that the AE3 pin d4ecc38 lacks)
#   bm_sbc  @ 49bb06c  (interop partner for the Phase 0 pty test; its
#                       uart_l2 codec is vendored in vendor/uart_l2)
#   lwIP    STABLE-2_2_1_RELEASE (desk only; the N6 build uses OpenMV's
#                       lwIP 2.2.1 at lib/micropython/lib/lwip)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p deps
fetch() {  # dir url rev
    if [ ! -d "deps/$1/.git" ]; then
        git clone -q "$2" "deps/$1"
    fi
    git -C "deps/$1" fetch -q origin "$3" 2>/dev/null || true
    git -C "deps/$1" checkout -q "$3"
    git -C "deps/$1" submodule update -q --init --recursive
    echo "deps/$1 @ $(git -C "deps/$1" rev-parse --short HEAD)"
}
fetch bm_core https://github.com/bristlemouth/bm_core.git c77daa8
fetch bm_sbc https://github.com/bristlemouth/bm_sbc.git 49bb06c
if [ ! -d deps/lwip/.git ]; then
    git clone -q --depth 1 -b STABLE-2_2_1_RELEASE \
        https://github.com/lwip-tcpip/lwip.git deps/lwip
fi
echo "deps/lwip @ $(git -C deps/lwip describe --tags)"
