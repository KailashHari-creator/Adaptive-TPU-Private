# Adaptive TPU runtime

The Cortex-A9 standalone C application waits for jobs over USB UART. A Python
client submits integer operands, and the board selects and verifies one of the
three DFX modules, carries out the tiling schedule and returns exact results.

| RM ID | Precision | Systolic tile |
|---|---|---|
| 0 | Signed INT8 | 8 × 8 |
| 1 | Signed INT16 | 4 × 4 |
| 2 | Signed INT32 | 2 × 2 |

The Python client scans both operands for their joint integer range and handles
batch broadcasting. The C scheduler ranks compatible modules using shape,
estimated UART and AXI work, and the cost of switching away from the resident
module. It updates its estimate for each destination after a successful switch.
These costs are heuristics. Timing returned by the board distinguishes PCAP
switching from FPGA tile execution, including AXI and accumulation. Host elapsed
time includes UART traffic and excludes the initial value-range scan.

A job uses one module. The board pulls operand tiles and retains one output tile
at a time, using signed 96-bit accumulation. The client can stream that output to
a callback. Board working memory does not grow with tensor dimensions. The API
supports positive dimensions and flattened batch counts up to INT32_MAX, vectors,
matrices, and broadcast batch dimensions. Limits also include host storage and
UART throughput.

## Store all three partials in DDR

1. Use the existing routed Vivado 2020.1 matrix design. Collect the full INT8
   bitstream and the three partials from its matching DFX runs. Reuse the
   matching XSA for the Vitis standalone application on ps7_cortexa9_0.
2. In the Vivado Tcl Console, supply the three actual partial paths from those
   runs. Convert them using the existing PCAP format:

   ~~~tcl
   set out {F:/tpu_work/export}
   file mkdir $out
   foreach {bits partial} {
       8  {F:/replace/with/the/INT8_child_partial.bit}
       16 {F:/replace/with/the/INT16_child_partial.bit}
       32 {F:/replace/with/the/INT32_child_partial.bit}
   } {
       if {![file isfile $partial]} {error "Missing partial: $partial"}
       set bin [file join $out pcap_int$bits.bin]
       write_cfgmem -force -format BIN -size 4 -interface SMAPx32 -disablebitswap \
           -loadbit [list up 0x0 $partial] $bin
   }
   ~~~

3. From the repository root, generate assembly directly into the Vitis app's
   source directory. Substitute the app path.

   ~~~text
   python software/embed_partials.py F:/vitis/tpu_app/src/partials.S F:/tpu_work/export/pcap_int8.bin F:/tpu_work/export/pcap_int16.bin F:/tpu_work/export/pcap_int32.bin
   ~~~

4. Add the updated software/pcap_matrix_console.c and generated partials.S to
   the app and define TPU_EMBED_PARTIALS in the C compiler settings. Keep the
   linker script's .rodata in PS DDR and confirm the link map puts all three
   tpu_int*_start symbols there. Set the linker stack size to at least 16 KiB
   (0x4000) for the UART frame and tile buffers. The normal Vitis ELF download loads these
   bytes alongside the program. PCAP receives each image's aligned DDR address
   and length from linker symbols. Keep the BINs at their original paths when
   rebuilding the ELF. The built ELF contains their bytes and can be moved.
5. Program the matching full INT8 image and start the ELF. Set BSP stdin/stdout
   to the board's PS UART at 115200 baud. Close PuTTY before opening the COM
   port in Python.

This stages all three images on every ELF load, without per-job XSCT downloads
or a fixed DDR address for the embedded images. DDR loses state without power.
For unattended startup, configure the board's boot image to load the full
INT8 bitstream and this ELF at power-on.

## Run a random matrix job

~~~text
py -3 software/tpu_matmul.py COM3 9 11 7 --bits 8 --seed 42 --trace-tiles --verify
~~~

The three dimensions are M, K, N for A(M × K) and B(K × N). The script
prints the actual signed input width, minimum supported input precision,
array selected by the board, tile counts, timings and output matrix.
Use --show-inputs to print A and B and --trace-tiles to show the
zero-based matrix slices that contribute to each C tile. Use --bits 16
or --bits 32 to generate random operands that require those classes.
The existing scheduler can choose a wider resident array for a small
job if switching would cost more. Use --verify for an exact Python comparison.

## Run the demo

~~~text
python -m pip install pyserial
python software/tpu_demo.py COM5
~~~

The demo makes the scheduler select INT8, INT16, INT32 and INT8, checks every
result against Python integers, and prints the selected array and times. Set COM5
to the actual ZedBoard USB-UART port. Open the connection once for multiple jobs.

~~~python
from tpu_client import Tensor, TpuClient

with TpuClient.open("COM5") as tpu:
    print(tpu.info())
    result = tpu.matmul(Tensor((2, 3), [1, 2, 3, 4, 5, 6]),
                        Tensor((3, 2), [7, 8, 9, 10, 11, 12]))
    print(result.shape, result.data)  # (2, 2), [58, 64, 139, 154]
~~~

Import from the software directory. Input data can be any stable indexable
row-major sequence. Use on_tile(batch_coords, row, col, rows, cols, values) to
write output to a backing store without allocating the full output in Python.
Commit callback output only after matmul returns successfully.

## UART API v1

Newline-delimited ASCII at 115200 8N1. The leading blank line sent before each
request lets the receiver recover from an abandoned partial frame. Each
connection supports one in-flight job.

| Frame | Sent by | Fields |
|---|---|---|
| @INFO | Client | none |
| @INFO | Board | version, active RM ID, installed image bitmask, isolated flag |
| @MATMUL | Client | M K N flattened_batches min_value max_value |
| @RUN | Board | selected RM ID, physical tile side |
| @TILE | Board | batch row col inner valid_rows valid_depth valid_cols |
| @DATA | Client | valid A elements in row-major order, then valid B elements |
| @OUT | Board | batch row col valid_rows valid_cols, followed by the exact values |
| @OK | Board | switch microseconds, accelerator microseconds |
| @ERR | Board | reason |
| @CANCEL | Client | sent in place of a requested @DATA frame |

The server validates tile values against the declared range. If PCAP fails
or the new RM ID cannot be verified, the job fails and the partition stays
isolated. Reprogram the matching full image and relaunch the ELF to recover.

Run `python3 tests/test_uart_api.py` on Linux or WSL with GCC to exercise the
real C scheduler and Python protocol against mocked GPIO, PCAP and UART.
