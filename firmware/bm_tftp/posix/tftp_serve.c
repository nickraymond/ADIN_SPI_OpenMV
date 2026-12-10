// tftp_serve.c - run the bm_tftp core on plain Linux UDP (IPv6 dual-stack).
// Interop check against stock TFTP clients (curl, tftp-hpa, atftp) before the
// core goes onto Bristlemouth. Serves files from one directory, flat names only.
//
//   tftp_serve <dir> [port]          port defaults to 69 (needs root); use 6969
//   curl -o out.jpg tftp://[::1]:6969/img.jpg
#include "../tftp.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static int sock_listen, sock_xfer;
static int g_v4; // container/hosts without IPv6: fall back to IPv4 (peer = v4-mapped)
static uint16_t xfer_port;
static const char *g_dir;
static FILE *g_fp;

static uint32_t now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint32_t)(ts.tv_sec * 1000u + ts.tv_nsec / 1000000u);
}

static socklen_t to_sa(const tftp_peer *p, struct sockaddr_in6 *sa) {
  memset(sa, 0, sizeof(*sa));
  if (g_v4) {
    struct sockaddr_in *s4 = (struct sockaddr_in *)sa;
    s4->sin_family = AF_INET;
    memcpy(&s4->sin_addr, p->addr + 12, 4);
    s4->sin_port = htons(p->port);
    return sizeof(*s4);
  }
  sa->sin6_family = AF_INET6;
  memcpy(&sa->sin6_addr, p->addr, 16);
  sa->sin6_port = htons(p->port);
  return sizeof(*sa);
}

static void from_sa(const struct sockaddr_in6 *sa, tftp_peer *p) {
  if (g_v4) {
    const struct sockaddr_in *s4 = (const struct sockaddr_in *)sa;
    memset(p->addr, 0, 16);
    p->addr[10] = p->addr[11] = 0xff;
    memcpy(p->addr + 12, &s4->sin_addr, 4);
    p->port = ntohs(s4->sin_port);
    return;
  }
  memcpy(p->addr, &sa->sin6_addr, 16);
  p->port = ntohs(sa->sin6_port);
}

static int do_send(void *ctx, uint16_t tid, const tftp_peer *to, const uint8_t *pkt,
                   uint16_t len) {
  (void)ctx;
  struct sockaddr_in6 sa;
  socklen_t sl = to_sa(to, &sa);
  int s = tid ? sock_xfer : sock_listen;
  return (int)sendto(s, pkt, len, 0, (struct sockaddr *)&sa, sl);
}

static int f_open(void *ctx, const char *name, uint32_t *size) {
  (void)ctx;
  if (strchr(name, '/') || strstr(name, "..")) {
    fprintf(stderr, "tftp_serve: refused name '%s' (flat names only)\n", name);
    return TFTP_E_ACCESS;
  }
  char path[512];
  snprintf(path, sizeof(path), "%s/%s", g_dir, name);
  g_fp = fopen(path, "rb");
  if (!g_fp) {
    fprintf(stderr, "tftp_serve: open %s: %s\n", path, strerror(errno));
    return TFTP_E_NOTFOUND;
  }
  fseek(g_fp, 0, SEEK_END);
  *size = (uint32_t)ftell(g_fp);
  fprintf(stderr, "tftp_serve: serving %s (%u B)\n", path, *size);
  return 0;
}

static int f_read(void *ctx, uint32_t off, uint8_t *buf, uint16_t len) {
  (void)ctx;
  if (fseek(g_fp, (long)off, SEEK_SET) != 0) {
    return -1;
  }
  return (int)fread(buf, 1, len, g_fp);
}

static void f_close(void *ctx) {
  (void)ctx;
  if (g_fp) {
    fclose(g_fp);
    g_fp = NULL;
  }
}

static const tftp_file_ops FILES = {f_open, f_read, f_close};

static int open_sock(uint16_t port) {
  int s = g_v4 ? -1 : socket(AF_INET6, SOCK_DGRAM, 0);
  if (s < 0 && !g_v4) {
    g_v4 = 1;
    fprintf(stderr, "tftp_serve: no IPv6 socket (%s), using IPv4\n", strerror(errno));
  }
  int rc;
  if (!g_v4) {
    int off = 0;
    setsockopt(s, IPPROTO_IPV6, IPV6_V6ONLY, &off, sizeof(off)); // accept v4-mapped too
    struct sockaddr_in6 sa = {0};
    sa.sin6_family = AF_INET6;
    sa.sin6_addr = in6addr_any;
    sa.sin6_port = htons(port);
    rc = bind(s, (struct sockaddr *)&sa, sizeof(sa));
  } else {
    s = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in sa = {0};
    sa.sin_family = AF_INET;
    sa.sin_addr.s_addr = htonl(INADDR_ANY);
    sa.sin_port = htons(port);
    rc = bind(s, (struct sockaddr *)&sa, sizeof(sa));
  }
  if (s < 0 || rc != 0) {
    fprintf(stderr, "tftp_serve: bind UDP port %u failed: %s (port 69 needs root)\n",
            port, strerror(errno));
    exit(1);
  }
  return s;
}

int main(int argc, char **argv) {
  if (argc < 2) {
    fprintf(stderr, "usage: %s <dir> [port]\n", argv[0]);
    return 1;
  }
  g_dir = argv[1];
  uint16_t port = argc > 2 ? (uint16_t)atoi(argv[2]) : TFTP_PORT;
  sock_listen = open_sock(port);
  sock_xfer = open_sock(0); // ephemeral transfer TID
  struct sockaddr_in6 sa;
  socklen_t sl = sizeof(sa);
  getsockname(sock_xfer, (struct sockaddr *)&sa, &sl);
  xfer_port = g_v4 ? ntohs(((struct sockaddr_in *)&sa)->sin_port) : ntohs(sa.sin6_port);

  tftp_server srv;
  tftp_server_init(&srv, do_send, &FILES, NULL);
  srv.local_tid = xfer_port;
  fprintf(stderr, "tftp_serve: dir=%s listen=%u transfer=%u\n", g_dir, port, xfer_port);

  uint32_t last_done = 0, last_abort = 0;
  for (;;) {
    struct pollfd p[2] = {{sock_listen, POLLIN, 0}, {sock_xfer, POLLIN, 0}};
    poll(p, 2, 20);
    for (int i = 0; i < 2; i++) {
      if (!(p[i].revents & POLLIN)) {
        continue;
      }
      uint8_t buf[1024];
      sl = sizeof(sa);
      ssize_t n = recvfrom(p[i].fd, buf, sizeof(buf), 0, (struct sockaddr *)&sa, &sl);
      if (n <= 0) {
        continue;
      }
      tftp_peer from;
      from_sa(&sa, &from);
      tftp_server_rx(&srv, i == 0 ? 0 : xfer_port, &from, buf, (uint16_t)n, now_ms());
    }
    tftp_server_tick(&srv, now_ms());
    if (srv.n_done != last_done || srv.n_aborted != last_abort) {
      fprintf(stderr, "tftp_serve: done=%u aborted=%u retx=%u bad=%u\n", srv.n_done,
              srv.n_aborted, srv.n_retx, srv.n_bad);
      last_done = srv.n_done;
      last_abort = srv.n_aborted;
    }
  }
}
