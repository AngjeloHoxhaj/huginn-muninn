#!/usr/bin/env python3
"""Generate Muninn PNG icons with the stdlib only (red ring on black)."""
import struct
import sys
import zlib
from pathlib import Path


def png(size: int) -> bytes:
    cx = cy = (size - 1) / 2
    r_out, r_in = size * 0.34, size * 0.22
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            on = r_in <= d <= r_out or (abs(x - cx) < size * 0.03 and d < r_out)
            row += bytes((255, 59, 48) if on else (0, 0, 0))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


out = Path(__file__).resolve().parent.parent / "muninn"
for s in (192, 512):
    (out / f"icon-{s}.png").write_bytes(png(s))
print("icons written to", out, file=sys.stderr)
