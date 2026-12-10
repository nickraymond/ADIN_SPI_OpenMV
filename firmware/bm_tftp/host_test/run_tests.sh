#!/usr/bin/env bash
# Build + run the bm_tftp host tests. Prints a VERDICT line; exit code = result.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
out="$(mktemp -d)"
cc -std=c11 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -O1 -g \
  -fsanitize=address,undefined \
  -o "$out/test_tftp" "$here/test_tftp.c" "$here/../tftp.c" || { echo "VERDICT: BUILD FAIL"; exit 1; }
"$out/test_tftp"
