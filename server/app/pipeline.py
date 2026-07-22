"""Image pipeline: source image -> Spectra 6 packed frame + preview.

Implements docs/frame-format.md:
  1. cover-crop to 1200x1600 (portrait), auto-rotating landscape sources
  2. Floyd-Steinberg dither to the 6-color Spectra palette
  3. pack to 4bpp nibbles, split master (left 600 cols) / slave (right 600 cols)
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

PANEL_WIDTH = 1200
PANEL_HEIGHT = 1600
HALF_WIDTH = PANEL_WIDTH // 2
FRAME_BYTES = PANEL_WIDTH * PANEL_HEIGHT // 2  # 4bpp -> 960,000
HALF_BYTES = FRAME_BYTES // 2  # 480,000 per controller

# Palette order is fixed; index i in the dithered image maps to NIBBLES[i].
# sRGB values are the initial approximations from docs/frame-format.md —
# calibrate against the real panel later.
PALETTE = [
    ("black", (0x00, 0x00, 0x00), 0x0),
    ("white", (0xFF, 0xFF, 0xFF), 0x1),
    ("yellow", (0xFF, 0xEB, 0x3B), 0x2),
    ("red", (0xE0, 0x30, 0x30), 0x3),
    ("blue", (0x20, 0x30, 0xA0), 0x5),
    ("green", (0x30, 0x80, 0x40), 0x6),
]
PALETTE_RGB = np.array([rgb for _, rgb, _ in PALETTE], dtype=np.uint8)
NIBBLES = np.array([nib for _, _, nib in PALETTE], dtype=np.uint8)

FORMAT_ID = "spectra6-4bpp-dual"


@dataclass
class Frame:
    """A packed, panel-ready frame plus its screen preview."""

    packed: bytes  # FRAME_BYTES: master half then slave half
    preview_png: bytes  # dithered result rendered back to RGB
    hash: str  # content hash of `packed` (cache key / device ETag)


def _palette_image() -> Image.Image:
    """A P-mode image carrying the 6-color palette for Pillow's quantizer."""
    pal = Image.new("P", (1, 1))
    flat = [c for _, rgb, _ in PALETTE for c in rgb]
    # Pillow expects 256 entries; pad by repeating the last color.
    flat += list(PALETTE[-1][1]) * (256 - len(PALETTE))
    pal.putpalette(flat)
    return pal


_PALETTE_IMAGE = _palette_image()


def fit_to_panel(im: Image.Image, auto_rotate: bool = True) -> Image.Image:
    """Cover-crop to exactly PANEL_WIDTH x PANEL_HEIGHT (portrait).

    Landscape sources are rotated 90° first (when auto_rotate) so they lose
    less to the crop; the frame itself can hang either way.
    """
    im = ImageOps.exif_transpose(im).convert("RGB")
    if auto_rotate and im.width > im.height:
        im = im.transpose(Image.Transpose.ROTATE_90)
    return ImageOps.fit(
        im, (PANEL_WIDTH, PANEL_HEIGHT), method=Image.Resampling.LANCZOS
    )


def dither(im: Image.Image) -> np.ndarray:
    """Floyd-Steinberg dither to the 6-color palette.

    Returns an (H, W) uint8 array of palette *indices* (0..5).
    """
    q = im.quantize(palette=_PALETTE_IMAGE, dither=Image.Dither.FLOYDSTEINBERG)
    return np.asarray(q, dtype=np.uint8)


def pack(indices: np.ndarray) -> bytes:
    """Pack palette indices into the dual-controller 4bpp wire format.

    Master half (columns 0..599) then slave half (columns 600..1199); within
    each half rows run top-to-bottom, and each byte is (even_col << 4) | odd_col.
    """
    if indices.shape != (PANEL_HEIGHT, PANEL_WIDTH):
        raise ValueError(f"expected {(PANEL_HEIGHT, PANEL_WIDTH)}, got {indices.shape}")
    nibbles = NIBBLES[indices]  # palette index -> panel color code

    def pack_half(half: np.ndarray) -> bytes:
        return ((half[:, 0::2] << 4) | half[:, 1::2]).astype(np.uint8).tobytes()

    return pack_half(nibbles[:, :HALF_WIDTH]) + pack_half(nibbles[:, HALF_WIDTH:])


def render_preview(indices: np.ndarray) -> bytes:
    """Render the dithered index array back to an RGB PNG for on-screen preview."""
    rgb = PALETTE_RGB[indices]
    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_frame(source: bytes | io.BytesIO | str, auto_rotate: bool = True) -> Frame:
    """Full pipeline: image file (path/bytes) -> packed frame + preview + hash."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    with Image.open(source) as im:
        fitted = fit_to_panel(im, auto_rotate=auto_rotate)
    indices = dither(fitted)
    packed = pack(indices)
    assert len(packed) == FRAME_BYTES
    return Frame(
        packed=packed,
        preview_png=render_preview(indices),
        hash=hashlib.sha256(packed).hexdigest()[:16],
    )
