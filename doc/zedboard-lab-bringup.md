# ZedBoard lab bring-up

Use Vivado and Vitis 2020.1. Keep the routed INT8 parent and its INT8,
INT16 and INT32 partials together. When sharing a build, capture its
Pblock XDC and exact bitstream sizes from that Vivado project.

## Start the tools with free temporary space

On a Windows lab PC with a full system drive, open Command Prompt and
run the following. Use a drive with enough free space for the project,
scratch files, exports and Vitis workspace.

```bat
mkdir F:\tpu_work\tmp
mkdir F:\tpu_work\export
set "TEMP=F:\tpu_work\tmp"
set "TMP=F:\tpu_work\tmp"
cd /d F:\tpu_work
call "C:\Xilinx\Vivado\2020.1\bin\vivado.bat"
```

Launch Vitis from a Command Prompt with the same TEMP/TMP values and
put the Vitis workspace on F:.

## Check Vivado and JTAG

- If synthesis reports a missing `ps_ctrl_wrapper`, rerun
  `scripts/setup_matrix_project.tcl` in the project Tcl Console.
  Confirm the wrapper under `ps_tpu_top`, then reset and rerun synthesis.
- Keep `u_tpu_rp` assigned to one reconfigurable Pblock. If implementation
  reports illegal clock tiles or partition-pin congestion, check the
  Pblock's derived ranges and site utilization. Reserve room for static
  PS/AXI logic and include SLICE, DSP48, RAMB18 and RAMB36 resource ranges
  where present. Save any revised constraints before rerunning the INT8
  parent and its children.
- Power the board and connect a data cable to **J17 USB-JTAG**. In
  Hardware Manager, `connect_hw_server -url localhost:3121` followed by
  `get_hw_targets` distinguishes a server failure from an undetected
  JTAG cable. Open the target and look for `xc7z020` in `get_hw_devices`.

## Export and check the hardware handoff

After the INT8 parent finishes bitstream generation, open its
implemented design and run in Vivado Tcl:

```tcl
write_hw_platform -fixed -include_bit -force -file {F:/tpu_work/export/tpu_int8_parent.xsa}
```

Then check the new XSA in Vitis XSCT:

```tcl
hsi::open_hw_design {F:/tpu_work/export/tpu_int8_parent.xsa}
hsi::get_cells -filter {IP_TYPE == PROCESSOR}
```

Expect `ps7_cortexa9_0`. Use it in a standalone Vitis domain, build
`software/pcap_matrix_console.c`, and launch the app on hardware. In
PuTTY use 115200 baud, 8N1 and no flow control. Press `p` for RM ID 0,
then `v` for a CPU-checked tiled test.

If HSI fails to open the XSA, inspect the archive for a nonempty
`ps_ctrl.hwh` and metadata. A previous failed export contained empty
handoff entries and a truncated bitstream. Confirm space and write
access on the project, temporary and export drives, regenerate the BD
output products if needed, and export again. A fixed XSA can also be
exported without `-include_bit` for the Vitis platform. Program the full
INT8 image separately in that case.

## Switch to INT32 from DDR

List individual partial bitstreams in the Vivado project Tcl Console:

```tcl
foreach run [get_runs] {
    set dir [get_property DIRECTORY $run]
    foreach bit [glob -nocomplain -directory $dir -- *_partial.bit] {
        puts "$run -> $bit"
    }
}
```

Pick the partial from the child configuration assigned to
`RM_INT32_2X2`. Set `int32_partial` to the resulting file and run the
converter. Adjust the checkout path in the `source` command as needed.

```tcl
set int32_partial {F:/path/to/the/INT32_child_partial.bit}
set int32_bin {F:/tpu_work/export/pcap_int32.bin}
source {F:/Adaptive_TPU_Tiling/scripts/pcap_convert_int32_template.tcl}
```

Compare the reported byte count with `INT32_PARTIAL_SIZE` in the
firmware. If it differs, update the constant, rebuild and relaunch the
app before staging the BIN. Ensure the staging address falls outside
the app's memory sections and heap.

With the app idle in its UART menu, select Cortex-A9 core 0 in XSCT,
pause it, download the BIN to DDR and resume. If XSCT is already
connected to the target, start at `targets`.

```tcl
connect -url tcp:127.0.0.1:3121
targets -set -filter {name =~ "*Cortex-A9*#0"}
stop
dow -data {F:/tpu_work/export/pcap_int32.bin} 0x10000000
con
```

In PuTTY press `3`, then `p`. Confirm RM ID 2 and press `v` to
compare the tiled INT32 output with the CPU. DDR staging is volatile
and must be repeated after power cycling.

For direct JTAG reconfiguration, press `i` in PuTTY, set `partial` in
Vivado to the matching INT32 partial, and source
`scripts/program_partial_template.tcl` with the FPGA target open.
After programming succeeds, press `r`, `p`, and `v`.
