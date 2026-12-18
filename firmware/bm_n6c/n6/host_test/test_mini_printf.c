// test_mini_printf.c -- mini_printf.c against glibc on every format shape
// bm_core c77daa8 uses (and a few edges). Build: see run_tests.sh.
#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

int mini_vsnprintf(char *buf, size_t cap, const char *fmt, va_list ap);
int mini_snprintf(char *buf, size_t cap, const char *fmt, ...);

static int fails, checks;

static void cmp(const char *fmt, ...) {
    char a[256], b[256];
    va_list ap, ap2;
    va_start(ap, fmt);
    va_copy(ap2, ap);
    int na = vsnprintf(a, sizeof(a), fmt, ap);
    int nb = mini_vsnprintf(b, sizeof(b), fmt, ap2);
    va_end(ap);
    va_end(ap2);
    checks++;
    if (na != nb || strcmp(a, b)) {
        fails++;
        printf("FAIL fmt=\"%s\"\n  glibc=\"%s\" (%d)\n  mini =\"%s\" (%d)\n", fmt, a, na, b, nb);
    }
}

int main(void) {
    uint64_t id = 0xbe9c00000000c001ull;
    cmp("%016" PRIx64 "/sys_info", id);
    cmp("%016" PRIx64 " then %d %s", (uint64_t)0x29ee0f24d2ebf5caull, -42, "ok");
    cmp("%" PRIx64, (uint64_t)0);
    cmp("%" PRIu64, (uint64_t)18446744073709551615ull);
    cmp("%" PRIu32 " %" PRIX32 " %" PRId32, (uint32_t)4000000000u, (uint32_t)0xdeadbeef, (int32_t)-7);
    cmp("%" PRIu16 " %" PRIu8, (uint16_t)65535, (uint8_t)255);
    cmp("%d %d %d", 0, -2147483647 - 1, 2147483647);
    cmp("%u %x %X %o", 0u, 255u, 255u, 8u);
    cmp("%02d:%02d %04X %02x", 5, 7, 0xab, 0xf);
    cmp("% d % d %+d", 5, -5, 5);
    cmp("%5s|%-5s|%.2s|%.*s|", "ab", "ab", "abcdef", 3, "xyzw");
    cmp("%.*s", 0, "hidden");
    cmp("%zu %c %%", (size_t)12345, 'Q');
    cmp("%-6d|%6d|%06d|%-06d|", 42, 42, -42, 42);
    cmp("%#x %#o", 255u, 8u);
    cmp("%f %.2f %.0f %8.3f", 3.14159, 2.005, 9.5, -1.25);
    cmp("%ld %lu %lx", -5L, 7UL, 0xabcUL);
    cmp("%lld %llu", -9000000000LL, 9000000000ULL);
    cmp("%s", "");
    cmp("%10.4x|%.0d|", 0x1fu, 0);
    char small[8];
    int n = mini_snprintf(small, sizeof(small), "%016" PRIx64, id);
    checks++;
    if (n != 16 || strcmp(small, "be9c000")) {
        fails++;
        printf("FAIL truncation: n=%d s=%s\n", n, small);
    }
    printf("%d/%d checks passed\nVERDICT %s\n", checks - fails, checks, fails ? "FAIL" : "PASS");
    return fails != 0;
}
