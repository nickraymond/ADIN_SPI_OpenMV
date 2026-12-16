# bench_power — INA3221 power runs on nereus001

Read-only INA3221 logger + runner + window analysis for the N6 on the
nereus001 bench Pi (CH1 = N6 5 V). Procedure: the `bench-power` skill.
Decode constants from `pi/workbench/power_log.py` (nereus000 rig,
`POWER_RIG.md`); unlike that logger these scripts never write the chip
config (nereus001 baselines were taken at 0x7127).

- `log_power.py` — one-channel CSV logger (5 s check with no `--out`)
- `run_power.sh` — runs a board script under mpremote, Pi-clock-stamps its `#P/#R/#E` markers, logs power alongside
- `power_windows.py` — per-window mW/mA/fps/mJ table from power.csv + markers.txt
