# bm_core_srcs.mk -- the bm_core @ c77daa8 files bm_n6c compiles, shared by
# the desk build and the N6 module build. $(BM) = bm_core root.
# Not built: common/bm_freertos.c and common/bm_posix.c (bm_coop.c replaces
# them), drivers/ (Phase 3), mavlink, file_ops.
BM_SRCS = $(addprefix $(BM)/, \
    common/util.c common/ll.c common/device.c common/cb_queue.c \
    common/timer_callback_handler.c common/lib_state_machine.c common/pcap.c \
    network/l2.c network/l2_policy.c network/bm_lwip.c \
    bcmp/bcmp.c bcmp/packet.c bcmp/heartbeat.c bcmp/neighbors.c bcmp/ping.c \
    bcmp/info.c bcmp/time.c bcmp/config.c bcmp/configuration.c \
    bcmp/resource_discovery.c bcmp/dfu_core.c bcmp/dfu_client.c \
    bcmp/dfu_host.c \
    middleware/middleware.c middleware/pubsub.c middleware/bm_service.c \
    middleware/bm_service_request.c middleware/cbor_service_helper.c \
    middleware/sys_info_service.c middleware/config_cbor_map_service.c \
    integrations/topology.c integrations/spotter.c \
    bm_common_messages/sys_info_svc_reply_msg.c \
    bm_common_messages/config_cbor_map_srv_request_msg.c \
    bm_common_messages/config_cbor_map_srv_reply_msg.c \
    bm_common_messages/bm_messages_helper.c \
    third_party/crc/crc16.c third_party/crc/crc32.c \
    third_party/tinycbor/src/cborencoder.c \
    third_party/tinycbor/src/cborencoder_close_container_checked.c \
    third_party/tinycbor/src/cborencoder_float.c \
    third_party/tinycbor/src/cborerrorstrings.c \
    third_party/tinycbor/src/cborparser.c \
    third_party/tinycbor/src/cborparser_dup_string.c \
    third_party/tinycbor/src/cborparser_float.c \
    third_party/tinycbor/src/cborvalidation.c)

BM_INC = -I$(BM)/common -I$(BM)/network -I$(BM)/bcmp -I$(BM)/middleware \
         -I$(BM)/integrations -I$(BM)/bm_common_messages -I$(BM)/third_party \
         -I$(BM)/third_party/crc -I$(BM)/third_party/tinycbor/src
