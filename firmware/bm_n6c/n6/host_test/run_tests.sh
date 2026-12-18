#!/bin/sh
# Host tests for the N6-only pieces of bm_n6c.
set -e
cd "$(dirname "$0")"
mkdir -p /tmp/bm_n6c_n6_test
cc -O1 -Wall -Wno-format -c ../mini_printf.c -o /tmp/bm_n6c_n6_test/mp.o -fno-builtin \
   -Dvsnprintf=mini_vsnprintf -Dsnprintf=mini_snprintf -Dsprintf=mini_sprintf
cc -O1 -Wall -Wno-format -o /tmp/bm_n6c_n6_test/test_mini_printf test_mini_printf.c /tmp/bm_n6c_n6_test/mp.o
/tmp/bm_n6c_n6_test/test_mini_printf
cc -O1 -Wall -o /tmp/bm_n6c_n6_test/test_n6_heap test_n6_heap.c ../n6_heap.c
/tmp/bm_n6c_n6_test/test_n6_heap
