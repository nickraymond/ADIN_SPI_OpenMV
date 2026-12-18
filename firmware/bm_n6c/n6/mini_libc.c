// mini_libc.c -- the few libc symbols the blob needs that the N6 firmware
// does not link (checked with nm against the PR #3247 firmware.elf). All
// are localized inside the blob.
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "bm_coop.h"
#include "bm_os.h"

void bm_n6c_fatal(const char *what, const char *file, int line);

int atoi(const char *s) {   // lwIP netif_find()
    int neg = 0, v = 0;
    while (*s == ' ' || *s == '\t') {
        s++;
    }
    if (*s == '-' || *s == '+') {
        neg = (*s++ == '-');
    }
    while (*s >= '0' && *s <= '9') {
        v = v * 10 + (*s++ - '0');
    }
    return neg ? -v : v;
}

char *strcat(char *dst, const char *src) {   // bm_core pubsub.c
    strcpy(dst + strlen(dst), src);
    return dst;
}

char *strncat(char *dst, const char *src, size_t n) {
    char *d = dst + strlen(dst);
    while (n-- && *src) {
        *d++ = *src++;
    }
    *d = '\0';
    return dst;
}

// assert() in bm_core/tinycbor: log, park the stack, never return.
void __assert_func(const char *file, int line, const char *func,
                   const char *expr) {
    (void)func;
    bm_n6c_fatal(expr, file, line);
    // bm_n6c_fatal only returns when called outside a task; bmn_poll
    // catches that with its unwind point.
    extern void bmn_unwind(void) __attribute__((noreturn));
    bmn_unwind();
}
