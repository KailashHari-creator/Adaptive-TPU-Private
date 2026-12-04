# Adaptive TPU Recovery Kit — 25 Sep 2026

This recovery kit was generated from private repository commit:

`4dfad412c3eb24b1165fe2cdbf078263cc9806d4`

Branch used for the recovery bundle:

`recovery-kit-2026-09-25`

The committed repository snapshot predates the latest PS-controlled DFX/PCAP lab work. Therefore the files under `recovery/` are explicitly reconstructed from the verified lab session and kept separate from the original committed RTL.

## What is already proven

### Parameterized RTL / simulation

- INT8: 8x8 array, 64 PEs, 32-bit accumulators
- INT16: 4x4 array, 16 PEs, 48-bit accumulators
- INT32: 2x2 array, 4 PEs, 65-bit result path
- Common DFX interface through `dfx_rm_adapter.sv`
- RM IDs:
  - `00` = INT8 / 8x8
  - `01` = INT16 / 4x4
  - `10` = INT32 / 2x2

### Known-good board milestone

The repository already contains the original button/LED ZedBoard DFX implementation. It has been physically demonstrated with:

- full INT8 image
- INT16 partial image
- INT32 partial image
- all three deterministic self-tests passing

If tomorrow's PS reconstruction becomes time-consuming, THIS is the safe fallback demo.

### Known-good PS + DFX milestone

The newer lab build used Zynq PS + AXI GPIO + the same DFX RP. It was physically demonstrated with:

- ARM program alive over UART
- INT8 test -> PASS
- partial JTAG DFX to INT16 while PS/UART stayed alive -> PASS
- partial JTAG DFX to INT32 while PS/UART stayed alive -> PASS

Expected status values:

| RM | Idle/ready | After test |
|---|---:|---:|
| INT8 8x8 | `0x04` | `0x34` |
| INT16 4x4 | `0x05` | `0x35` |
| INT32 2x2 | `0x06` | `0x36` |

The reliable Vitis program for that demo is:

`recovery/vitis/ps_dfx_console_known_good.c`

## Fastest route for tomorrow's demo

There are two independent demo paths.

### Path A — safest fallback: original button/LED DFX

Use the original RTL:

- `adaptive_rtl/dfx_demo_controller.sv`
- `adaptive_rtl/dfx_rm_adapter.sv`
- `adaptive_rtl/rm_int8_8x8.sv`
- `adaptive_rtl/rm_int16_4x4.sv`
- `adaptive_rtl/rm_int32_2x2.sv`
- `adaptive_rtl/systolic_core.sv`
- `adaptive_rtl/systolic_array.sv`
- `adaptive_rtl/systolic_pe.sv`
- `adaptive_rtl/zedboard_dfx_demo_top.sv`
- `constraints/zedboard_dfx_demo.xdc`

The original repository also contains a previously archived Vivado project under:

`vivado/manual_dfx/`

and previously generated board bitstreams under:

`artifacts/zedboard_manual_dfx/`

If the files are available directly from GitHub, those are your immediate fallback.

### Path B — recommended presentation demo: PS-controlled live DFX

Create a NEW Vivado 2020.1 project:

- Part: `xc7z020clg484-1`
- Board: ZedBoard / `digilentinc.com:zedboard:part0:1.1`

Add these design sources:

`adaptive_rtl/dfx_demo_controller.sv`
`adaptive_rtl/dfx_rm_adapter.sv`
`adaptive_rtl/rm_int8_8x8.sv`
`adaptive_rtl/rm_int16_4x4.sv`
`adaptive_rtl/rm_int32_2x2.sv`
`adaptive_rtl/systolic_core.sv`
`adaptive_rtl/systolic_array.sv`
`adaptive_rtl/systolic_pe.sv`
`recovery/ps_tpu_top.sv`

Do NOT add `constraints/zedboard_dfx_demo.xdc` to the PS-controlled project. The PS top exposes only DDR and FIXED_IO; those pins come from the Zynq board preset.

