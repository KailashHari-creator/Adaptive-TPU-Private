"""Generate two random matrices, multiply them on the ZedBoard, and print the result."""

import argparse
import random

from tpu_client import INT32_MAX, PRECISIONS, Tensor, TpuClient, TpuError


def positive_dimension(text):
    try:
        dimension = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a positive integer") from None
    if not 1 <= dimension <= INT32_MAX:
        raise argparse.ArgumentTypeError(f"expected a dimension between 1 and {INT32_MAX}")
    return dimension


def random_operands(m, k, n, bits, seed):
    rng = random.Random(seed)
    lower = -(1 << (bits - 1))
    upper = (1 << (bits - 1)) - 1
    a = [rng.randint(lower, upper) for _ in range(m * k)]
    b = [rng.randint(lower, upper) for _ in range(k * n)]

    if bits > PRECISIONS[0]:
        # Make even a 1x1 job require the requested input class.
        # The board still decides which eligible array actually runs it.
        narrower = PRECISIONS[PRECISIONS.index(bits) - 1]
        limit = 1 << (narrower - 1)
        a[0] = (rng.randint(lower, -limit - 1) if rng.randrange(2) == 0
                else rng.randint(limit, upper))
    return Tensor((m, k), a), Tensor((k, n), b)


def intervals(length, tile):
    for start in range(0, length, tile):
        yield start, min(start + tile, length)


def tile_count(length, tile):
    return (length + tile - 1) // tile


def print_tiling(m, k, n, tile, trace):
    row_tiles, col_tiles, k_tiles = (tile_count(d, tile) for d in (m, n, k))
    launches = row_tiles * col_tiles * k_tiles
    print(f"Tiling: ceil({m}/{tile}) rows x ceil({n}/{tile}) columns "
          f"x ceil({k}/{tile}) K chunks = {row_tiles} x {col_tiles} x {k_tiles}")
    print(f"Output tiles: {row_tiles * col_tiles}; "
          f"FPGA launches: {launches} ({k_tiles} K chunks per output tile)")
    edges = (m - (row_tiles - 1) * tile, n - (col_tiles - 1) * tile,
             k - (k_tiles - 1) * tile)
    print(f"Last tile extents (rows, columns, K): {edges}; "
          f"unused operand positions are zero-padded to {tile} x {tile}.")
    if trace:
        print("Tile schedule (zero-based, end-exclusive slices):")
        for row, row_end in intervals(m, tile):
            for col, col_end in intervals(n, tile):
                print(f"  C[{row}:{row_end}, {col}:{col_end}]")
                for inner, inner_end in intervals(k, tile):
                    print(f"    += A[{row}:{row_end}, {inner}:{inner_end}]"
                          f" @ B[{inner}:{inner_end}, {col}:{col_end}]")


def print_matrix(name, rows, cols, data):
    print(f"{name} ({rows} x {cols}):")
    for row in range(rows):
        print("  [" + ", ".join(map(str, data[row * cols:(row + 1) * cols])) + "]")


def verify_result(a, b, result):
    m, k = a.shape
    _, n = b.shape
    for row in range(m):
        for col in range(n):
            expected = sum(a.data[row * k + q] * b.data[q * n + col] for q in range(k))
            actual = result.data[row * n + col]
            if actual != expected:
                raise TpuError(f"C[{row}, {col}]: board returned {actual}, Python expected {expected}")
    print(f"CPU reference: PASS ({m * n}/{m * n} values)")


def run_job(client, args, seed):
    m, k, n = args.m, args.k, args.n
    a, b = random_operands(m, k, n, args.bits, seed)
    low = min(min(a.data), min(b.data))
    high = max(max(a.data), max(b.data))
    width = max(1, (~low).bit_length() + 1 if low < 0 else 1,
                high.bit_length() + 1 if high >= 0 else 1)
    input_bits = next(bits for bits in PRECISIONS if width <= bits)
    print(f"Job: A({m} x {k}) @ B({k} x {n}); random seed {seed}")
    print(f"Recognized input range: [{low}, {high}] needs {width} signed bits "
          f"(smallest supported precision: INT{input_bits})")
    if args.show_inputs:
        print_matrix("A", m, k, a.data)
        print_matrix("B", k, n, b.data)

    result = client.matmul(a, b)
    if result.shape != (m, n) or result.data is None or len(result.data) != m * n:
        raise TpuError("The board returned an unexpected output shape or element count")
    tile = result.tile_side
    print(f"Board selection: INT{result.precision} systolic array ({tile} x {tile})")
    print_tiling(m, k, n, tile, args.trace_tiles)
    print(f"PCAP switch: {result.switch_us / 1000:.3f} ms; "
          f"accelerator (including AXI): {result.accelerator_us / 1000:.3f} ms; "
          f"UART round trip: {result.elapsed_seconds * 1000:.3f} ms")
    print_matrix("C", m, n, result.data)
    if args.verify:
        verify_result(a, b, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="USB UART device, e.g. COM3")
    parser.add_argument("m", type=positive_dimension, help="rows of A")
    parser.add_argument("k", type=positive_dimension, help="columns of A and rows of B")
    parser.add_argument("n", type=positive_dimension, help="columns of B")
    parser.add_argument("--bits", type=int, choices=PRECISIONS, default=8,
                        help="random input precision class (default: 8)")
    parser.add_argument("--seed", type=int, help="seed to reproduce the generated matrices")
    parser.add_argument("--show-inputs", action="store_true", help="print the generated A and B")
    parser.add_argument("--trace-tiles", action="store_true", help="print each tile's matrix slices")
    parser.add_argument("--verify", action="store_true", help="compare with exact Python matmul")
    args = parser.parse_args()
    seed = args.seed if args.seed is not None else random.SystemRandom().getrandbits(32)

    try:
        with TpuClient.open(args.port) as client:
            run_job(client, args, seed)
    except ModuleNotFoundError as exc:
        if exc.name != "serial":
            raise
        parser.exit(1, "Install pyserial with: python -m pip install pyserial\n")
    except (OSError, TpuError) as exc:
        parser.exit(1, f"TPU job failed: {exc}\n")


if __name__ == "__main__":
    main()
