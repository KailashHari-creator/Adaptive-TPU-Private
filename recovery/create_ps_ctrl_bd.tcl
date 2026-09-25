# Vivado 2020.1 - recreate the ps_ctrl block design used by ps_tpu_top.sv
# Run this in the Tcl Console of a ZedBoard project (xc7z020clg484-1).
#
# The project should have Board Part:
#   digilentinc.com:zedboard:part0:1.1
#
# This creates:
#   Zynq PS + DDR/FIXED_IO
#   AXI GPIO dual channel
#     ch1 = 8-bit output  -> ps_command
#     ch2 = 8-bit input   <- pl_status
#   pl_clk    = FCLK_CLK0 (100 MHz)
#   pl_resetn = peripheral_aresetn

if {[llength [get_bd_designs -quiet ps_ctrl]] != 0} {
    puts "ps_ctrl already exists; refusing to overwrite it."
    return
}

create_bd_design "ps_ctrl"

create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 processing_system7_0

# Apply the ZedBoard processing-system preset and export DDR/FIXED_IO.
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config {make_external "FIXED_IO, DDR" apply_board_preset "1" Master "Disable" Slave "Disable"} \
    [get_bd_cells processing_system7_0]

create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_0
set_property -dict [list \
    CONFIG.C_GPIO_WIDTH {8} \
    CONFIG.C_ALL_OUTPUTS {1} \
    CONFIG.C_IS_DUAL {1} \
    CONFIG.C_GPIO2_WIDTH {8} \
    CONFIG.C_ALL_INPUTS_2 {1}] [get_bd_cells axi_gpio_0]

# Connect AXI GPIO to Zynq M_AXI_GP0. This also creates the interconnect,
# clock/reset infrastructure and rst_ps7_0_100M block.
apply_bd_automation -rule xilinx.com:bd_rule:axi4 \
    -config {Master "/processing_system7_0/M_AXI_GP0" Clk "Auto"} \
    [get_bd_intf_pins axi_gpio_0/S_AXI]

# Expose the two GPIO channels as simple PL-side buses.
make_bd_pins_external [get_bd_pins axi_gpio_0/gpio_io_o]
set gpio1_port [lindex [get_bd_ports -quiet gpio_io_o*] 0]
if {$gpio1_port ne ""} {
    set_property name ps_command $gpio1_port
}

make_bd_pins_external [get_bd_pins axi_gpio_0/gpio2_io_i]
set gpio2_port [lindex [get_bd_ports -quiet gpio2_io_i*] 0]
if {$gpio2_port ne ""} {
    set_property name pl_status $gpio2_port
}

# Export the PL clock and active-low peripheral reset.
create_bd_port -dir O -type clk pl_clk
set_property CONFIG.FREQ_HZ 100000000 [get_bd_ports pl_clk]
connect_bd_net [get_bd_pins processing_system7_0/FCLK_CLK0] [get_bd_ports pl_clk]

create_bd_port -dir O -from 0 -to 0 pl_resetn
connect_bd_net [get_bd_pins rst_ps7_0_100M/peripheral_aresetn] [get_bd_ports pl_resetn]

validate_bd_design
save_bd_design

puts ""
puts "ps_ctrl created."
puts "Next:"
puts "  1. Sources -> ps_ctrl -> Create HDL Wrapper -> Let Vivado manage wrapper"
puts "  2. Add recovery/ps_tpu_top.sv"
puts "  3. Set ps_tpu_top as top"
puts "  4. Do NOT use constraints/zedboard_dfx_demo.xdc in this PS project"
