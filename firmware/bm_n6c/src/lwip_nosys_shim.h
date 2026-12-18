// lwip_nosys_shim.h -- force-included (-include) when compiling bm_core's
// network/bm_lwip.c ONLY. bm_lwip.c is written for lwIP's OS mode
// (tcpip thread + core locking); the N6 runs OpenMV's lwIP with NO_SYS=1.
// Under bm_coop every lwIP call already happens in the one stack context,
// so the OS-mode hooks map onto their single-threaded equivalents:
//
//   tcpip_init(cb, arg)   -> lwip_init() (lwIP's own NO_SYS bring-up)
//   LOCK/UNLOCK_TCPIP_CORE -> nothing (no other thread can be inside lwIP)
//   tcpip_input           -> netif_input (NO_SYS ingress; dispatches to
//                            ethernet_input for NETIF_FLAG_ETHERNET netifs)
//
// This is the whole lwIP delta. bm_lwip.c itself is compiled unmodified.
// On the N6, OpenMV calls lwip_init() itself at boot; the N6 build sets
// BM_N6C_LWIP_ALREADY_INIT so we don't init twice.
#ifndef LWIP_NOSYS_SHIM_H
#define LWIP_NOSYS_SHIM_H

#include "lwip/init.h"
#include "lwip/netif.h"

#ifdef BM_N6C_LWIP_ALREADY_INIT
#define tcpip_init(cb, arg) ((void)0)
#else
#define tcpip_init(cb, arg) lwip_init()
#endif
#define LOCK_TCPIP_CORE() ((void)0)
#define UNLOCK_TCPIP_CORE() ((void)0)
#define tcpip_input netif_input

#endif
