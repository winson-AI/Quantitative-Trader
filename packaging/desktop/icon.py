"""Render the QuantFlow mark as a 256 px PNG-backed Windows ICO, without Pillow."""

import math
import struct
import sys
import zlib
from pathlib import Path


def segment(x, y, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    t = min(1, max(0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))


def pixel(x, y):
    if math.hypot(max(0, abs(x - 128) - 74), max(0, abs(y - 128) - 74)) > 46:
        return 0, 0, 0, 0
    a = math.atan2(y - 123, x - 123)
    ring = abs(math.hypot(x - 123, y - 123) - 74) < 16 and not 0.30 < a < 1.28
    caps = min(
        math.hypot(x - 123 - 74 * math.cos(angle), y - 123 - 74 * math.sin(angle))
        for angle in (0.30, 1.28)
    )
    if (
        ring
        or caps <= 16
        or min(segment(x, y, 92, 145, 123, 108), segment(x, y, 123, 108, 204, 199)) < 13
    ):
        return 50, 223, 181, 255
    return 18 - y // 25, 41 - y // 10, 53 - y // 9, 255


def chunk(tag, data):
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data))
    )


def draw():
    rows = bytearray()
    for y in range(256):
        rows.append(0)
        for x in range(256):
            colors = [pixel(x + i, y + j) for i in (0.25, 0.75) for j in (0.25, 0.75)]
            rows.extend(int(sum(ch) // 4) for ch in zip(*colors, strict=True))
    png = b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 6, 0, 0, 0)
    )
    png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return struct.pack("<HHHBBBBHHII", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 22) + png


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(draw())
