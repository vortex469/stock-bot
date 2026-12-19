"""Draw the StockLens PWA icons (192/512 PNG) with the standard library only.

Design: the brand mark ◧ — a square outline with its left half filled —
in the accent blue on the app background, kept inside the central 60% so
it survives a "maskable" circle/squircle crop. Re-run to regenerate:
    .venv/bin/python scripts/make_icons.py
"""
import struct
import zlib
from pathlib import Path

BG = (0x0B, 0x0E, 0x14)
ACCENT = (0x4D, 0xA3, 0xFF)
OUT = Path(__file__).resolve().parent.parent / "web" / "static" / "icons"


def _png(size: int, pixel) -> bytes:
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(size))
                   for y in range(size))

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def icon(size: int) -> bytes:
    lo, hi = round(size * 0.30), round(size * 0.70)      # glyph box: central 40%
    stroke = max(2, round(size * 0.035))
    mid = (lo + hi) // 2

    def pixel(x, y):
        if lo <= x < hi and lo <= y < hi:
            edge = x < lo + stroke or x >= hi - stroke or y < lo + stroke or y >= hi - stroke
            return ACCENT if edge or x < mid else BG
        return BG
    return _png(size, pixel)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for n in (192, 512):
        (OUT / f"icon-{n}.png").write_bytes(icon(n))
        print(OUT / f"icon-{n}.png")
