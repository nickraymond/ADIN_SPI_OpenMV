// bm_n6c_log.h -- one printf-shaped sink for bm_core's bm_debug and ours.
// Desk: stdout with a ms timestamp. N6: a RAM ring read from Python.
#ifndef BM_N6C_LOG_H
#define BM_N6C_LOG_H

void bm_n6c_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

#endif
