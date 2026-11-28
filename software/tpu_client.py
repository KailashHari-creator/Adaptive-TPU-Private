"""Python client for the ZedBoard TPU UART API."""

from dataclasses import dataclass
from math import prod
from operator import index
from threading import Lock
from time import monotonic

INT32_MIN = -(1 << 31)
INT32_MAX = (1 << 31) - 1
TILE_SIDES = (8, 4, 2)
PRECISIONS = (8, 16, 32)


class TpuError(RuntimeError):
    """The board rejected the job or the UART exchange failed."""


@dataclass(frozen=True)
class Tensor:
    """Row-major, indexable data. Keep data stable until the job ends."""

    shape: tuple
    data: object

    def __post_init__(self):
        dimensions = tuple(index(dimension) for dimension in self.shape)
        if not dimensions or any(d <= 0 or d > INT32_MAX for d in dimensions):
            raise ValueError("Tensor dimensions must be in [1, INT32_MAX]")
        if len(self.data) != prod(dimensions):
            raise ValueError("Tensor shape does not match its element count")
        object.__setattr__(self, "shape", dimensions)


@dataclass(frozen=True)
class BoardInfo:
    active_bits: int | None
    installed_partials: tuple
    isolated: bool


@dataclass(frozen=True)
class MatmulResult:
    shape: tuple
    data: list | None
    precision: int
    tile_side: int
    switch_us: int
    accelerator_us: int
    elapsed_seconds: float


def _broadcast(a, b):
    rank = max(len(a), len(b))
    left = (1,) * (rank - len(a)) + a
    right = (1,) * (rank - len(b)) + b
    if any(x != y and x != 1 and y != 1 for x, y in zip(left, right)):
        raise ValueError("Batch dimensions cannot be broadcast")
    return left, right, tuple(max(x, y) for x, y in zip(left, right))


def _batch_index(shape, coords):
    offset = 0
    for dim, coord in zip(shape, coords):
        offset = offset * dim + (coord if dim > 1 else 0)
    return offset


def _coordinates(shape, flat):
    coords = []
    for dim in reversed(shape):
        flat, coord = divmod(flat, dim)
        coords.append(coord)
    return tuple(reversed(coords))


def _limits(a, b):
    lo, hi = INT32_MAX, INT32_MIN
    for tensor in (a, b):
        for i in range(len(tensor.data)):
            value = index(tensor.data[i])
            if not INT32_MIN <= value <= INT32_MAX:
                raise ValueError("Operand value is outside signed INT32")
            lo, hi = min(lo, value), max(hi, value)
    return lo, hi


def _schedule(batches, m, k, n, side):
    for batch in range(batches):
        for row in range(0, m, side):
            for col in range(0, n, side):
                rows, cols = min(side, m - row), min(side, n - col)
                for inner in range(0, k, side):
                    yield "@TILE", (batch, row, col, inner, rows, min(side, k - inner), cols)
                yield "@OUT", (batch, row, col, rows, cols)


