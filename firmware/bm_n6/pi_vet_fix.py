#!/usr/bin/env python3
"""pi_vet_fix.py -- one N6 -> Spotter TFTP pull of a random file held in the
N6's RAM, with the N6's tunnel resend timer set to TMO_MS, to vet Spotter
firmware changes (e.g. v2.16.11-3's retry fix) with and without our 400 ms
workaround.  Usage: pi_vet_fix.py TMO_MS SIZE_BYTES [N6_by-id_path]
Writes ~/bm_bench/vet_<tag>_{n6,spotter}.log and one JSON line to
~/bm_bench/vet_runs.jsonl.  Leaves the N6 reset (its main.py runs again)."""
import json, os, re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv, ARGS = sys.argv[:1], sys.argv[1:]
src = open(os.path.join(HERE, "pi_tftp_bench.py")).read().replace("\nmain()\n", "\n")
exec(src)                                    # open_port, pull, SPOT, MPR, OUT, NODE, N6
tmo, size = int(ARGS[0]), int(ARGS[1])
n6 = ARGS[2] if len(ARGS) > 2 else N6
tag = time.strftime("%m%d%H%M%S")
name, local = "rand.bin", "vet%d_%s.bin" % (tmo, tag[4:])
n6src = """
import binascii, gc, hashlib, os, n6_bm_node as nn, n6_tftp
nn.TUNNEL_TIMEOUT_MS = %d
nn.TUNNEL_RETRIES = 15 if nn.TUNNEL_TIMEOUT_MS < 1000 else 5
data = bytearray(%d)
mv = memoryview(data)
for i in range(0, len(data), 4096):
    mv[i:i + 4096] = os.urandom(min(4096, len(data) - i))
gc.collect()
print("FILE rand.bin size=%%d sha256=%%s tmo=%%d" %% (len(data),
      binascii.hexlify(hashlib.sha256(data).digest()).decode(), nn.TUNNEL_TIMEOUT_MS))
nn.main(run_s=%d, files=n6_tftp.MemFiles({"rand.bin": data}))
""" % (tmo, size, size // 3000 + 600)
tmp = "/tmp/vet_%s.py" % tag
open(tmp, "w").write(n6src)
n6log = os.path.join(OUT, "vet_%s_n6.log" % tag)
p = subprocess.Popen([MPR, "connect", n6, "run", tmp], stdout=open(n6log, "w"), stderr=subprocess.STDOUT)
for _ in range(180):
    if "NEIGHBOR_UP" in open(n6log).read() or p.poll() is not None:
        break
    time.sleep(1)
print(re.sub(r"(?m)^t=.*\n", "", open(n6log).read()), flush=True)
if p.poll() is not None:
    sys.exit("N6 script ended early")
fd = open_port(SPOT)
conp = os.path.join(OUT, "vet_%s_spotter.log" % tag)
res, wall = pull(fd, open(conp, "wb"), name, local, size / 2000 + 600)
os.close(fd)
end = None
for _ in range(30):
    ends = [x for x in open(n6log).read().splitlines() if x.startswith("TFTP_")]
    if ends:
        end = ends[-1]; break
    time.sleep(1)
f = re.search(r"size=(\d+) sha256=(\w+)", open(n6log).read())
con = open(conp, "rb").read()
r = dict(t=time.strftime("%FT%TZ", time.gmtime()), tmo_ms=tmo, local=local, result=res,
         wall_s=round(wall, 1), size=int(f[1]), sha256=f[2],
         kBps=round(int(f[1]) / wall / 1000, 2) if res == "complete" else None,
         spotter_retries=con.count(b"Tftp retrying last message!"),
         blocks_written=len(re.findall(rb"Successfully wrote block number", con)), n6=end)
open(os.path.join(OUT, "vet_runs.jsonl"), "a").write(json.dumps(r) + "\n")
print(json.dumps(r), flush=True)
p.terminate(); p.wait()
subprocess.run([MPR, "connect", n6, "reset"])
print("VET END", flush=True)
