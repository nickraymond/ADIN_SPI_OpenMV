// tftp_core.cpp - compile the C TFTP core inside a bm_sbc app.
// bm_sbc's CMake globs only apps/<name>/*.cpp, so the C file is pulled in
// here with C linkage. install.sh copies tftp.c/tftp.h next to this file.
extern "C" {
#include "tftp.c"
}
