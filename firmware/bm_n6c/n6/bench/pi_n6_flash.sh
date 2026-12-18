#!/bin/bash
# pi_n6_flash.sh FW.bin [TAG] -- flash the N6 FIRMWARE partition (DFU alt 1)
# on the Pi, with a byte-exact backup of what was there first.
#
#   1. refuse if any process holds the N6 port (one owner per port);
#   2. record os.uname() of the running firmware;
#   3. machine.bootloader() -> wait for DFU 37c5:9206;
#   4. read alt 1 back -> ~/bm_bench/n6c/fw_backup_<TAG>.bin  (the rollback);
#   5. write FW.bin to alt 1; read alt 1 back; compare the first len(FW) bytes;
#   6. the last readback uses -R, which boots the new image;
#   7. print os.uname() of the booted image.
# Alt 0 (BOOTLOADER) and alt 3 (ROMFS0, our models) are never written.
# Rollback = this same script with the backup file.
set -uo pipefail
FW="$1"; TAG="${2:-$(date +%m%d%H%M%S)}"
OUT=~/bm_bench/n6c; mkdir -p "$OUT"
MPR=~/mpv/bin/mpremote
N6=$(ls /dev/serial/by-id/usb-MicroPython_Pyboard* 2>/dev/null | head -1)
[ -s "$FW" ] || { echo "FAIL: no firmware file $FW"; exit 1; }
[ -n "$N6" ] || { echo "FAIL: N6 not on USB (no usb-MicroPython_Pyboard* by-id)"; exit 1; }
if fuser "$N6" >/dev/null 2>&1; then
    echo "FAIL: $N6 is held by: $(fuser -v "$N6" 2>&1 | tail -n +2)"; exit 1
fi
echo "N6 $N6"
echo "BEFORE $($MPR connect "$N6" exec 'import os; print(os.uname())' 2>&1 | tail -1)"
$MPR connect "$N6" exec 'import machine; machine.bootloader()' >/dev/null 2>&1
for i in $(seq 1 30); do lsusb -d 37c5:9206 >/dev/null 2>&1 && break; sleep 0.5; done
lsusb -d 37c5:9206 >/dev/null || { echo "FAIL: N6 did not enter DFU (37c5:9206)"; exit 1; }
BK="$OUT/fw_backup_$TAG.bin"; RB="$OUT/fw_readback_$TAG.bin"
rm -f "$RB"
[ -e "$BK" ] && { echo "FAIL: $BK exists (dfu-util will not overwrite)"; exit 1; }
dfu-util -d 37c5:9206 -a 1 -U "$BK" > "$OUT/dfu_backup_$TAG.log" 2>&1
[ -s "$BK" ] || { echo "FAIL: backup read empty (log $OUT/dfu_backup_$TAG.log)"; exit 1; }
echo "BACKUP $BK $(stat -c %s "$BK") B"
dfu-util -d 37c5:9206 -a 1 -D "$FW" > "$OUT/dfu_write_$TAG.log" 2>&1
echo "WRITE rc=$? (log $OUT/dfu_write_$TAG.log)"
dfu-util -d 37c5:9206 -a 1 -U "$RB" -R > "$OUT/dfu_readback_$TAG.log" 2>&1  # -R exits nonzero on success
N=$(stat -c %s "$FW")
A=$(sha256sum "$FW" | cut -c1-64); B=$(head -c "$N" "$RB" | sha256sum | cut -c1-64)
if [ "$A" = "$B" ]; then echo "VERIFY MATCH first $N B sha256 $A"; else echo "FAIL: VERIFY MISMATCH $A vs $B"; fi
for i in $(seq 1 40); do N6=$(ls /dev/serial/by-id/usb-MicroPython_Pyboard* 2>/dev/null | head -1); [ -n "$N6" ] && break; sleep 0.5; done
sleep 2
echo "AFTER $($MPR connect "$N6" exec 'import os; print(os.uname())' 2>&1 | tail -1)"
[ "$A" = "$B" ] && echo "OK" || exit 1
