"""Build the native Maximus icon with standard-library drawing and macOS tools.

No UI, audio, network, third-party imaging dependency or private data is used.
The small M glyph is an original vector shape rendered to a 1024px PNG.
"""

import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


ICON_SIZES = ((16, 1), (16, 2), (32, 1), (32, 2), (128, 1),
              (128, 2), (256, 1), (256, 2), (512, 1), (512, 2))


def _chunk(kind: bytes, content: bytes) -> bytes:
    return (struct.pack(">I", len(content)) + kind + content
            + struct.pack(">I", zlib.crc32(kind + content) & 0xffffffff))


def write_source_png(path: Path) -> None:
    """Render a rounded slate tile and clear ivory M at Apple's largest size."""
    size = 1024
    radius = 220
    rows = []
    glyph = ((272, 750), (272, 286), (356, 286), (512, 500),
             (668, 286), (752, 286), (752, 750), (654, 750),
             (654, 466), (512, 657), (370, 466), (370, 750))
    for y in range(size):
        scan = bytearray(size * 4)
        # Transparent corners preserve the native rounded application silhouette.
        dy = max(radius - y, y - (size - 1 - radius), 0)
        edge = math.ceil(radius - math.sqrt(max(radius * radius - dy * dy, 0)))
        background = bytes((26 + y * 7 // size, 34 + y * 6 // size,
                            43 + y * 9 // size, 255))
        scan[edge * 4:(size - edge) * 4] = background * (size - 2 * edge)
        intersections = []
        for index, point in enumerate(glyph):
            following = glyph[(index + 1) % len(glyph)]
            if min(point[1], following[1]) <= y < max(point[1], following[1]):
                intersections.append(point[0] + (y - point[1])
                                     * (following[0] - point[0]) / (following[1] - point[1]))
        intersections.sort()
        for left, right in zip(intersections[::2], intersections[1::2]):
            start, end = math.ceil(left), math.ceil(right)
            scan[start * 4:end * 4] = bytes((238, 240, 228, 255)) * (end - start)
        rows.append(b"\0" + scan)
    content = (b"\x89PNG\r\n\x1a\n"
               + _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
               + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
               + _chunk(b"IEND", b""))
    path.write_bytes(content)


def generate_icon(output: Path) -> None:
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="maximus-icon-", dir=output.parent) as temporary:
        root = Path(temporary)
        png = root / "Maximus.png"
        write_source_png(png)
        iconset = root / "AppIcon.iconset"
        iconset.mkdir()
        for size, scale in ICON_SIZES:
            suffix = "@2x" if scale == 2 else ""
            destination = iconset / f"icon_{size}x{size}{suffix}.png"
            subprocess.run(["/usr/bin/sips", "-z", str(size * scale), str(size * scale),
                            str(png), "--out", str(destination)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
        temporary_icon = root / "AppIcon.icns"
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset),
                        "-o", str(temporary_icon)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
        content = temporary_icon.read_bytes()
        if len(content) <= 8 or content[:4] != b"icns" or struct.unpack(">I", content[4:8])[0] != len(content):
            raise RuntimeError("macOS did not generate a valid native application icon.")
        temporary_icon.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    generate_icon(args.output)


if __name__ == "__main__":
    main()
