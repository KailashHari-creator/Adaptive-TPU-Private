# EDIT THESE TWO PATHS, then source this script in Vivado Tcl.
set int32_partial "F:/TPU_DEMO/u_tpu_rp_RM_INT32_2X2_partial.bit"
set int32_bin     "F:/TPU_DEMO/pcap_int32.bin"

write_cfgmem -force -format BIN -size 4 -interface SMAPx32 -disablebitswap \
    -loadbit "up 0x0 $int32_partial" $int32_bin

puts "BIN size = [file size $int32_bin] bytes"
puts "size mod 4 = [expr {[file size $int32_bin] % 4}]"
