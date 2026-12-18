// arch/cc.h -- lwIP port glue for the desk build (Phase 0). The N6 build
// uses OpenMV's own arch headers instead.
#ifndef BM_N6C_ARCH_CC_H
#define BM_N6C_ARCH_CC_H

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
