# Vivado 2020.1 - create ps_ctrl block design for the full-matrix Adaptive TPU.
# Run inside a fresh ZedBoard project targeting xc7z020clg484-1.

if {[llength [get_bd_designs -quiet ps_ctrl]] != 0} {
    puts "ERROR: ps_ctrl already exists. Delete/rename it before rerunning this script."
    return
}

create_bd_design ps_ctrl

create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 processing_system7_0
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config {make_external "FIXED_IO, DDR" apply_board_preset "1" Master "Disable" Slave "Disable"} \
    [get_bd_cells processing_system7_0]

# Existing command/status AXI GPIO.
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_0
set_property -dict [list \
    CONFIG.C_GPIO_WIDTH {8} \
    CONFIG.C_ALL_OUTPUTS {1} \
    CONFIG.C_IS_DUAL {1} \
    CONFIG.C_GPIO2_WIDTH {8} \
    CONFIG.C_ALL_INPUTS_2 {1}] [get_bd_cells axi_gpio_0]

# Matrix data/control AXI GPIO: 32-bit data + 16-bit control, both PS->PL.
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_1
set_property -dict [list \
    CONFIG.C_GPIO_WIDTH {32} \
    CONFIG.C_ALL_OUTPUTS {1} \
    CONFIG.C_IS_DUAL {1} \
    CONFIG.C_GPIO2_WIDTH {16} \
    CONFIG.C_ALL_OUTPUTS_2 {1}] [get_bd_cells axi_gpio_1]

# Result data AXI GPIO: two 32-bit PL->PS channels.
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_2
set_property -dict [list \
    CONFIG.C_GPIO_WIDTH {32} \
    CONFIG.C_ALL_INPUTS {1} \
    CONFIG.C_IS_DUAL {1} \
    CONFIG.C_GPIO2_WIDTH {32} \
    CONFIG.C_ALL_INPUTS_2 {1}] [get_bd_cells axi_gpio_2]

# Result metadata AXI GPIO: one 32-bit PL->PS channel.
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_3
set_property -dict [list \
    CONFIG.C_GPIO_WIDTH {32} \
    CONFIG.C_ALL_INPUTS {1} \
    CONFIG.C_IS_DUAL {0}] [get_bd_cells axi_gpio_3]

# Connect all AXI GPIO slaves to the Zynq GP0 master.
foreach g {axi_gpio_0 axi_gpio_1 axi_gpio_2 axi_gpio_3} {
    apply_bd_automation -rule xilinx.com:bd_rule:axi4 \
        -config {Master "/processing_system7_0/M_AXI_GP0" Clk "Auto"} \
        [get_bd_intf_pins ${g}/S_AXI]
}

# Explicitly named PL-side ports so the generated wrapper matches ps_tpu_top.sv.
create_bd_port -dir O -from 7  -to 0 ps_command
connect_bd_net [get_bd_pins axi_gpio_0/gpio_io_o] [get_bd_ports ps_command]

create_bd_port -dir I -from 7  -to 0 pl_status
connect_bd_net [get_bd_ports pl_status] [get_bd_pins axi_gpio_0/gpio2_io_i]

create_bd_port -dir O -from 31 -to 0 host_data
connect_bd_net [get_bd_pins axi_gpio_1/gpio_io_o] [get_bd_ports host_data]

create_bd_port -dir O -from 15 -to 0 host_ctrl
connect_bd_net [get_bd_pins axi_gpio_1/gpio2_io_o] [get_bd_ports host_ctrl]

create_bd_port -dir I -from 31 -to 0 host_result_lo
connect_bd_net [get_bd_ports host_result_lo] [get_bd_pins axi_gpio_2/gpio_io_i]

create_bd_port -dir I -from 31 -to 0 host_result_hi
connect_bd_net [get_bd_ports host_result_hi] [get_bd_pins axi_gpio_2/gpio2_io_i]

create_bd_port -dir I -from 31 -to 0 host_result_meta
connect_bd_net [get_bd_ports host_result_meta] [get_bd_pins axi_gpio_3/gpio_io_i]

# PL clock and active-low reset.
create_bd_port -dir O -type clk pl_clk
set_property CONFIG.FREQ_HZ 100000000 [get_bd_ports pl_clk]
connect_bd_net [get_bd_pins processing_system7_0/FCLK_CLK0] [get_bd_ports pl_clk]

create_bd_port -dir O -from 0 -to 0 pl_resetn
connect_bd_net [get_bd_pins rst_ps7_0_100M/peripheral_aresetn] [get_bd_ports pl_resetn]

validate_bd_design
save_bd_design

puts ""
puts "ps_ctrl matrix block design created successfully."
puts "AXI GPIO mapping:"
puts "  axi_gpio_0 = command/status"
puts "  axi_gpio_1 = host_data/host_ctrl"
puts "  axi_gpio_2 = result_lo/result_hi"
puts "  axi_gpio_3 = result_meta"