## Recreate the PS block design

The quickest method is to run:

`source recovery/create_ps_ctrl_bd.tcl`

in the Vivado Tcl Console.

If doing it manually, create block design `ps_ctrl`:

1. Add ZYNQ7 Processing System.
2. Apply the ZedBoard preset.
3. Add AXI GPIO and enable dual channel.
4. Channel 1 = 8-bit output from PS to PL.
5. Channel 2 = 8-bit input from PL to PS.
6. Run AXI connection automation to PS `M_AXI_GP0`.
7. Expose:
   - channel 1 output as `ps_command[7:0]`
   - channel 2 input as `pl_status[7:0]`
8. Expose `processing_system7_0/FCLK_CLK0` as `pl_clk` at 100 MHz.
9. Expose `rst_ps7_0_100M/peripheral_aresetn` as `pl_resetn[0:0]`.
10. Create HDL wrapper named `ps_ctrl_wrapper`.
11. Set `ps_tpu_top` as top.

The reconstructed top assumes this wrapper interface:

```verilog
module ps_ctrl_wrapper(
 DDR_addr[14:0], DDR_ba[2:0], DDR_cas_n, DDR_ck_n, DDR_ck_p,
 DDR_cke, DDR_cs_n, DDR_dm[3:0], DDR_dq[31:0],
 DDR_dqs_n[3:0], DDR_dqs_p[3:0], DDR_odt, DDR_ras_n,
 DDR_reset_n, DDR_we_n,
 FIXED_IO_ddr_vrn, FIXED_IO_ddr_vrp, FIXED_IO_mio[53:0],
 FIXED_IO_ps_clk, FIXED_IO_ps_porb, FIXED_IO_ps_srstb,
 pl_clk,
 pl_resetn[0:0],
 pl_status_tri_i[7:0],
 ps_command_tri_o[7:0]
);
```

## First prove PS control WITHOUT DFX

Before enabling DFX:

1. Synthesize.
2. Implement.
3. Generate bitstream.
4. File -> Export -> Export Hardware; include bitstream.
5. Launch Vitis 2020.1.
6. Create a standalone application for `ps7_cortexa9_0`.
7. Replace the source with:
   `recovery/vitis/ps_dfx_console_known_good.c`
8. Build.
9. Program the full FPGA image.
10. Launch the application on hardware.
11. PuTTY: 115200, 8-N-1, no flow control.

Expected:

`p` -> `0x04`, RM ID 0, READY 1

`t` -> `0x34`, PASS 1, FAIL 0

Only after this works, enable DFX.

## Recreate the DFX setup

Enable Dynamic Function eXchange and mark this exact hierarchy instance as the RP:

`u_tpu_rp`

Partition Definition:

`TPU_COMPUTE_RP`

Reconfigurable Modules:

- `RM_INT8_8X8` -> `rm_int8_8x8`
- `RM_INT16_4X4` -> `rm_int16_4x4`
- `RM_INT32_2X2` -> `rm_int32_2x2`

Configurations:

- `CONFIG_INT8` -> `RM_INT8_8X8`
- `CONFIG_INT16` -> `RM_INT16_4X4`
- `CONFIG_INT32` -> `RM_INT32_2X2`

Implementation runs should become approximately:

```
impl_1             CONFIG_INT8
child_0_impl_1     CONFIG_INT16
child_1_impl_1     CONFIG_INT32
```

## PBlock

Use the same large lower-row RP floorplan used in the working demo:

- lower clock-region row across X0Y0 + X1Y0
- avoid the extreme I/O columns
- enough capacity for the INT8 RM

Previous successful region was about:

- 21-22k LUT
- 43-45k FF
- about 100 DSP

The INT8 RM was roughly:

- 7091 LUT
- 7317 FF
- 0 DSP

INT16 and INT32 were much smaller in LUT count.

