# Adaptive Precision TPU on Zynq-7000

Precision-adaptive systolic TPU prototype targeting the **ZedBoard / XC7Z020-CLG484-1**.

A single Dynamic Function eXchange (DFX) reconfigurable partition hosts different systolic fabrics depending on operand precision:

| RM | Precision | Array | PEs | OOC LUT | OOC FF | OOC DSP |
|---|---:|---:|---:|---:|---:|---:|
| RM_INT8_8X8 | INT8 | 8×8 | 64 | 7091 | 7317 | 0 |
| RM_INT16_4X4 | INT16 | 4×4 | 16 | 519 | 1450 | 16 |
| RM_INT32_2X2 | INT32 | 2×2 | 4 | 668 | 927 | 16 |

## Status

### Completed
- Parameterized PE, array and matrix-multiply core.
- Common DFX interface through `dfx_rm_adapter.sv`.
- INT8 8×8, INT16 4×4 and INT32 2×2 simulations pass.
- All three DFX configurations route successfully in one RP.
- Physical ZedBoard demo passes for all three RMs using partial reconfiguration only.

### Wednesday hardware milestone
The working sequence on ZedBoard is:

```text
Full INT8 image
RM ID 00 → BTNU → PASS
        ↓ partial reconfiguration
RM ID 01 → BTNU → PASS
        ↓ partial reconfiguration
RM ID 10 → BTNU → PASS
```

The static board logic remains loaded while only `u_tpu_rp` is replaced.

### Current work
The next milestone is Zynq PS control:

```text
ARM Cortex-A9
    │
 M_AXI_GP0
    │
 AXI control/status
    │
 static TPU controller
    │
 u_tpu_rp (DFX)
```

First goal: ARM ↔ PL control and UART visibility.  
After that: PS/PCAP-driven partial reconfiguration.

## Repository layout

```text
adaptive_rtl/                 canonical adaptive RTL
adaptive_sim/                 RTL testbenches
constraints/                  board XDC files
artifacts/
  dfx_prototype/              earlier PL-only DFX proof
  zedboard_manual_dfx/        board-tested Wednesday bitstreams
  reports/                    Vivado reports
waveforms/                    saved waveform PDFs
prod_rtl/                     legacy fixed 4×4 implementation
sim/                          legacy fixed 4×4 simulation
doc/                          project documentation
vivado/                       saved Vivado snapshots
```

## Canonical hierarchy

```text
systolic_pe
    ↓
systolic_array
    ↓
systolic_core
    ↓
dfx_rm_adapter
    ↓
rm_int8_8x8 / rm_int16_4x4 / rm_int32_2x2
```

Physical demo:

```text
zedboard_dfx_demo_top
├── u_demo_controller        static
└── u_tpu_rp                 reconfigurable partition
```

**Do not rename `u_tpu_rp`** in DFX projects.

## ZedBoard manual-DFX controls

| Signal | Meaning |
|---|---|
| BTNC | reset |
| BTNU | start test |
| SW0 | manual isolate/reset during DFX |
| LD7 | PASS |
| LD6 | FAIL |
| LD5 | BUSY |
| LD4 | READY |
| LD3 | DONE |
| LD2 | isolate/reset active |
| LD1:LD0 | RM ID: 00 INT8, 01 INT16, 10 INT32 |

The verified hardware milestone used **Vivado 2020.1** on **XC7Z020-CLG484-1 / ZedBoard**.

## Notes
- `dfx_static_top.sv` is the earlier PL-only DFX proof shell, not the preferred physical-board top.
- SW0 is a prototype isolation mechanism. A future autonomous design should use a proper DFX decoupling strategy.
- Operand memories currently live inside each RM, so operands are loaded after reconfiguration.

## Tiled matrix multiplication

See [Tiled matrix multiplication on ZedBoard](doc/matrix-tiling.md) for the matrix-shell build, Vitis console commands, and a worked UART input.
