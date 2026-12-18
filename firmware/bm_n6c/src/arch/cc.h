// arch/cc.h -- lwIP port glue for the desk build (Phase 0). The N6 build
// uses OpenMV's own arch headers instead.
#ifndef BM_N6C_ARCH_CC_H
#define BM_N6C_ARCH_CC_H

#if defined(__arm__)
// N6 stack blob: everything goes to the bm_n6c log ring; an assert parks
// the stack (bm_n6c_fatal) instead of taking the camera firmware down.
#include "bm_n6c_log.h"
void bm_n6c_fatal(const char *what, const char *file, int line);
unsigned int bm_n6c_rand(void);
#define LWIP_PLATFORM_DIAG(x) do { bm_n6c_log x; } while (0)
#define LWIP_PLATFORM_ASSERT(x) bm_n6c_fatal(x, __FILE__, __LINE__)
#define LWIP_RAND() ((u32_t)bm_n6c_rand())
#else
#include <stdio.h>
#include <stdlib.h>

#define LWIP_PLATFORM_DIAG(x) do { printf x; } while (0)
#define LWIP_PLATFORM_ASSERT(x)                                              \
    do {                                                                     \
        printf("lwip assert: %s at %s:%d\n", x, __FILE__, __LINE__);         \
        abort();                                                             \
    } while (0)
#define LWIP_RAND() ((u32_t)rand())
#endif

#endif
