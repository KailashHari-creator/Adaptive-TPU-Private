# Tiled matrix multiplication on ZedBoard

The Vitis console computes `C = A × B` for row-major matrices
`A[M][K]` and `B[K][N]`. The active reconfigurable module (RM) sets
the operand precision and tile side.

| RM ID | Operand precision | Tile side |
|---|---|---:|
| 0 | Signed INT8 | 8 |
| 1 | Signed INT16 | 4 |
| 2 | Signed INT32 | 2 |

For each output tile, the ARM loads two square operand tiles into the
FPGA and reads back their hardware product. It repeats this along
`K`, adding each partial product into the same output tile. The
firmware zero-pads all three dimensions at the matrix edges and copies
only in-bounds output elements to `C`. The number of hardware runs is
`ceil(M/T) × ceil(N/T) × ceil(K/T)` for tile side `T`.

The static shell toggles result metadata bit 19 on every accepted host
START. The firmware waits for that toggle and DONE before reading the
result buffer. The shell recognizes a single START per GPIO assertion.
The result path sign-extends the complete 65-bit FPGA tile result and
the ARM accumulates and prints signed 96-bit values.

For automatic selection and reconfiguration from Python, see the [TPU runtime](tpu-runtime.md).

## Build and run

1. Create a Vivado 2020.1 ZedBoard project targeting `xc7z020clg484-1`.
   Source `scripts/setup_matrix_project.tcl` in the Tcl console.
2. Set `u_tpu_rp` as the DFX partition and build the full INT8 image and
   all three partial images against the updated matrix shell. Export the
   matching XSA. Program the updated full image before using any of these
   partials.
3. Create a Vitis standalone application and use
   `software/pcap_matrix_console.c` as its application source. For larger
   UART inputs, size the Vitis linker heap in DDR to fit the two operands
   and the output. Their payload requires
   `4 × M × K + 4 × K × N + 12 × M × N` bytes.
4. Run the application and use `p` to confirm the active RM. In each
   precision, run `m` for the original single-tile check and `v` for
   the rectangular multi-tile CPU comparison. The INT32 `v` case
   exercises values on both sides of the signed 64-bit range. For manual
   DFX, isolate with `i`, program the matching partial, then release with
   `r`. To use the existing INT32 PCAP command, rebuild the matching BIN
   with `scripts/pcap_convert_int32_template.tcl`, set its actual byte
   size in the firmware, and stage it at `0x10000000` before pressing `3`.

See the [lab bring-up and recovery steps](zedboard-lab-bringup.md) for
commands for XSA export, JTAG and INT32 PCAP staging.

## Enter your own matrices

Press `g` and enter positive dimensions as `M K N`. Enter `M × K`
signed decimal integers for A, then `K × N` for B. Separate integers
with whitespace, and press Enter after the final value. Enter data in
the range of the active precision. Matrix dimensions are limited by the
firmware's address space and the configured heap.

The following example works in all three modes. Send each block when
the corresponding prompt appears.

```text
2 3 2
```

```text
1 2 3
4 5 6
```

```text
7 8
9 10
11 12
```

```text
C =
[ 58, 64 ]
[ 139, 154 ]
```
