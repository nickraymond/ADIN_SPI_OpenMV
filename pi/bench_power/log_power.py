#!/usr/bin/env python3
"""Read-only INA3221 logger for one channel. Runs on the bench Pi.

Never writes a chip register: it logs with the config it finds and records that config in the header.
Decode (40 uV and 8 mV per LSB after >> 3, 0.05 ohm shunts) is from ADIN_SPI_OpenMV pi/workbench/power_log.py.

  log_power.py                          5 s check, summary only, no file
  log_power.py --out p.csv              log until SIGTERM / Ctrl-C
  log_power.py --out p.csv --seconds 60
"""
import argparse, csv, signal, sys, time
from datetime import datetime, timezone

ap = argparse.ArgumentParser()
ap.add_argument("--ch", type=int, default=1, choices=(1, 2, 3))
ap.add_argument("--out")
ap.add_argument("--seconds", type=float)
ap.add_argument("--period", type=float, default=0.005)
ap.add_argument("--bus", type=int, default=1)
ap.add_argument("--addr", type=lambda s: int(s, 0), default=0x40)
a = ap.parse_args()
from smbus2 import SMBus

seconds = a.seconds or (None if a.out else 5.0)
stop = []
for s in (signal.SIGTERM, signal.SIGINT):
    signal.signal(s, lambda *_: stop.append(1))


def r16(bus, reg):
    raw = bus.read_word_data(a.addr, reg)
    return ((raw & 0xFF) << 8) | (raw >> 8)


def field(bus, reg):
    v = r16(bus, reg)
    return (v - 0x10000 if v & 0x8000 else v) >> 3


with SMBus(a.bus) as bus:
    manuf, config = r16(bus, 0xFE), r16(bus, 0x00)
    if manuf != 0x5449:
        sys.exit(f"log_power: 0x{a.addr:02x} manuf=0x{manuf:04x} is not an INA3221")
    f = open(a.out, "w", newline="") if a.out else None
    w = csv.writer(f) if f else None
    if f:
        f.write(f"# INA3221 bus {a.bus} 0x{a.addr:02x} CH{a.ch} config=0x{config:04x} read-only period={a.period}\n")
        w.writerow(["mono_s", "wall_utc", "bus_v", "ma", "mw", "error"])
    t0 = nxt = time.monotonic()
    n = errs = 0
    sv = sma = smw = 0.0
    while not stop and (seconds is None or time.monotonic() - t0 < seconds):
        t = time.monotonic()
        wall = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        try:
            ma = field(bus, 2 * a.ch - 1) * 40e-6 / 0.05 * 1000
            v = field(bus, 2 * a.ch) * 8e-3
            row = [f"{t:.4f}", wall, f"{v:.3f}", f"{ma:.2f}", f"{v * ma:.2f}", ""]
            n += 1; sv += v; sma += ma; smw += v * ma
        except OSError as e:
            errs += 1
            row = [f"{t:.4f}", wall, "", "", "", repr(e)]
        if w:
            w.writerow(row)
        nxt = max(nxt + a.period, time.monotonic())
        time.sleep(max(0.0, nxt - time.monotonic()))
    dt = time.monotonic() - t0
    if f:
        f.close()
if not n:
    sys.exit(f"log_power: no good reads ({errs} errors): check the INA3221 wiring")
print(f"CH{a.ch} config=0x{config:04x}: {n} reads in {dt:.1f} s, {errs} errors, "
      f"mean {sv / n:.3f} V {sma / n:.1f} mA {smw / n:.0f} mW", file=sys.stderr)
