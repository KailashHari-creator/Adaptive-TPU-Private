import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "software"))

from embed_partials import generate
from tpu_client import Tensor, TpuClient, TpuError
from tpu_demo import run_demo


class PipeTransport:
    def __init__(self, executable, **env):
        self.process = subprocess.Popen(
            [executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, env={**os.environ, **env},
        )
        self.pending = bytearray()

    def write(self, data):
        self.process.stdin.write(data)
        return len(data)

    def readline(self, size):
        until = monotonic() + 1
        while b"\n" not in self.pending and len(self.pending) < size:
            if not select.select([self.process.stdout], [], [], max(0, until - monotonic()))[0]:
                break
            data = self.process.stdout.read(4096)
            if not data:
                raise EOFError("Mock board exited")
            self.pending.extend(data)
        newline = self.pending.find(b"\n")
        count = min(size, newline + 1 if newline >= 0 else len(self.pending))
        result = bytes(self.pending[:count])
        del self.pending[:count]
        return result

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=5)
        stderr = self.process.stderr.read().decode()
        assert self.process.returncode == 0 and "runtime error" not in stderr, stderr
        self.process.stderr.close()
        self.process.stdout.close()


def test(executable):
    with TpuClient(PipeTransport(executable)) as client:
        run_demo(client)

        a = Tensor((5,), [-(1 << 31)] * 5)
        result = client.matmul(a, a)
        assert result.shape == () and result.data == [5 * (1 << 62)]

        a = Tensor((2, 1, 3, 5), list(range(30)))
        b = Tensor((1, 3, 5, 2), list(range(30)))
        expected = [
            sum(a.data[(x * 3 + row) * 5 + k] * b.data[(y * 5 + k) * 2 + col]
                for k in range(5))
            for x in range(2) for y in range(3) for row in range(3) for col in range(2)
        ]
        output = [None] * len(expected)

        def save(coords, row, col, rows, cols, values):
            x, y = coords
            for i in range(rows):
                for j in range(cols):
                    output[((x * 3 + y) * 3 + row + i) * 2 + col + j] = values[i * cols + j]

        result = client.matmul(a, b, on_tile=save)
        assert result.shape == (2, 3, 3, 2) and result.data is None and output == expected

        client._write("@MATMUL 1 1 1 1 0 1")
        assert client._receive()[0] == "@RUN"
        assert client._receive()[0] == "@TILE"
        client._write("@DATA 2 1")
        try:
            client._receive()
        except TpuError as error:
            assert "invalid_tile_payload" in str(error)
        else:
            raise AssertionError("Out-of-range tile accepted")
        assert client.info().active_bits in (8, 16, 32)

    for error in ("TPU_TEST_PCFAIL", "TPU_TEST_WRONG_RM"):
        with TpuClient(PipeTransport(executable, **{error: "1"})) as client:
            try:
                client.matmul(Tensor((1,), [100000]), Tensor((1,), [1]))
            except TpuError as exc:
                assert "reconfiguration_failed" in str(exc)
            else:
                raise AssertionError("Invalid configuration accepted")
            assert client.info().isolated


def main():
    with tempfile.TemporaryDirectory(prefix="tpu uart ") as directory:
        output = Path(directory)
        images = [output / f"int{bits}.bin" for bits in (8, 16, 32)]
        for rm, image in enumerate(images):
            image.write_bytes(bytes((rm, 0, 0, 0)))
        assembly = output / "partials.S"
        generate(assembly, images)
        executable = output / "mock_daemon"
        subprocess.run(
            ["cc", "-D_POSIX_C_SOURCE=200809L", "-DTPU_EMBED_PARTIALS", "-std=c99",
             "-Wall", "-Wextra", "-Werror", "-fsanitize=undefined", "-Wl,-z,noexecstack",
             "-I", ROOT / "tests/bsp", ROOT / "software/pcap_matrix_console.c",
             ROOT / "tests/mock_board.c", assembly, "-o", executable],
            check=True,
        )
        test(executable)
    print("UART API and DDR image integration checks passed.")


if __name__ == "__main__":
    main()
