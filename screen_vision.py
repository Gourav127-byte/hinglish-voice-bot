"""JARVIS EVOLVE — Phase 3: In-Memory Screen Capture Engine.

Responsibilities:
  - Captures active screen ONLY when explicitly requested.
  - Strictly in-memory (io.BytesIO JPEG bytes) — zero permanent disk storage.
  - Preserves aspect ratio while capping max dimension (default 1600px).
  - Enforces JPEG quality (default 78) and maximum payload bytes (default 2 MB).
  - Handles unavailable screens, permission errors, and capture failures cleanly.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Callable, Optional

from PIL import Image, ImageGrab

DEFAULT_MAX_DIM = 1280
DEFAULT_JPEG_QUALITY = 72
DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 2 MB cap


@dataclass
class CaptureResult:
    jpeg_bytes: bytes
    width: int
    height: int
    original_width: int
    original_height: int
    byte_size: int
    mime_type: str = "image/jpeg"

    def metadata(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "original_width": self.original_width,
            "original_height": self.original_height,
            "byte_size": self.byte_size,
            "mime_type": self.mime_type,
        }


def encode_image_to_jpeg(
    img: Image.Image,
    max_dim: int = DEFAULT_MAX_DIM,
    quality: int = DEFAULT_JPEG_QUALITY,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> CaptureResult:
    """Resizes preserving aspect ratio and encodes strictly in memory to JPEG."""
    orig_w, orig_h = img.size
    if orig_w <= 0 or orig_h <= 0:
        raise ValueError("Captured image has invalid dimensions.")

    rgb = img.convert("RGB")
    if max(orig_w, orig_h) > max_dim:
        scale = max_dim / float(max(orig_w, orig_h))
        new_size = (max(1, int(orig_w * scale)), max(1, int(orig_h * scale)))
        rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)

    cur_quality = max(35, min(95, int(quality)))
    buf = io.BytesIO()
    while True:
        buf.seek(0)
        buf.truncate(0)
        rgb.save(buf, format="JPEG", quality=cur_quality, optimize=True)
        size = buf.tell()
        if size <= max_bytes or cur_quality <= 35:
            break
        cur_quality = max(35, cur_quality - 12)

    data = buf.getvalue()
    if len(data) > max_bytes:
        raise ValueError(
            f"Compressed screenshot ({len(data)} bytes) exceeds max payload ({max_bytes} bytes)."
        )

    w, h = rgb.size
    return CaptureResult(
        jpeg_bytes=data,
        width=w,
        height=h,
        original_width=orig_w,
        original_height=orig_h,
        byte_size=len(data),
    )


def capture_screen(
    max_dim: int = DEFAULT_MAX_DIM,
    quality: int = DEFAULT_JPEG_QUALITY,
    max_bytes: int = DEFAULT_MAX_BYTES,
    grab_fn: Optional[Callable[[], Image.Image]] = None,
) -> CaptureResult:
    """Captures the active monitor strictly in memory on explicit request."""
    fn = grab_fn or (lambda: ImageGrab.grab(all_screens=False))
    try:
        img = fn()
    except Exception as exc:
        raise RuntimeError(f"Screen capture unavailable: {exc}") from exc
    if img is None:
        raise RuntimeError("Screen capture returned no image.")
    try:
        return encode_image_to_jpeg(img, max_dim=max_dim, quality=quality, max_bytes=max_bytes)
    finally:
        # Release image handle promptly (no disk persistence)
        try:
            img.close()
        except Exception:
            pass
