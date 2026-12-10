# End-to-end in the cloud: n6_bm_node (CPython, playing the N6) on one end of
# a pty, a real bm_sbc node (bm_core + uart_l2 transport, tftp_node app in
# client role) on the other. The client fetches snap.jpg over TFTP on BM UDP.
#   python3 host_test/e2e_pty.py <bm_sbc_tftp_node binary>
import os, sys, pty, tty, time, subprocess, hashlib, select, struct
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, ".."), os.path.join(here, "../../bm_bridge"),
                os.path.join(here, "../../bm_he")]
import uart_codec, n6_bm_node as nn, n6_tftp

BIN = sys.argv[1]
SIZE = int(sys.argv[2]) if len(sys.argv) > 2 else 53000
data = os.urandom(SIZE)
sha = hashlib.sha256(data).hexdigest()
W = "/tmp/n6_e2e"; os.makedirs(W, exist_ok=True)
out_path = W + "/fetched.jpg"
if os.path.exists(out_path): os.remove(out_path)

m, s = pty.openpty(); tty.setraw(m); tty.setraw(s)
slave = os.ttyname(s)
env = dict(os.environ, TFTP_ROLE="client", TFTP_FETCH_NODE="%016x" % nn.NODE_ID,
           TFTP_FETCH_NAME="snap.jpg", TFTP_OUT=out_path, TFTP_START_S="3",
           BM_SBC_LOG_STDOUT="1")
log = open(W + "/client.log", "w")
p = subprocess.Popen([BIN, "--node-id", "0xbe9c000000000012", "--uart", slave,
                      "--log-dir", W], env=env, stdout=log, stderr=subprocess.STDOUT)

node = nn.Node(boot_ms=0, n_ports=1, files=n6_tftp.MemFiles({"snap.jpg": data}))
split = uart_codec.StreamSplitter()
class U:
    def write(self, b): os.write(m, b)
uarts = [U()]
t0 = time.monotonic(); done = False
while time.monotonic() - t0 < 60:
    t = int((time.monotonic() - t0) * 1000)
    nn.deliver(uarts, node.tick(t))
    r, _, _ = select.select([m], [], [], 0.002)
    if r:
        for l2 in split.feed(os.read(m, 4096)):
            nn.deliver(uarts, node.on_frame(l2, t, 1))
    if node.tftp.n["done"] or node.tftp.n["aborted"]:
        if not done: done_t = time.monotonic(); done = True
        if time.monotonic() - done_t > 2: break
p.terminate(); p.wait(); log.close()
cl = open(W + "/client.log").read()
got = hashlib.sha256(open(out_path, "rb").read()).hexdigest() if os.path.exists(out_path) else None
print("\n".join(l[27:] for l in cl.splitlines() if "TFTP" in l or "NEIGHBOR" in l))
print("server:", node.tftp.n, "node:", node.n, "crc_err:", split.errors)
ok = got == sha and node.tftp.n["done"] == 1 and "TFTP_DONE" in cl
print("sha256 src=%s\nsha256 got=%s" % (sha, got))
print("VERDICT: %s" % ("PASS" if ok else "FAIL"))
sys.exit(0 if ok else 1)
