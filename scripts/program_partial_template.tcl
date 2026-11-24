# EDIT the path. In PuTTY: i -> run this -> r -> p -> t/m.
set partial "F:/TPU_DEMO/u_tpu_rp_RM_INT16_4X4_partial.bit"

create_hw_bitstream \
    -hw_device [current_hw_device] \
    -detect_partial \
    $partial

program_hw_devices [current_hw_device]