If Vivado reports:

`HDPR-30 Missing PBLOCK On Reconfigurable Cell`

confirm that the PBlock's Cells list contains `u_tpu_rp`, then save constraints.

If Vivado reports:

`HDPR-66 ... Pblock ... overlap`

delete the stale duplicate PBlock; keep only one PBlock assigned to `u_tpu_rp`.

Run all three implementations and generate bitstreams.

## IMPORTANT: use Tcl for partial programming

In Vivado 2020.1 the Hardware Manager GUI was unreliable for these partial files.

Known-good procedure:

1. In UART console type `i` to isolate/reset the RP.
2. Vivado Hardware Manager Tcl:

```tcl
set partial "C:/FULL/PATH/u_tpu_rp_RM_INT16_4X4_partial.bit"

create_hw_bitstream \
    -hw_device [current_hw_device] \
    -detect_partial \
    $partial

program_hw_devices [current_hw_device]
```

3. UART console:
   - `r`
   - `p`
   - `t`

INT16 should report `0x05` idle and `0x35` after PASS.

Repeat with INT32. It should report `0x06` idle and `0x36` after PASS.

That is the strongest currently reliable demo: ARM + UART + AXI remain alive while the FPGA RP changes from 64 INT8 PEs to 16 INT16 PEs to 4 INT32 PEs.

## PCAP work — experimental, NOT required for tomorrow's reliable demo

The PCAP work got as far as:

- ARM initializes XDcfg / DevC
- a partial configuration BIN is staged at DDR `0x10000000`
- DevC DMA reports completion
- `D_P_DONE` is observed

Last console output included approximately:

```
Address : 0x10000000
Bytes   : 2555312
Words   : 638828
DMA_DONE received
*** PCAP PARTIAL RECONFIGURATION COMPLETE ***
```

However the hardware still reported:

`0x04 / RM ID 0`

instead of INT32 `0x06 / RM ID 2`.

Therefore do NOT present PCAP as completed yet.

The next exact diagnostic is:

```tcl
connect
targets -set -filter {name =~ "*Cortex-A9*#0"}
stop
mrd 0x10000000 40
con
```

Check whether the staged stream contains the sync word:

`AA995566`

or byte-swapped:

`665599AA`

The experimental C checkpoint is:

`recovery/vitis/pcap_console_experimental.c`

To regenerate the PCAP-format BIN from a known-good partial BIT:

```tcl
write_cfgmem \
    -force \
    -format BIN \
    -interface SMAPx32 \
    -disablebitswap \
    -loadbit "up 0x0 C:/PATH/u_tpu_rp_RM_INT32_2X2_partial.bit" \
    C:/PATH/pcap_int32.bin
```

Then verify:

```tcl
file size C:/PATH/pcap_int32.bin
expr {[file size C:/PATH/pcap_int32.bin] % 4}
```

The modulo result must be `0`.

## What to show tomorrow if time runs out

A substantial demo already exists even without finishing PCAP:

1. Explain the fixed-resource precision-adaptive idea.
2. Show the three simulated configurations.
3. Show the common RM interface.
4. Show Vivado DFX floorplan/PBlock.
5. Show all three routed configurations.
6. Run ARM UART console.
7. Run INT8 self-test -> PASS.
8. Isolate.
9. Tcl-load INT16 partial.
10. Release -> RM ID changes to 1 -> PASS.
11. Isolate.
12. Tcl-load INT32 partial.
13. Release -> RM ID changes to 2 -> PASS.
14. Point out that ARM/UART/static logic never restarted.

That already proves runtime replacement of the actual compute fabric.

## Repository provenance

Original source files in this bundle come from:

`KailashHari-creator/Adaptive-TPU-Private`

commit:

`4dfad412c3eb24b1165fe2cdbf078263cc9806d4`

Files under `recovery/` were reconstructed from the subsequent verified lab session so they are intentionally labeled separately rather than silently presented as committed source.
