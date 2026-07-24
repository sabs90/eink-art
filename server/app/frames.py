"""Frame selection + cache: which image is current, and its packed frame."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from . import db, pipeline


def current_image_id(conn: sqlite3.Connection) -> int | None:
    """The image the panel should show right now, per mode setting."""
    mode = db.get_setting(conn, "mode") or "single"
    if mode == "cycle":
        rows = conn.execute("SELECT id FROM images ORDER BY id").fetchall()
        if not rows:
            return None
        interval = int(db.get_setting(conn, "update_interval_secs") or 3600)
        slot = int(time.time() // max(interval, 60)) % len(rows)
        return rows[slot]["id"]
    active = db.get_setting(conn, "active_image_id")
    if not active:
        return None
    row = conn.execute("SELECT id FROM images WHERE id = ?", (int(active),)).fetchone()
    return row["id"] if row else None


def _preset(conn: sqlite3.Connection) -> str:
    preset = db.get_setting(conn, "processing_preset") or pipeline.DEFAULT_PRESET
    return preset if preset in pipeline.PRESETS else pipeline.DEFAULT_PRESET


def _params(conn: sqlite3.Connection) -> str:
    """Fingerprint of processing params; changing them invalidates cached frames."""
    auto_rotate = db.get_setting(conn, "auto_rotate") or "1"
    return f"v2:rot={auto_rotate}:preset={_preset(conn)}"


def get_frame(conn: sqlite3.Connection, image_id: int) -> sqlite3.Row:
    """Return the cached frame row for an image, building it if needed."""
    params = _params(conn)
    row = conn.execute(
        "SELECT * FROM frames WHERE image_id = ? AND params = ?", (image_id, params)
    ).fetchone()
    if (
        row
        and row["device_path"]
        and all(
            Path(row[k]).exists() for k in ("packed_path", "preview_path", "device_path")
        )
    ):
        return row

    img = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    if img is None:
        raise KeyError(f"image {image_id} not found")
    frame = pipeline.build_frame(
        img["orig_path"],
        auto_rotate=(db.get_setting(conn, "auto_rotate") == "1"),
        preset=_preset(conn),
    )
    packed_path = db.FRAMES_DIR / f"{image_id}-{frame.hash}.bin"
    preview_path = db.FRAMES_DIR / f"{image_id}-{frame.hash}.png"
    device_path = db.FRAMES_DIR / f"{image_id}-{frame.hash}.device.png"
    packed_path.write_bytes(frame.packed)
    preview_path.write_bytes(frame.preview_png)
    device_path.write_bytes(frame.device_png)
    conn.execute(
        "INSERT OR REPLACE INTO frames "
        "(image_id, params, hash, packed_path, preview_path, device_path, built_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            image_id,
            params,
            frame.hash,
            str(packed_path),
            str(preview_path),
            str(device_path),
            int(time.time()),
        ),
    )
    conn.commit()
    return conn.execute(
        "SELECT * FROM frames WHERE image_id = ? AND params = ?", (image_id, params)
    ).fetchone()


def current_frame(conn: sqlite3.Connection) -> sqlite3.Row | None:
    image_id = current_image_id(conn)
    if image_id is None:
        return None
    return get_frame(conn, image_id)
