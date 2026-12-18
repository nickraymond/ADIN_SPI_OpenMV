// bm_config.h -- bm_core integrator config for bm_n6c.
#ifndef __BM_CONFIG_H__
#define __BM_CONFIG_H__

#include "bm_n6c_log.h"

#define bm_app_name "bm_n6c"
#define bm_debug(format, ...) bm_n6c_log(format, ##__VA_ARGS__)
#define bm_noinit_ram_attribute

#endif
