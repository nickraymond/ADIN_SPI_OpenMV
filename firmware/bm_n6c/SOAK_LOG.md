# N6 C-node soak log

One line per change to the soak, so a new bug can be tied to what changed.
Cycle numbers are the N6's `/sdcard/n6c/hil_count` (shared by all phases).

| Phase | From (UTC) | Cycles | What runs each Spotter power cycle | Firmware / main.py | Spotter power schedule |
|---|---|---|---|---|---|
| hil0 | 2026-12-18 06:07 | 1-20 | Known reference media (barren.jpg 2592x1944, barren.h264 5 s 1080p) copied on the N6 SD, served, Pi types the tftp lines | firmware_bm_n6c_p1.bin / 8a5a858 | 14 min on / 29 min |
| hil1 | 2026-12-18 18:30 | 25-65 | Same + clock falls back to the N6 RTC | p1 / 0d6477d | 14 / 29 |
| hil2 | 2026-12-19 14:59 | 68-~125 | Same + whole-window link counters saved at bus-down | p1 / 8e26f9d | 14 / 29 |
| hil3 | 2026-12-20 ~17:45 | ~126- | Same + BADFRAME/RXOVERRUN diagnostics | diag1 / 16c6114 | 14 / 29 |
| live1 | 2026-12-20 (set at install) | next | REAL camera: standard 2592x1944 photo (auto exposure) + HDR photo (exposure bracket auto/3 and auto*3, gain locked, 50/50 blend on the N6) + 5 s 1080p H.264 clip; files live_NNNN_{std,hdr,clip}_<UTC>.*; flag /sdcard/n6c/LIVE | diag1 / (this commit) | 25 min on / 40 min (3 files ~1000 s of transfer) |
| live2 | 2026-12-20 (set at install) | next | As live1, two fixes from the first live cycle (124): HDR long shot was capped at the frame time (asked 100 ms, got 33 ms, so "HDR" = dark + normal) -> the missing exposure is made up with gain; clip frames were stamped at 30 fps but the encoder runs ~17.4 fps -> real capture timestamps | diag1 / (this commit) | 25 / 40 |
| live3 | 2026-12-20 (set at install) | next | As live2 + fix: the standard photo was overwritten by the HDR JPEG (to_jpeg shares one buffer), so live1/live2 std files are NOT valid; N6 now copies each JPEG and flags identical std/hdr | diag1 / (this commit) | 30 min on / 45 min (3 files ~8.7 MB ~1410 s) |
| live4 | 2026-12-20 (set at install) | next | As live3 + both photos at the same JPEG quality (80, falling back together to 70/50), quality printed in the live: line. Cycle 132 std hit "q90 Compression Failed" (~2.2 MB limit) and was saved lower than its hdr | diag1 / (this commit) | 30 / 45 |
| live5 | 2026-12-21 01:16 | 144- (143 = install reboot, 141 = probe reboot) | TRUE HDR pair, software bracket dropped. The PS5520 is a single-shot HDR sensor that OpenMV always runs in HDR mode (on-sensor local tone mapping, LTM), so the camera's own photo is the HDR one. hdr = camera as shipped (auto exposure, LTM on); std = same exposure + gain locked, LTM off (bank 6 reg 0x98 0x05->0x04, values from OpenMV PR #3380), read back and checked. Each live: line now carries L-channel clip-hi/clip-lo %, p1/p99 and the LTM registers. Camera I2C writes are new in this phase. Installed with fix 1f52321 (main sha e9496a60..); rollback Pi ~/bm_n6c/live5_b12f76a/live4_main_backup.py | diag1 / 1f52321 | 30 / 45 |

Known before live1 (so not new): 1 bad UART frame per 4 h during the Spotter's
"Network configuration change detected"; bridge v0.13.12 crash (Reason 2, PC
0x20077444) about 1 per 30 h, mid clip pull; each daily verifier run resets
the Spotter and costs the next clip (short window).

Notes on live1: the camera is still in its box (dark scene) until Nick moves
it. HDR here is a software exposure bracket: the PS5520 driver in this build
has no sensor HDR mode (only automatic local tone mapping). CORRECTED in
live5: that LTM IS the sensor's HDR mode (single-shot 85 dB HDR, on by
default); live1-4 std photos were already sensor-HDR. The verifier
checks live files against the size + sha256 prefix in the N6's done line
(no reference file exists for camera media).
