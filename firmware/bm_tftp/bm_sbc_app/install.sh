#!/usr/bin/env bash
# install.sh <bm_sbc checkout> - copy the tftp_node app into bm_sbc/apps/.
# Then: cmake -B build/tftp -DAPP=tftp_node && cmake --build build/tftp
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
dst="${1:?usage: install.sh <bm_sbc dir>}/apps/tftp_node"
mkdir -p "$dst"
cp "$here/app_main.cpp" "$here/tftp_core.cpp" "$here/../tftp.c" "$here/../tftp.h" "$dst/"
echo "installed tftp_node into $dst"
