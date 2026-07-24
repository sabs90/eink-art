"""Image pipeline: source image -> Spectra 6 packed frame + device PNG + preview.

Implements docs/frame-format.md plus the Snille/esp32-photoframe processing chain
(exposure / saturation / tone-map / dynamic-range compression, dual-palette
dithering), ported from upstream's @aitjcize/epaper-image-convert:

  1. cover-crop to 1200x1600 (portrait), auto-rotating landscape sources
  2. preprocess for the panel's real gamut (see PRESETS)
  3. Floyd-Steinberg dither against the MEASURED palette — the colors the panel
     actually shows — so matching and error diffusion account for the pigments
     being 30-70% darker than pure RGB
  4. emit three artifacts from the same index map:
       packed  - 4bpp dual-controller wire format (raw-frame API)
       device  - PNG in pure THEORETICAL colors; the Snille firmware's
                 image_processor_is_processed() check passes (exact palette
                 match at panel dimensions) so it displays the file untouched
                 instead of re-dithering it
       preview - PNG in MEASURED colors: honest on-screen approximation of
                 what the panel will look like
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
# theoretical = what we write to the device PNG (firmware requires exact match);
# measured = upstream's "perceived" Spectra 6 values (what the panel shows).
_PALETTE_SPEC = [
    # name, theoretical, measured, panel nibble
    ("black", (0, 0, 0), (2, 2, 2), 0x0),
    ("white", (255, 255, 255), (190, 200, 200), 0x1),
    ("yellow", (255, 255, 0), (205, 202, 0), 0x2),
    ("red", (255, 0, 0), (135, 19, 0), 0x3),
    ("blue", (0, 0, 255), (5, 64, 158), 0x5),
    ("green", (0, 255, 0), (39, 102, 60), 0x6),
]
PALETTE_THEORETICAL = np.array([t for _, t, _, _ in _PALETTE_SPEC], dtype=np.uint8)
PALETTE_MEASURED = np.array([m for _, _, m, _ in _PALETTE_SPEC], dtype=np.uint8)
NIBBLES = np.array([nib for _, _, _, nib in _PALETTE_SPEC], dtype=np.uint8)

FORMAT_ID = "spectra6-4bpp-dual"

# Processing presets, mirroring upstream's presets.js. "soft" uses Stucki
# dithering upstream; we always use Floyd-Steinberg (Pillow's only diffusion).
PRESETS: dict[str, dict] = {
    "balanced": dict(
        exposure=1.0, saturation=1.0, tone_mode="contrast", contrast=1.0,
        compress_dynamic_range=True,
    ),
    "dynamic": dict(
        exposure=1.0, saturation=1.3, tone_mode="scurve", strength=0.9,
        shadow_boost=0.0, highlight_compress=1.5, midpoint=0.5,
        compress_dynamic_range=False,
    ),
    "vivid": dict(
        exposure=1.1, saturation=1.6, tone_mode="scurve", strength=0.7,
        shadow_boost=0.1, highlight_compress=1.3, midpoint=0.5,
        compress_dynamic_range=False,
    ),
    "soft": dict(
        exposure=1.0, saturation=1.1, tone_mode="contrast", contrast=0.9,
        compress_dynamic_range=True,
    ),
    "off": dict(  # no preprocessing: measured-palette dither only
        exposure=1.0, saturation=1.0, tone_mode="contrast", contrast=1.0,
        compress_dynamic_range=False,
    ),
}
DEFAULT_PRESET = "dynamic"


@dataclass
class Frame:
    """A packed, panel-ready frame plus device PNG and screen preview."""

    packed: bytes  # FRAME_BYTES: master half then slave half
    device_png: bytes  # pure-theoretical-color PNG the firmware displays as-is
    preview_png: bytes  # measured-color render: what the panel will look like
    hash: str  # content hash of `packed` (cache key / device ETag)


def _palette_image(rgb_palette: np.ndarray) -> Image.Image:
    """A P-mode image carrying a 6-color palette for Pillow's quantizer."""
    pal = Image.new("P", (1, 1))
    flat = [int(c) for rgb in rgb_palette for c in rgb]
    # Pillow expects 256 entries; pad by repeating the last color.
    flat += [int(c) for c in rgb_palette[-1]] * (256 - len(rgb_palette))
    pal.putpalette(flat)
    return pal


_MEASURED_PALETTE_IMAGE = _palette_image(PALETTE_MEASURED)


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


# ------------------------------------------------------------- preprocessing
# Faithful ports of upstream processor.js; each stage rounds back to uint8
# like the JS Uint8ClampedArray writes, so results track the reference.

_RGB2XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]
)
_XYZ2RGB = np.array(
    [
        [3.2404542, -1.5371385, -0.4985314],
        [-0.9692660, 1.8760108, 0.0415560],
        [0.0556434, -0.2040259, 1.0572252],
    ]
)
_XYZ_WHITE = np.array([95.047, 100.0, 108.883])


