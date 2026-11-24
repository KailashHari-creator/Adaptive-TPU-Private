# Run this ONE script from the Tcl console of a fresh Vivado 2020.1 project.
# Example:
#   source F:/Adaptive_TPU_Matrix_Project/scripts/setup_matrix_project.tcl
#
# It creates the block design, adds all RTL, generates the wrapper, and sets top.

set script_dir [file dirname [file normalize [info script]]]
set root_dir   [file normalize [file join $script_dir ..]]

puts "Adaptive TPU bundle root: $root_dir"

# Create the PS/AXI block design or reuse it when repairing a project.
set bd_file [get_files -quiet -all */ps_ctrl.bd]
if {[llength $bd_file] == 0} {
    source [file join $script_dir create_matrix_ps_bd.tcl]
    set bd_file [get_files -quiet -all */ps_ctrl.bd]
}
if {[llength $bd_file] != 1} {
    error "Expected one ps_ctrl.bd in the current project. Found: $bd_file"
}

set bd_path [get_property NAME $bd_file]
open_bd_design $bd_path
validate_bd_design
save_bd_design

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
        error "Missing source file: $f"
    }
    if {[llength [get_files -quiet $f]] == 0} {
        add_files -fileset sources_1 -norecurse $f
    }
    set_property file_type SystemVerilog [get_files $f]
}

# In Vivado 2020.1 the generated HDL is next to the BD under hdl/.
# Also accept paths reported by make_wrapper for other project layouts.
generate_target all $bd_file
set generated [make_wrapper -files $bd_file -top]
set hdl_dir [file join [file dirname $bd_path] hdl]
set candidates [concat $generated [list \
    [file join $hdl_dir ps_ctrl_wrapper.v] \
    [file join $hdl_dir ps_ctrl_wrapper.vhd]]]

set wrapper_file ""
foreach candidate $candidates {
    if {[regexp {^ps_ctrl_wrapper\.(v|vhd|sv)$} [file tail $candidate]]
        && [file isfile $candidate]} {
        set wrapper_file [file normalize $candidate]
        break
    }
}
if {$wrapper_file eq ""} {
    error "Could not locate generated ps_ctrl_wrapper for $bd_path"
}

if {[llength [get_files -quiet $wrapper_file]] == 0} {
    add_files -fileset sources_1 -norecurse $wrapper_file
}
if {[llength [get_files -quiet $wrapper_file]] == 0} {
    error "ps_ctrl_wrapper was generated but could not be added to sources_1"
}

set_property top ps_tpu_top [current_fileset]
update_compile_order -fileset sources_1

puts ""
puts "============================================================"
puts "MATRIX PROJECT SOURCE SETUP COMPLETE"
puts "============================================================"
puts "Next: Run Synthesis."
puts "After clean synthesis, configure DFX on exact instance u_tpu_rp."
puts "DO NOT add the old button/LED XDC to this PS-controlled project."
