#!/usr/bin/env bash
# build_fw.sh -- OPENMV_N6 firmware (PR #3247 H.264 tree) + the `bm` module.
#
#   n6/build_fw.sh <openmv-tree> <cross-prefix>
#
# 1. builds the sealed stack blob (Makefile.n6)
# 2. drops py_bm.c + bmn_api.h into <tree>/modules (OpenMV compiles
#    modules/*.c into libmicropython.a) and the blob into the micropython
#    build dir, which common/micropy.mk archives with every other .o and
#    links --whole-archive. No OpenMV source or makefile is edited.
# 3. builds the firmware, then VERIFIES the artifact: bm module + blob API
#    in the ELF, H.264 still in, sizes. Prints MANIFEST lines.
#
# Toolchain note: OpenMV wants GCC >= 14.3 (SDK 1.7.3). The cloud build uses
# xPack GCC 15.2.1, which ICEs on one CMSIS-DSP file (arm_atan2_q31, RTL
# if-conversion); the SDK gcc/bin wrapper adds -fno-if-conversion for that
# one translation unit only. See README.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TREE="$(cd "$1" && pwd)"
CROSS="$2"
TARGET=OPENMV_N6

make -C "$HERE" -s -f Makefile.n6 -j8 CROSS="$CROSS"
BLOB="$HERE/build/n6/bm_n6c_stack.o"
[ -s "$BLOB" ] || { echo "FAIL: no blob"; exit 1; }
want=$(sort "$HERE/n6/stack_api.txt" | tr '\n' ' ')
got=$(cat "$HERE/build/n6/bm_n6c_stack.exports.txt" | tr '\n' ' ')
[ "$want" = "$got" ] || { echo "FAIL: blob exports '$got' != '$want'"; exit 1; }

cp "$HERE/n6/py_bm.c" "$TREE/modules/py_bm.c"
cp "$HERE/n6/bmn_api.h" "$TREE/modules/bmn_api.h"
MPYB="$TREE/build/$TARGET/lib/micropython"
mkdir -p "$MPYB/bm_n6c"
cp "$BLOB" "$MPYB/bm_n6c/bm_n6c_stack.o"

# Place the blob's zero-init state in DRAM: insert n6/openmv_ld_bm.txt into
# common/common.ld.S just before the streaming-buffer block (idempotent).
LDS="$TREE/common/common.ld.S"
if ! grep -q "_bm_n6c_bss_start" "$LDS"; then
    python3 - "$LDS" "$HERE/n6/openmv_ld_bm.txt" <<'PY'
import sys
p, ins = sys.argv[1], open(sys.argv[2]).read()
s = open(p).read()
anchor = "/* Streaming buffer memory */"
assert s.count(anchor) == 1, "anchor not found once in " + p
open(p, "w").write(s.replace(anchor, ins + "\n" + anchor))
PY
fi
grep -q "_bm_n6c_bss_start" "$LDS" || { echo "FAIL: ld patch"; exit 1; }

rm -f "$MPYB/frozen_content.c" "$MPYB/frozen_content.o"   # stale frozen qstrs clash with new module qstrs
cd "$TREE"
set +e
make -j8 TARGET=$TARGET OMV_SIGN_BOOT=0 firmware > /tmp/bm_n6c_fw_build.log 2>&1
rc=$?
set -e
if [ $rc -ne 0 ]; then
    grep -E " error|Error [0-9]|undefined reference" /tmp/bm_n6c_fw_build.log | head -20
    echo "FAIL: firmware build rc=$rc (log /tmp/bm_n6c_fw_build.log)"
    exit 1
fi
ELF="$TREE/build/$TARGET/bin/firmware.elf"
BIN="$TREE/build/$TARGET/bin/firmware.bin"
NM="${CROSS}nm"
miss=0
# One nm pass into a file: grep -q on a live pipe can SIGPIPE nm under
# pipefail and report a present symbol as missing.
"$NM" "$ELF" | awk '{print $3}' > /tmp/bm_n6c_fw_syms.txt
for s in bmn_init bmn_poll bmn_get_stats bm_module _bm_n6c_bss_start; do
    grep -qx "$s" /tmp/bm_n6c_fw_syms.txt || { echo "FAIL: $s not in ELF"; miss=1; }
done
h264=$(strings "$BIN" | grep -c H264Encoder || true)
[ "$h264" -gt 0 ] || { echo "FAIL: H264Encoder not in image"; miss=1; }
[ $miss -eq 0 ] || exit 1
echo "MANIFEST tree=$(git -C "$TREE" describe --always --dirty) head=$(git -C "$TREE" rev-parse --short HEAD)"
echo "MANIFEST bm_n6c=$(git -C "$HERE" rev-parse --short HEAD)$(git -C "$HERE" diff --quiet -- . || echo -dirty)"
echo "MANIFEST gcc=$(${CROSS}gcc -dumpversion)"
echo "MANIFEST firmware.bin $(stat -c %s "$BIN") B sha256 $(sha256sum "$BIN" | cut -c1-16)"
echo "MANIFEST H264Encoder strings: $h264 ; bm module + blob API: linked"
echo "OK"
