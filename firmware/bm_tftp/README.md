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

## On Bristlemouth: `bm_sbc_app/` (Phase 2B)

`tftp_node` is a bm_sbc app (Nick's fork, `feature/udp-transport` 705f20c)
that puts this core on BM UDP port 69. `install.sh <bm_sbc dir>` copies it to
`apps/tftp_node/`; build with `cmake -B build/tftp -DAPP=tftp_node`.
Roles by env var: `TFTP_ROLE=server` (default, `TFTP_DIR`), `client`
(`TFTP_FETCH_NODE`, `TFTP_FETCH_NAME`, `TFTP_OUT`; stands in for the
Spotter), `none` (forwarding only).

`bm_udp_test.sh <binary>` runs it over the fork's UDP transport on
127.0.0.1, no hardware. Result 2026-12-10: **7/7 PASS, three runs in a row.**

| test | result |
|---|---|
| t1 2 nodes, 53,000 B | sha256 match, 9 ms |
| t2 3-node chain through a forwarding node | sha256 match, 29 ms |
| t3 missing file | client gets ERROR 1, server stays up |

**Finding: bm_core does not send unicast.** `bm_l2_process_tx_evt` sends
only global multicast (ff03::1) and link-local multicast frames; a unicast
destination such as `fe80::<node_id>` is dropped with no error while
`bm_udp_tx_perform` returns BmOK. Same code in upstream bm_core `main`,
`feature/bristlemouth_routing` and the fork. So the app sends every TFTP
packet to ff03::1 (floods the bus; receivers filter by source node id), and
`TFTP_DST=unicast` keeps the old behaviour for when unicast is known to work.
Open question for Sofar: what destination address the Spotter's TFTP client
uses, and where it expects the replies.

**Test-rig trap (the fork's UDP transport):** a datagram carries the
sender's port slot and the receiver uses it as its ingress port, so slot
numbers must match on both ends of a link. A mismatch made the relay flood
ff03::1 frames back to the sender (27k frames in 3 s). `bm_udp_test.sh`
pads the client's peer list to line the slots up.
