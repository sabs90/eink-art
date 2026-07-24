"""SQLite state: settings, image library, frame cache, device status."""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
from pathlib import Path

DATA_DIR = Path(os.environ.get("EINK_DATA_DIR", "data"))
ORIGINALS_DIR = DATA_DIR / "originals"
FRAMES_DIR = DATA_DIR / "frames"
THUMBS_DIR = DATA_DIR / "thumbs"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,
    orig_path   TEXT NOT NULL,
    uploaded_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS frames (
    image_id    INTEGER NOT NULL,
    params      TEXT NOT NULL,          -- processing params fingerprint
    hash        TEXT NOT NULL,
    packed_path TEXT NOT NULL,
    preview_path TEXT NOT NULL,
    device_path TEXT,
    built_at    INTEGER NOT NULL,
    PRIMARY KEY (image_id, params)
);
CREATE TABLE IF NOT EXISTS devices (
    id           TEXT PRIMARY KEY,
    last_seen    INTEGER,
    battery_mv   INTEGER,
    rssi         INTEGER,
    applied_hash TEXT,
    fw_version   TEXT
);
"""

DEFAULT_SETTINGS = {
    "update_interval_secs": "3600",
    "mode": "single",  # single | cycle
    "active_image_id": "",
    "auto_rotate": "1",
    "processing_preset": "dynamic",  # see pipeline.PRESETS
}


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DATA_DIR / "eink.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init() -> None:
    for d in (DATA_DIR, ORIGINALS_DIR, FRAMES_DIR, THUMBS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Migration for pre-existing DBs (column added 2026-07: device-ready PNG).
        cols = [r[1] for r in conn.execute("PRAGMA table_info(frames)")]
        if "device_path" not in cols:
            conn.execute("ALTER TABLE frames ADD COLUMN device_path TEXT")
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )
        # Device bearer token: generated once, shown in the UI.
        if get_setting(conn, "device_token") is None:
            set_setting(conn, "device_token", secrets.token_hex(16))


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def touch_device(conn: sqlite3.Connection, device_id: str, **fields) -> None:
    conn.execute(
        "INSERT INTO devices (id, last_seen) VALUES (?, ?) "
        "ON CONFLICT(id) DO UPDATE SET last_seen = excluded.last_seen",
        (device_id, int(time.time())),
    )
    for col, val in fields.items():
        if col in {"battery_mv", "rssi", "applied_hash", "fw_version"} and val is not None:
            conn.execute(f"UPDATE devices SET {col} = ? WHERE id = ?", (val, device_id))
