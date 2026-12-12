"""Basic on-disk PNG bounds shared by photo rendering and export."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import os


MAX_PHOTO_BYTES = 64 * 1024 * 1024  # room for exact-size pictures up to 4096 x 4096 (maeve_sizes)
MAX_PHOTO_PIXELS = 4096 * 4096
PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def validate_rendered_png(path):
    with path.open("rb") as file:
        size = os.fstat(file.fileno()).st_size
        header = file.read(24)
    if not 24 <= size <= MAX_PHOTO_BYTES or len(header) != 24 or header[:16] != PNG_HEADER + b"\0\0\0\rIHDR":
        raise RuntimeError("The renderer did not write a valid PNG of the supported size.")
    width = int.from_bytes(header[16:20], "big")
    height = int.from_bytes(header[20:24], "big")
    if not width or not height or width * height > MAX_PHOTO_PIXELS:
        raise RuntimeError("The rendered PNG exceeds the supported dimensions.")
