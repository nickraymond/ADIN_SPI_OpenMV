// lwipopts.h -- bm_n6c desk build (Phase 0). NO_SYS=1, polled, IPv6 only,
// matching the shape of OpenMV's N6 lwIP (2.2.1, NO_SYS=1). Sizes come
// from firmware/bm_he/src/lwipopts.h (S10-S17, proven on the AE3 HE core).
#ifndef LWIPOPTS_H
#define LWIPOPTS_H

#define NO_SYS                          1
#define SYS_LIGHTWEIGHT_PROT            0
#define LWIP_TIMERS                     1
#define LWIP_NETCONN                    0
#define LWIP_SOCKET                     0

#define LWIP_ARP                        0
#define LWIP_ETHERNET                   1
#define LWIP_IPV4                       0
#define LWIP_IPV6                       1
#define LWIP_ICMP6                      1
#define LWIP_IPV6_MLD                   1
#define LWIP_ND6_QUEUEING               0
#define LWIP_IPV6_AUTOCONFIG            0
#define LWIP_IPV6_DUP_DETECT_ATTEMPTS   0
#define LWIP_IPV6_SEND_ROUTER_SOLICIT   0
#define LWIP_IPV6_FRAG                  1
#define LWIP_IPV6_REASS                 1
#define IPV6_FRAG_COPYHEADER            1   // 64-bit desk pointers
#define LWIP_RAW                        1
#define LWIP_UDP                        1
#define LWIP_TCP                        0
#define LWIP_DNS                        0
#define LWIP_IGMP                       0
#define LWIP_NETIF_LOOPBACK             0
#define LWIP_STATS                      0
// bm_core L2 rewrites the ingress-port nibble in the IPv6 source address
// without fixing the UDP checksum: verifying it drops every inbound pub
// (S17 finding, firmware/bm_he/src/lwipopts.h). TX checksums stay on.
#define CHECKSUM_CHECK_UDP              0

#define MEM_ALIGNMENT                   4
#define MEM_SIZE                        (32 * 1024)
#define PBUF_POOL_SIZE                  16
#define PBUF_POOL_BUFSIZE               1536
#define MEMP_NUM_PBUF                   16
#define MEMP_NUM_RAW_PCB                4
#define MEMP_NUM_UDP_PCB                6
#define MEMP_NUM_SYS_TIMEOUT            (LWIP_NUM_SYS_TIMEOUT_INTERNAL + 4)
#define MEMP_NUM_ND6_QUEUE              4
#define LWIP_ND6_NUM_NEIGHBORS          8
#define LWIP_ND6_NUM_DESTINATIONS       8
#define MEMP_NUM_MLD6_GROUP             6

#define LWIP_DEBUG                      0
#define LWIP_NO_CTYPE_H                 1   // own isdigit etc: no libc ctype table

#endif
