# bench_power — INA3221 power runs on nereus001

Read-only INA3221 logger + runner + window analysis for the N6 on the
nereus001 bench Pi (CH1 = N6 5 V). Procedure: the `bench-power` skill.
Decode constants from `pi/workbench/power_log.py` (nereus000 rig,
`POWER_RIG.md`); unlike that logger these scripts never write the chip
config (nereus001 baselines were taken at 0x7127).

- `log_power.py` — one-channel CSV logger (5 s check with no `--out`)
- `run_power.sh` — runs a board script under mpremote, Pi-clock-stamps its `#P/#R/#E` markers, logs power alongside
- `power_windows.py` — per-window mW/mA/fps/mJ table from power.csv + markers.txt
- `n6_power_sweep.py` — board script: 17 capture / MJPEG / H.264 / urchin-model windows plus idle (needs the PR #3247 H.264
  firmware and m2 / m3 in `/rom`); run it with `run_power.sh`
- `n6_clip_tftp.py` + `pi_clip_power.py KIND...` — record a clip in N6 RAM, Spotter pulls it over TFTP, power logged throughout
- `n6_sd_speed.py` — write / read-back speed and worst stall of the N6's own SD card
- `n6_sd_record.py` — record clips (H.264, MJPEG, H.264 + detector, H.264 + segmenter) to the N6's SD card, power logged;
  run it with `run_power.sh` after setting `RUN`
- `pi_sd_clip_power.py RUN RECORD_FOLDER NAME...` (board side `n6_sd_serve.py`) — Spotter pulls those clips over TFTP
- `n6_model_scene.py` — both urchin models on the live view (power, then decoded counts), plus one control tile from the SD
- `pi_sd_verify.py RUN_FOLDER` — compare the pulled clips' sha256 on the Spotter SD; **resets the Spotter** afterwards
- `pi_demo_check.py` — after a reset, the Spotter pulls `snap.jpg` from the demo once; writes `runs.jsonl` for `pi_sd_verify.py`
- `sd_main.py` — copy to the N6 as `/sdcard/main.py`: with an SD card mounted the N6 boots from `/sdcard`
  (OpenMV `_boot.py`), so this starts `/flash/main.py`
- `pi_demo_power.py` — power while the standalone demo `main.py` serves `snap.jpg` and `max.jpg`

The clip tools use `n6_bm_node.py` and `n6_tftp.py` from the N6's `/flash` (`firmware/bm_n6`), and need `/flash/NO_BM` on the
board so the demo does not start. H.264 encoder limit on that firmware: 1920x1088; larger sizes raise `Unsupported resolution`.
