"""Unit tests for _open_validated_image (issue #24): format allowlist and
decompression-bomb guarding. Covers both the /api/upload and Drive-import
call sites, which share this helper.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image

import server


def _image_bytes(fmt: str = "PNG", size: tuple[int, int] = (32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (12, 34, 56)).save(buf, format=fmt)
    return buf.getvalue()


class TestOpenValidatedImage:
    @pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "BMP"])
    def test_accepts_allowed_formats(self, fmt):
        img = server._open_validated_image(_image_bytes(fmt=fmt))
        assert img.format == fmt

    def test_accepts_mpo_jpeg(self):
        """Multi-frame JPEGs (iPhone HDR/depth, many cameras) open as MPO."""
        buf = io.BytesIO()
        frames = [Image.new("RGB", (32, 32), c) for c in ((1, 2, 3), (4, 5, 6))]
        frames[0].save(buf, format="MPO", save_all=True, append_images=frames[1:])
        img = server._open_validated_image(buf.getvalue())
        assert img.format == "MPO"

    def test_keeps_pillow_default_pixel_limit(self):
        """Large museum scans (>100MP) must not be rejected by a lowered cap.

        Pillow's default is ~89.5MP and it raises DecompressionBombError only
        above twice that (~179MP).
        """
        assert server.Image.MAX_IMAGE_PIXELS >= 89_000_000

    def test_rejects_unsupported_format(self):
        with pytest.raises(server._UnsupportedImageError):
            server._open_validated_image(_image_bytes(fmt="GIF"))

    def test_rejects_garbage_bytes(self):
        with pytest.raises(server._UnsupportedImageError):
            server._open_validated_image(b"not an image")

    def test_rejects_oversized_dimensions(self, monkeypatch):
        monkeypatch.setattr(server.Image, "MAX_IMAGE_PIXELS", 100)
        with pytest.raises(server._UnsupportedImageError):
            server._open_validated_image(_image_bytes())
