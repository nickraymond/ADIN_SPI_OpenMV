// mini_printf.c -- vsnprintf/snprintf/sprintf for the bm_n6c stack blob.
//
// WHY: the N6 firmware's snprintf is MicroPython's (shared/libc/printf.c ->
// py/mpprint.c), which on a 32-bit port has SUPPORT_LL_FORMAT == 0: "%llx"
// is NOT understood, so it prints garbage AND misaligns every following
// vararg. bm_core formats 64-bit node ids with PRIx64 in 27 places,
// including the service topic strings ("%016" PRIx64 "/sys_info") that
// peers match byte-for-byte. Inside the blob these names are localized, so
// bm_core binds to this implementation and the firmware keeps its own.
//
// Supports what bm_core c77daa8 uses (grep of every format string):
// flags - 0 + space #, width/precision incl. '*', length hh h l ll z j t,
// conversions d i u x X o c s p % and f (fixed, for one debug print).
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    char *buf;
    size_t cap;
    size_t len;   // total that WOULD have been written
} Out;

static void put(Out *o, char c) {
    if (o->len + 1 < o->cap) {
        o->buf[o->len] = c;
    }
    o->len++;
}

static void put_n(Out *o, char c, int n) {
    while (n-- > 0) {
        put(o, c);
    }
}

static void put_num(Out *o, unsigned long long v, int neg, unsigned base,
                    int upper, int width, int prec, int left, int zero,
                    char sign_char, int alt) {
    char tmp[24];
    int n = 0;
    const char *digs = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    if (v == 0 && prec != 0) {
        tmp[n++] = '0';
    }
    while (v) {
        tmp[n++] = digs[v % base];
        v /= base;
    }
    int zeros = prec > n ? prec - n : 0;
    char sc = neg ? '-' : sign_char;
    const char *pfx = "";
    if (alt && base == 16 && n) {
        pfx = upper ? "0X" : "0x";
    } else if (alt && base == 8 && zeros == 0) {
        pfx = "0";
    }
    int body = n + zeros + (sc ? 1 : 0) + (int)strlen(pfx);
    int pad = width > body ? width - body : 0;
    if (zero && !left && prec < 0) {
        zeros += pad;
        pad = 0;
    }
    if (!left) {
        put_n(o, ' ', pad);
    }
    if (sc) {
        put(o, sc);
    }
    for (const char *p = pfx; *p; p++) {
        put(o, *p);
    }
    put_n(o, '0', zeros);
    while (n) {
        put(o, tmp[--n]);
    }
    if (left) {
        put_n(o, ' ', pad);
    }
}

