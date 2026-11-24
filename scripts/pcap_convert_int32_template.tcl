# Set int32_partial to the INT32 child run's partial .bit before sourcing.
# Optionally set int32_bin to choose a different output path.
if {![info exists int32_partial] || ![file isfile $int32_partial] ||
    ![string match -nocase *_partial.bit $int32_partial]} {
    error "Set int32_partial to the existing INT32 child run's *_partial.bit file."
}

set int32_source [file normalize $int32_partial]
if {![info exists int32_bin]} {
    set int32_bin [file join [file dirname $int32_source] pcap_int32.bin]
}
set int32_bin [file normalize $int32_bin]
file mkdir [file dirname $int32_bin]

write_cfgmem -force -format BIN -size 4 -interface SMAPx32 -disablebitswap \
    -loadbit [list up 0x0 $int32_source] $int32_bin

set int32_bytes [file size $int32_bin]
if {$int32_bytes == 0 || $int32_bytes % 4 != 0} {
    error "PCAP BIN is empty or not aligned to a 32-bit word: $int32_bin"
}
puts "PCAP BIN: $int32_bin"
puts "INT32_PARTIAL_SIZE = $int32_bytes bytes"
