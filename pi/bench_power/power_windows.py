#!/usr/bin/env python3
"""Mean power per marked window: power_windows.py power.csv markers.txt [--json out.json]

A window starts at "#P <board_ms> <tag>" and ends at "#R <board_ms> <tag> ..." or, without one, at the next #P.
Optional on the #R line: "frames N" and "infs N" give fps and mJ per frame / inference (gross, whole board).
Tags ending in _warm, and "end", are skipped. Standard library only.
"""
import argparse, csv, json, statistics as st, sys

ap = argparse.ArgumentParser()
ap.add_argument("csv"); ap.add_argument("markers"); ap.add_argument("--json")
a = ap.parse_args()

rows, errs = [], 0
with open(a.csv) as f:
    for r in csv.DictReader(l for l in f if not l.startswith("#")):
        if r["error"]:
            errs += 1
        else:
            rows.append((float(r["mono_s"]), float(r["bus_v"]), float(r["ma"]), float(r["mw"])))
if not rows:
    sys.exit(f"power_windows: no good rows in {a.csv}")

marks, ends, trouble = [], {}, []
for line in open(a.markers):
    p = line.split()
    if len(p) >= 4 and p[1] == "#P" and p[2].isdigit():
        marks.append((float(p[0]), p[3]))
    elif len(p) >= 4 and p[1] == "#R":
        kv = {k: int(v) for k, v in zip(p[4:], p[5:]) if k in ("frames", "infs") and v.isdigit()}
        ends[p[3]] = (float(p[0]), kv)
    elif len(p) >= 2 and (p[1] == "#E" or "Error" in line or "Traceback" in line):
        trouble.append(line.strip())

out = {}
for i, (t0, tag) in enumerate(marks):
    if tag.endswith("_warm") or tag == "end":
        continue
    t1, kv = ends.get(tag, (marks[i + 1][0] if i + 1 < len(marks) else rows[-1][0], {}))
    sel = [r for r in rows if t0 <= r[0] < t1]
    if len(sel) < 2:
        trouble.append(f"{tag}: no power rows in its window (wrong clock or logger stopped)")
        continue
    s, mw = t1 - t0, [r[3] for r in sel]
    m = dict(seconds=round(s, 2), n=len(sel), mw_mean=round(st.fmean(mw), 2), mw_std=round(st.pstdev(mw), 2),
             ma_mean=round(st.fmean(r[2] for r in sel), 3), bus_v_mean=round(st.fmean(r[1] for r in sel), 3))
    for k, name in (("frames", "frame"), ("infs", "inference")):
        if kv.get(k):
            m[k + "_per_s"] = round(kv[k] / s, 3)
            m["mj_per_" + name] = round(m["mw_mean"] * s / kv[k], 2)
    out[tag] = m

print("| Window | s | mW mean ± std | mA | V | fps | mJ/frame | inf/s | mJ/inf |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for tag, m in out.items():
    g = lambda k: m.get(k, "–")
    print(f"| {tag} | {m['seconds']} | {m['mw_mean']:.0f} ± {m['mw_std']:.0f} | {m['ma_mean']:.1f} | {m['bus_v_mean']:.2f} "
          f"| {g('frames_per_s')} | {g('mj_per_frame')} | {g('infs_per_s')} | {g('mj_per_inference')} |")
print(f"\nread errors: {errs} of {errs + len(rows)}")
for t in trouble:
    print("CHECK:", t)
if a.json:
    json.dump(dict(windows=out, read_errors=errs, rows=len(rows), check=trouble), open(a.json, "w"), indent=1)
sys.exit(0 if out else 1)