int vsnprintf(char *buf, size_t cap, const char *fmt, va_list ap) {
    Out o = {buf, cap, 0};
    for (; *fmt; fmt++) {
        if (*fmt != '%') {
            put(&o, *fmt);
            continue;
        }
        fmt++;
        int left = 0, zero = 0, alt = 0;
        char sign_char = 0;
        for (;; fmt++) {
            if (*fmt == '-') {
                left = 1;
            } else if (*fmt == '0') {
                zero = 1;
            } else if (*fmt == '+') {
                sign_char = '+';
            } else if (*fmt == ' ') {
                if (!sign_char) {
                    sign_char = ' ';
                }
            } else if (*fmt == '#') {
                alt = 1;
            } else {
                break;
            }
        }
        int width = 0;
        if (*fmt == '*') {
            width = va_arg(ap, int);
            if (width < 0) {
                left = 1;
                width = -width;
            }
            fmt++;
        } else {
            while (*fmt >= '0' && *fmt <= '9') {
                width = width * 10 + (*fmt++ - '0');
            }
        }
        int prec = -1;
        if (*fmt == '.') {
            fmt++;
            prec = 0;
            if (*fmt == '*') {
                prec = va_arg(ap, int);
                fmt++;
            } else {
                while (*fmt >= '0' && *fmt <= '9') {
                    prec = prec * 10 + (*fmt++ - '0');
                }
            }
        }
        int lng = 0;   // 0 int, 1 long, 2 long long, 3 size_t/ptrdiff/intmax
        if (*fmt == 'h') {
            fmt++;
            if (*fmt == 'h') {
                fmt++;
            }
        } else if (*fmt == 'l') {
            fmt++;
            lng = 1;
            if (*fmt == 'l') {
                fmt++;
                lng = 2;
            }
        } else if (*fmt == 'z' || *fmt == 't') {
            fmt++;
            lng = 3;
        } else if (*fmt == 'j') {
            fmt++;
            lng = 2;
        }
        char c = *fmt;
        if (!c) {
            break;
        }
        switch (c) {
        case 'd':
        case 'i': {
            long long v = lng == 2   ? va_arg(ap, long long)
                          : lng == 1 ? va_arg(ap, long)
                          : lng == 3 ? (long long)va_arg(ap, ptrdiff_t)
                                     : va_arg(ap, int);
            int neg = v < 0;
            unsigned long long u = neg ? 0ull - (unsigned long long)v
                                       : (unsigned long long)v;
            put_num(&o, u, neg, 10, 0, width, prec, left, zero, sign_char, 0);
            break;
        }
        case 'u':
        case 'x':
        case 'X':
        case 'o': {
            unsigned long long v = lng == 2   ? va_arg(ap, unsigned long long)
                                   : lng == 1 ? va_arg(ap, unsigned long)
                                   : lng == 3 ? va_arg(ap, size_t)
                                              : va_arg(ap, unsigned int);
            unsigned base = c == 'u' ? 10 : c == 'o' ? 8 : 16;
            put_num(&o, v, 0, base, c == 'X', width, prec, left, zero, 0, alt);
            break;
        }
        case 'p':
            put_num(&o, (uintptr_t)va_arg(ap, void *), 0, 16, 0, width, -1,
                    left, 0, 0, 1);
            break;
        case 'c': {
            char ch = (char)va_arg(ap, int);
            if (!left) {
                put_n(&o, ' ', width - 1);
            }
            put(&o, ch);
            if (left) {
                put_n(&o, ' ', width - 1);
            }
            break;
        }
        case 's': {
            const char *s = va_arg(ap, const char *);
            if (!s) {
                s = "(null)";
            }
            int n = 0;
            while ((prec < 0 || n < prec) && s[n]) {
                n++;
            }
            if (!left) {
                put_n(&o, ' ', width - n);
            }
            for (int i = 0; i < n; i++) {
                put(&o, s[i]);
            }
            if (left) {
                put_n(&o, ' ', width - n);
            }
            break;
        }
        case 'f': {
            double v = va_arg(ap, double);
            int p = prec < 0 ? 6 : prec;
            int neg = v < 0;
            if (neg) {
                v = -v;
            }
            double scale = 1;
            for (int i = 0; i < p; i++) {
                scale *= 10;
            }
            unsigned long long whole = (unsigned long long)v;
            unsigned long long frac =
                (unsigned long long)((v - (double)whole) * scale + 0.5);
            if (frac >= (unsigned long long)scale) {
                whole++;
                frac -= (unsigned long long)scale;
            }
            int fw = width - (p ? p + 1 : 0);
            put_num(&o, whole, neg, 10, 0, fw, -1, 0, zero, sign_char, 0);
            if (p) {
                put(&o, '.');
                put_num(&o, frac, 0, 10, 0, 0, p, 0, 0, 0, 0);
            }
            break;
        }
        case '%':
            put(&o, '%');
            break;
        default:   // unknown: print it verbatim so the bug is visible
            put(&o, '%');
            put(&o, c);
            break;
        }
    }
    if (cap) {
        buf[o.len < cap ? o.len : cap - 1] = '\0';
    }
    return (int)o.len;
}

int snprintf(char *buf, size_t cap, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, cap, fmt, ap);
    va_end(ap);
    return n;
}

int sprintf(char *buf, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, (size_t)-1 >> 1, fmt, ap);
    va_end(ap);
    return n;
}
