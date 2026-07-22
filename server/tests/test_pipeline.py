import io

import numpy as np
import pytest
from PIL import Image

from app import pipeline


def make_image(w, h, color=(200, 40, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def gradient_image(w, h) -> bytes:
    x = np.linspace(0, 255, w, dtype=np.uint8)
    y = np.linspace(0, 255, h, dtype=np.uint8)
    r = np.tile(x, (h, 1))
    g = np.tile(y[:, None], (1, w))
    b = 255 - r
    buf = io.BytesIO()
    Image.fromarray(np.dstack([r, g, b]), "RGB").save(buf, format="PNG")
    return buf.getvalue()


def test_frame_is_exactly_960000_bytes():
    frame = pipeline.build_frame(gradient_image(3000, 2000))
    assert len(frame.packed) == 960_000


def test_hash_is_stable_and_content_addressed():
    a = pipeline.build_frame(gradient_image(1200, 1600))
    b = pipeline.build_frame(gradient_image(1200, 1600))
    c = pipeline.build_frame(make_image(1200, 1600))
    assert a.hash == b.hash
    assert a.hash != c.hash


def test_only_valid_nibbles_used():
    frame = pipeline.build_frame(gradient_image(600, 800))
    arr = np.frombuffer(frame.packed, dtype=np.uint8)
    nibbles = set(np.unique(arr >> 4)) | set(np.unique(arr & 0x0F))
    assert nibbles <= {0x0, 0x1, 0x2, 0x3, 0x5, 0x6}


def test_solid_white_packs_to_0x11():
    frame = pipeline.build_frame(make_image(1200, 1600, (255, 255, 255)))
    assert frame.packed == b"\x11" * 960_000


def test_half_split_master_then_slave():
    # Left half pure black, right half pure white, portrait source (no rotation).
    im = Image.new("RGB", (1200, 1600), (255, 255, 255))
    im.paste((0, 0, 0), (0, 0, 600, 1600))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    frame = pipeline.build_frame(buf.getvalue())
    master, slave = frame.packed[:480_000], frame.packed[480_000:]
    assert master == b"\x00" * 480_000  # black nibble pairs
    assert slave == b"\x11" * 480_000  # white nibble pairs


def test_landscape_auto_rotates():
    # A landscape image should be rotated, not brutally center-cropped.
    frame_rot = pipeline.build_frame(gradient_image(1600, 1200), auto_rotate=True)
    frame_no = pipeline.build_frame(gradient_image(1600, 1200), auto_rotate=False)
    assert frame_rot.hash != frame_no.hash


def test_preview_is_valid_png_at_panel_size():
    frame = pipeline.build_frame(make_image(500, 500))
    with Image.open(io.BytesIO(frame.preview_png)) as im:
        assert im.size == (pipeline.PANEL_WIDTH, pipeline.PANEL_HEIGHT)
        assert im.format == "PNG"


def test_pack_rejects_wrong_shape():
    with pytest.raises(ValueError):
        pipeline.pack(np.zeros((10, 10), dtype=np.uint8))