class TpuClient:
    """One request at a time. Use one client per physical UART."""

    def __init__(self, transport, response_timeout=15.0):
        if response_timeout <= 0:
            raise ValueError("response_timeout must be positive")
        self.transport = transport
        self.response_timeout = response_timeout
        self._lock = Lock()
        self._synchronized = True

    @classmethod
    def open(cls, port, response_timeout=15.0):
        import serial

        transport = serial.Serial(port, baudrate=115200, timeout=min(1, response_timeout),
                                  write_timeout=response_timeout)
        return cls(transport, response_timeout)

    def close(self):
        self.transport.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _write(self, line):
        data = (line + "\n").encode("ascii")
        if self.transport.write(data) != len(data):
            raise TpuError("Incomplete UART write")

    def _receive(self):
        deadline = monotonic() + self.response_timeout
        pending = bytearray()
        while monotonic() < deadline:
            raw = self.transport.readline(4096)
            pending.extend(raw)
            if len(pending) > 4096:
                raise TpuError("Oversized UART response")
            if not raw.endswith(b"\n"):
                continue
            if pending.startswith(b"@"):
                try:
                    fields = pending.decode("ascii").split()
                except UnicodeDecodeError as exc:
                    raise TpuError("Invalid UART response encoding") from exc
                if fields[0] == "@ERR":
                    self._synchronized = True
                    raise TpuError("Board: " + " ".join(fields[1:]))
                return fields
            pending.clear()
        raise TpuError("Timed out waiting for the board")

    def _begin(self, command):
        if not self._synchronized:
            raise TpuError("UART exchange was interrupted. Wait for the board to time out, "
                           "then reconnect with a fresh client.")
        self._synchronized = False
        self._write("\n" + command)

    @staticmethod
    def _numbers(fields):
        try:
            return tuple(map(int, fields))
        except ValueError as exc:
            raise TpuError("Invalid numeric response from the board") from exc

    def info(self):
        with self._lock:
            self._begin("@INFO")
            fields = self._receive()
            if len(fields) != 5 or fields[:2] != ["@INFO", "1"]:
                raise TpuError("Unsupported or malformed TPU API response")
            active, mask, isolated = self._numbers(fields[2:])
            if not (0 <= active <= 3 and 0 <= mask <= 7 and isolated in (0, 1)):
                raise TpuError("Invalid TPU status")
            self._synchronized = True
            return BoardInfo(PRECISIONS[active] if active < 3 else None,
                             tuple(bits for rm, bits in enumerate(PRECISIONS) if mask & (1 << rm)),
                             bool(isolated))

    def matmul(self, a, b, *, on_tile=None):
        """Compute exact signed integer matmul with broadcast batch dimensions.

        With on_tile, call it as (batch_coords, row, col, rows, cols, values)
        and return metadata with data=None. The caller commits streamed values
        only after this method returns successfully.
        """
        # Normalize vector operands to one-row/one-column matrices.
        a_vector, b_vector = len(a.shape) == 1, len(b.shape) == 1
        ashape = (1,) + a.shape if a_vector else a.shape
        bshape = b.shape + (1,) if b_vector else b.shape
        m, k = ashape[-2:]
        kb, n = bshape[-2:]
        if k != kb:
            raise ValueError("The matrix inner dimensions differ")
        a_batch, b_batch, batch_shape = _broadcast(ashape[:-2], bshape[:-2])
        batches = prod(batch_shape)
        if batches > INT32_MAX:
            raise ValueError("The UART API supports at most INT32_MAX batches")
        output_shape = batch_shape + (() if a_vector else (m,)) + (
            () if b_vector else (n,)
        )
        output = [0] * (batches * m * n) if on_tile is None else None
        lo, hi = _limits(a, b)

        with self._lock:
            start = monotonic()
            self._begin(f"@MATMUL {m} {k} {n} {batches} {lo} {hi}")
            reply = self._receive()
            if len(reply) != 3 or reply[0] != "@RUN":
                raise TpuError("Expected the board's selected precision")
            rm, side = self._numbers(reply[1:])
            if rm not in range(3) or side != TILE_SIDES[rm]:
                raise TpuError("Invalid tile side or precision selected by the board")
            minimum, maximum = -(1 << (PRECISIONS[rm] - 1)), (1 << (PRECISIONS[rm] - 1)) - 1
            if not minimum <= lo <= hi <= maximum:
                raise TpuError("Selected precision cannot represent the operands")

            for expected, coords in _schedule(batches, m, k, n, side):
                frame = self._receive()
                if not frame or frame[0] != expected:
                    raise TpuError(f"Expected {expected}, got {frame}")
                fields = self._numbers(frame[1:])
                if fields[:len(coords)] != coords:
                    if expected == "@TILE":
                        self._write("@CANCEL")
                    raise TpuError("Unexpected tile coordinates from the board")
                batch, row, col = coords[:3]
                batch_coords = _coordinates(batch_shape, batch)
                if expected == "@TILE":
                    if len(fields) != len(coords):
                        self._write("@CANCEL")
                        raise TpuError("Unexpected fields in a tile request")
                    inner, rows, depth, cols = coords[3:]
                    a_base = _batch_index(a_batch, batch_coords) * m * k
                    b_base = _batch_index(b_batch, batch_coords) * k * n
                    try:
                        values = [index(a.data[a_base + (row + i) * k + inner + j])
                                  for i in range(rows) for j in range(depth)]
                        values.extend(index(b.data[b_base + (inner + i) * n + col + j])
                                      for i in range(depth) for j in range(cols))
                        if any(v < lo or v > hi for v in values):
                            raise ValueError("Operand data changed during the job")
                    except Exception:
                        self._write("@CANCEL")
                        raise
                    self._write("@DATA " + " ".join(map(str, values)))
                else:
                    rows, cols = coords[3:]
                    values = fields[len(coords):]
                    if len(values) != rows * cols:
                        raise TpuError("Unexpected output tile length")
                    if output is None:
                        on_tile(batch_coords, row, col, rows, cols, values)
                    else:
                        for i in range(rows):
                            base = (batch * m + row + i) * n + col
                            output[base:base + cols] = values[i * cols:(i + 1) * cols]

            reply = self._receive()
            if len(reply) != 3 or reply[0] != "@OK":
                raise TpuError("Missing job completion")
            switch_us, core_us = self._numbers(reply[1:])
            self._synchronized = True
            return MatmulResult(output_shape, output, PRECISIONS[rm], side,
                                switch_us, core_us, monotonic() - start)
