# Open the hardware target and isolate the RP with UART command i first.
# Set partial to a matching partial .bit from the current DFX build.
if {![info exists partial] || ![file isfile $partial] ||
    ![string match -nocase *_partial.bit $partial]} {
    error "Set partial to an existing *_partial.bit file from the active DFX build."
}
set dev [current_hw_device]
if {$dev eq ""} {
    error "Open the ZedBoard hardware target and select its FPGA device."
}
create_hw_bitstream -hw_device $dev -detect_partial [file normalize $partial]
program_hw_devices $dev
