# ADIN_SPI_OpenMV

What is here: the bring-up of the Pi ADIN1110 shield.

- `pi/drivers/adin1110/`: the out-of-tree driver and how to build it
- `pi/overlays/`: device tree overlays
- `pi/build_adin1110.sh`, `pi/verify_adin1110.sh`, `pi/setup_t1l_ip.sh`
- `bench/t1l_link_test.sh`: the T1L link test between two Pis

Everything else moved to `nickraymond/bristlemouth-camera-N6` on 2026-12-21,
at the same paths: the N6 and AE3 firmware, the Bristlemouth node and
bridge, the machine-vision work (`ml/`, detectors, recorder, workbench, HIL
harness) and the bench scripts. This repo's history still has every file.

`docs/`, `CLAUDE.md` and `.claude/skills/` here still describe the code
that moved. Read them as history until they move as well.
