"""Generate Vitis assembly that embeds three matching PCAP BIN files in DDR."""

import argparse
from pathlib import Path


def generate(output, images):
    if len(images) != 3:
        raise ValueError("Three PCAP BIN files are required")
    lines = ['.section .rodata, "a"', '']
    for bits, image in zip((8, 16, 32), images):
        path = image.resolve()
        if path.suffix.lower() != ".bin":
            raise ValueError(f"Expected a PCAP .bin file: {path}")
        length = path.stat().st_size
        if not length or length % 4:
            raise ValueError(f"PCAP BIN must be nonempty and word-aligned: {path}")
        name = f"tpu_int{bits}"
        quoted = path.as_posix().replace('"', '\\"')
        if '\n' in quoted or '\r' in quoted:
            raise ValueError("PCAP BIN paths cannot contain newlines")
        lines.extend([
            ".balign 64",
            f".global {name}_start, {name}_end",
            f"{name}_start:",
            f'.incbin "{quoted}"',
            f"{name}_end:",
            '',
        ])
    output.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Generated .S file in the Vitis app src directory")
    parser.add_argument("int8", type=Path)
    parser.add_argument("int16", type=Path)
    parser.add_argument("int32", type=Path)
    args = parser.parse_args()
    try:
        generate(args.output, (args.int8, args.int16, args.int32))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
