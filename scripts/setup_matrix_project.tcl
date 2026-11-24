# Run this ONE script from the Tcl console of a fresh Vivado 2020.1 project.
# Example:
#   source F:/Adaptive_TPU_Matrix_Project/scripts/setup_matrix_project.tcl
#
# It creates the block design, adds all RTL, generates the wrapper, and sets top.

set script_dir [file dirname [file normalize [info script]]]
set root_dir   [file normalize [file join $script_dir ..]]

puts "Adaptive TPU bundle root: $root_dir"

# Create the PS/AXI block design.
source [file join $script_dir create_matrix_ps_bd.tcl]

# Add only the adaptive DFX RTL needed for this project.
set rtl_files [list \
    [file join $root_dir adaptive_rtl dfx_demo_controller.sv] \
    [file join $root_dir adaptive_rtl dfx_rm_adapter.sv] \
    [file join $root_dir adaptive_rtl rm_int8_8x8.sv] \
    [file join $root_dir adaptive_rtl rm_int16_4x4.sv] \
    [file join $root_dir adaptive_rtl rm_int32_2x2.sv] \
    [file join $root_dir adaptive_rtl systolic_pe.sv] \
    [file join $root_dir adaptive_rtl systolic_array.sv] \
    [file join $root_dir adaptive_rtl systolic_core.sv] \
    [file join $root_dir matrix_rtl ps_tpu_top.sv] \
]

foreach f $rtl_files {
    if {![file exists $f]} {
        puts "ERROR: missing source file: $f"
        return
    }
}

add_files -norecurse $rtl_files
set_property file_type SystemVerilog [get_files *.sv]

# Generate a Vivado-managed HDL wrapper for ps_ctrl.
set bd_file [get_files -quiet */ps_ctrl.bd]
if {[llength $bd_file] == 0} {
    set bd_file [get_files -quiet ps_ctrl.bd]
}
if {[llength $bd_file] == 0} {
    puts "ERROR: Could not find ps_ctrl.bd after creation."
    return
}

generate_target all $bd_file
set wrapper_file [make_wrapper -files $bd_file -top]
add_files -norecurse $wrapper_file

set_property top ps_tpu_top [current_fileset]
update_compile_order -fileset sources_1

puts ""
puts "============================================================"
puts "MATRIX PROJECT SOURCE SETUP COMPLETE"
puts "============================================================"
puts "Next: Run Synthesis."
puts "After clean synthesis, configure DFX on exact instance u_tpu_rp."
puts "DO NOT add the old button/LED XDC to this PS-controlled project."
