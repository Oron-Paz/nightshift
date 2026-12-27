import struct

import pytest

from nightshift import pictures


def png(width: int = 1200, height: int = 630, extra: bytes = b"") -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00" + extra


def gif(width: int = 300, height: int = 200, extra: bytes = b"") -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + extra


def jpeg(width: int = 1200, height: int = 630) -> bytes:
    comment = b"\xff\xfe" + struct.pack(">H", 6) + b"abcd"
    return b"\xff\xd8" + comment + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", height, width) + b"\x03"


def webp(width: int = 1200, height: int = 630, *, moving: bool = False) -> bytes:
    size = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    return b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00" + bytes([2 if moving else 0, 0, 0, 0]) + size


@pytest.mark.parametrize(
    ("data", "kind"),
    [(png(), "image/png"), (gif(), "image/gif"), (jpeg(), "image/jpeg"), (webp(), "image/webp")],
)
def test_real_pictures_are_named_by_their_content(data, kind):
    assert pictures.media_type(data) == kind


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<!doctype html><script>alert(1)</script>",
        b"BM" + b"\x00" * 60,
        b"\x89PNG\r\n\x1a\n<script>alert(1)</script>",
        b"GIF89a",
        b"\xff\xd8\xff\xe0",
        b"\xff\xd8" + b"\xff" * 50_000,
        b"\xff\xd8\xff\xfe\x00\x00" * 1000,
        b"RIFF\x00\x00\x00\x00WEBP",
        png(1, 1),
        png(50_000, 50_000),
        jpeg(60_000, 60_000),
        gif(65_000, 65_000),
        png(extra=b"\x00\x00\x00\x08acTL"),
        gif(extra=b"!\xff\x0bNETSCAPE2.0"),
        webp(moving=True),
    ],
)
def test_anything_else_is_refused(data):
    assert pictures.media_type(data) is None
