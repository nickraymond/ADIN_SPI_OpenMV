# bm_tftp — sandbox TFTP read server for the Spotter's pull-only client

Learning MVP, not production. Goal: a node (Pi first, then the N6) serves an
image file that the Spotter fetches to its SD card. Sofar's Spotter ships a
pull-only RFC 1350 TFTP client in the release after v2.16.9 (Victor Sowa,
2026-12); this is the node side.

- `tftp.h / tftp.c` — transport-agnostic core (~400 LoC): RRQ in octet mode,
  512-byte DATA blocks, ACK, ERROR, retransmit on timeout, one transfer at a
  time. WRQ refused. RFC 2347 options ignored, so clients fall back to 512.
  Also a small client that plays the Spotter's part in tests.
- `host_test/` — simulated lossy network. `./run_tests.sh` → `VERDICT`.
- `posix/` — the same core on Linux UDP. `./interop_test.sh` fetches files
  with stock `curl tftp://` and compares sha256 → `VERDICT`.

Next glue: `bm_udp_bind_port(69)` in bm_sbc (Pi on the BM bus), then bm_core
on the N6. The core needs nothing but a send callback, rx calls and a ms tick.

## Results (2026-12-10, cloud container)

| Check | Result |
|---|---|
| Host tests: sizes 0/1/511/512/513/1024/53000/65535 B, pseudo-random loss ~1/7, ~1/3, ~1/2, bad TID, busy, WRQ, netascii, options, blackout | 65/65 PASS |
| curl 8.5 TFTP client vs `tftp_serve`, 0 B to 300 KB + missing file | 6/6 sha256 match, missing → curl rc 68 |

Known limits: a 512-byte-block file caps at 32 MB (no block wrap). If the
client's final ACK is lost and the client has already exited, the server
counts the transfer as aborted although the file arrived. Interop ran over
IPv4 loopback (the container has no IPv6); BM is IPv6-only, so the bm_udp
glue is the real check.