def _rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB floats (..., 3) in 0..255 -> CIELAB (..., 3)."""
    c = rgb / 255.0
    lin = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = lin @ _RGB2XYZ.T * 100.0
    f = xyz / _XYZ_WHITE
    f = np.where(f > 0.008856, np.cbrt(f), 7.787 * f + 16.0 / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def _lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    """CIELAB (..., 3) -> sRGB floats (..., 3) in 0..255, rounded + clipped."""
    y = (lab[..., 0] + 16.0) / 116.0
    x = lab[..., 1] / 500.0 + y
    z = y - lab[..., 2] / 200.0
    f = np.stack([x, y, z], axis=-1)
    f3 = np.where(f > 0.206897, f**3, (f - 16.0 / 116.0) / 7.787)
    xyz = f3 * _XYZ_WHITE / 100.0
    lin = xyz @ _XYZ2RGB.T
    srgb = np.where(
        lin > 0.0031308,
        1.055 * np.power(np.maximum(lin, 1e-9), 1.0 / 2.4) - 0.055,
        12.92 * lin,
    )
    return np.clip(np.round(srgb * 255.0), 0, 255)


def _apply_exposure(img: np.ndarray, exposure: float) -> np.ndarray:
    return np.minimum(255.0, np.round(img * exposure))


def _apply_contrast(img: np.ndarray, contrast: float) -> np.ndarray:
    return np.clip(np.round((img - 128.0) * contrast + 128.0), 0, 255)


def _apply_saturation(img: np.ndarray, saturation: float) -> np.ndarray:
    """Scale HSL saturation per pixel (grayscale pixels pass through)."""
    rgb = img / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    lum = (mx + mn) / 2.0
    d = mx - mn
    chromatic = d > 0
    d_safe = np.where(chromatic, d, 1.0)

    den = np.where(lum > 0.5, 2.0 - mx - mn, mx + mn)
    s = d / np.where(chromatic, den, 1.0)
    h = np.select(
        [mx == r, mx == g],
        [
            ((g - b) / d_safe + np.where(g < b, 6.0, 0.0)) / 6.0,
            ((b - r) / d_safe + 2.0) / 6.0,
        ],
        default=((r - g) / d_safe + 4.0) / 6.0,
    )

    new_s = np.clip(s * saturation, 0.0, 1.0)
    c = (1.0 - np.abs(2.0 * lum - 1.0)) * new_s
    x = c * (1.0 - np.abs((h * 6.0) % 2.0 - 1.0))
    m = lum - c / 2.0
    zeros = np.zeros_like(c)
    sector = np.clip(np.floor(h * 6.0).astype(np.int8), 0, 5)
    r_p = np.choose(sector, [c, x, zeros, zeros, x, c])
    g_p = np.choose(sector, [x, c, c, x, zeros, zeros])
    b_p = np.choose(sector, [zeros, zeros, x, c, c, x])

    out = np.stack(
        [
            np.round((r_p + m) * 255.0),
            np.round((g_p + m) * 255.0),
            np.round((b_p + m) * 255.0),
        ],
        axis=-1,
    )
    return np.clip(np.where(chromatic[..., None], out, img), 0, 255)


def _apply_scurve(
    img: np.ndarray,
    strength: float,
    shadow_boost: float,
    highlight_compress: float,
    midpoint: float,
) -> np.ndarray:
    n = img / 255.0
    shadows = (n / midpoint) ** (1.0 - strength * shadow_boost) * midpoint
    highlights = (
        midpoint
        + ((np.maximum(n, midpoint) - midpoint) / (1.0 - midpoint))
        ** (1.0 + strength * highlight_compress)
        * (1.0 - midpoint)
    )
    out = np.where(n <= midpoint, shadows, highlights)
    return np.clip(np.round(out * 255.0), 0, 255)


def _compress_dynamic_range(img: np.ndarray) -> np.ndarray:
    """Map L* into the panel's real black..white luminance range (in Lab)."""
    lab = _rgb_to_lab(img)
    black_l, white_l = (
        _rgb_to_lab(PALETTE_MEASURED[:2].astype(np.float64))[:, 0]
    )
    lab[..., 0] = black_l + lab[..., 0] / 100.0 * (white_l - black_l)
    return _lab_to_rgb(lab)


def preprocess(im: Image.Image, preset: str = DEFAULT_PRESET) -> Image.Image:
    """Exposure -> saturation -> tone map -> CDR, per the chosen preset."""
    p = PRESETS[preset]
    img = np.asarray(im, dtype=np.float64)
    if p["exposure"] != 1.0:
        img = _apply_exposure(img, p["exposure"])
    if p["saturation"] != 1.0:
        img = _apply_saturation(img, p["saturation"])
    if p["tone_mode"] == "contrast":
        if p["contrast"] != 1.0:
            img = _apply_contrast(img, p["contrast"])
    else:
        img = _apply_scurve(
            img, p["strength"], p["shadow_boost"], p["highlight_compress"], p["midpoint"]
        )
    if p["compress_dynamic_range"]:
        img = _compress_dynamic_range(img)
    return Image.fromarray(img.astype(np.uint8), "RGB")


# ------------------------------------------------------------------ dithering

def dither(im: Image.Image) -> np.ndarray:
    """Floyd-Steinberg dither against the measured 6-color palette.

    Matching and error diffusion both use the measured colors (upstream's
    dual-palette scheme); output color is chosen later from the index map.
    Returns an (H, W) uint8 array of palette *indices* (0..5).
    """
    q = im.quantize(palette=_MEASURED_PALETTE_IMAGE, dither=Image.Dither.FLOYDSTEINBERG)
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


def _render_png(indices: np.ndarray, palette: np.ndarray) -> bytes:
    rgb = palette[indices]
    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_frame(
    source: bytes | io.BytesIO | str,
    auto_rotate: bool = True,
    preset: str = DEFAULT_PRESET,
) -> Frame:
    """Full pipeline: image file (path/bytes) -> packed frame + PNGs + hash."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    with Image.open(source) as im:
        fitted = fit_to_panel(im, auto_rotate=auto_rotate)
    indices = dither(preprocess(fitted, preset))
    packed = pack(indices)
    assert len(packed) == FRAME_BYTES
    return Frame(
        packed=packed,
        device_png=_render_png(indices, PALETTE_THEORETICAL),
        preview_png=_render_png(indices, PALETTE_MEASURED),
        hash=hashlib.sha256(packed).hexdigest()[:16],
    )
