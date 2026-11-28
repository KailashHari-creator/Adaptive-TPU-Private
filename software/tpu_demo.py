"""Exercise all three precisions over UART and compare each result with Python."""

import argparse

from tpu_client import Tensor, TpuClient


def run_demo(client):
    info = client.info()
    if info.isolated or info.installed_partials != (8, 16, 32):
        raise RuntimeError(f"Load the ELF with all three partials and release the RP: {info}")
    print(f"Initial board state: {info}")

    m, k, n = 9, 11, 7
    for bits, peak in ((8, 101), (16, 1001), (32, 100001), (8, 101)):
        a = [(i % 9) - 4 for i in range(2 * m * k)]
        a[0] = -peak
        b = [(i % 7) - 3 for i in range(k * n)]
        b[0] = peak
        result = client.matmul(Tensor((2, m, k), a), Tensor((k, n), b))
        expected = [
            sum(a[(batch * m + row) * k + q] * b[q * n + col] for q in range(k))
            for batch in range(2) for row in range(m) for col in range(n)
        ]
        if (result.data != expected or result.shape != (2, m, n)
                or result.precision != bits):
            raise RuntimeError(f"INT{bits} demo failed, board selected INT{result.precision}")
        print(f"INT{bits} {result.tile_side}x{result.tile_side}: {result.shape}, "
              f"switch {result.switch_us} us, accelerator {result.accelerator_us} us, "
              f"UART round trip {result.elapsed_seconds:.3f} s PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="USB-UART port, e.g. COM5 or /dev/ttyACM0")
    args = parser.parse_args()
    with TpuClient.open(args.port) as client:
        run_demo(client)


if __name__ == "__main__":
    main()
