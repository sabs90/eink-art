"""eink-art server: web UI + device API. See docs/device-api.md for the contract."""

from __future__ import annotations

import io
import os
import secrets
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps
from pydantic import BaseModel

from . import db, frames, pipeline

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    yield


app = FastAPI(title="eink-art", lifespan=lifespan)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

FALLBACK_RETRY_SECS = 900  # device retry hint when there is nothing to show


# ---------------------------------------------------------------- device auth

def require_device_token(request: Request) -> None:
    auth = request.headers.get("authorization", "")
    with db.connect() as conn:
        token = db.get_setting(conn, "device_token")
    if not (auth.startswith("Bearer ") and secrets.compare_digest(auth[7:], token or "")):
        raise HTTPException(status_code=401, detail="bad device token")


# ---------------------------------------------------------------- device API

@app.get("/api/device/{device_id}/frame/info", dependencies=[Depends(require_device_token)])
def frame_info(device_id: str):
    with db.connect() as conn:
        db.touch_device(conn, device_id)
        interval = int(db.get_setting(conn, "update_interval_secs") or 3600)
        frame = frames.current_frame(conn)
        conn.commit()
    if frame is None:
        return Response(status_code=204, headers={"X-Next-Wake-Secs": str(FALLBACK_RETRY_SECS)})
    return {
        "hash": frame["hash"],
        "frame_bytes": pipeline.FRAME_BYTES,
        "next_wake_secs": interval,
        "width": pipeline.PANEL_WIDTH,
        "height": pipeline.PANEL_HEIGHT,
        "format": pipeline.FORMAT_ID,
    }


@app.get("/api/device/{device_id}/frame", dependencies=[Depends(require_device_token)])
def frame_bytes(device_id: str, request: Request):
    with db.connect() as conn:
        db.touch_device(conn, device_id)
        frame = frames.current_frame(conn)
        conn.commit()
    if frame is None:
        return Response(status_code=204)
    if request.headers.get("if-none-match", "").strip('"') == frame["hash"]:
        return Response(status_code=304, headers={"ETag": f'"{frame["hash"]}"'})
    return FileResponse(
        frame["packed_path"],
        media_type="application/octet-stream",
        headers={"ETag": f'"{frame["hash"]}"', "X-Frame-Hash": frame["hash"]},
    )


class DeviceStatus(BaseModel):
    battery_mv: int | None = None
    rssi: int | None = None
    applied_hash: str | None = None
    fw_version: str | None = None


@app.post("/api/device/{device_id}/status", dependencies=[Depends(require_device_token)])
def device_status(device_id: str, status: DeviceStatus):
    with db.connect() as conn:
        db.touch_device(conn, device_id, **status.model_dump())
        conn.commit()
    return {"ok": True}


# ------------------------------------------------- Snille-compatible endpoint
# Stock Snille/esp32-photoframe firmware fetches a plain image URL with ETag
# caching and dithers on-device. Point its image_url here (same bearer token).

@app.get("/api/snille/image", dependencies=[Depends(require_device_token)])
def snille_image(request: Request):
    with db.connect() as conn:
        db.touch_device(conn, "snille")
        frame = frames.current_frame(conn)
        conn.commit()
    if frame is None:
        raise HTTPException(status_code=404, detail="no active image")
    etag = f'"{frame["hash"]}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    # Serve the device PNG: dithered against the panel's measured colors but
    # written in pure theoretical colors at panel size, so the firmware's
    # is_processed() check passes and it displays the file without re-dithering.
    return FileResponse(frame["device_path"], media_type="image/png", headers={"ETag": etag})


# ---------------------------------------------------------------------- web UI

def require_admin(request: Request) -> None:
    """Optional HTTP Basic auth for the UI, enabled by setting ADMIN_PASSWORD."""
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        return
    import base64

    auth = request.headers.get("authorization", "")
    if auth.startswith("Basic "):
        try:
            _, _, supplied = base64.b64decode(auth[6:]).decode().partition(":")
            if secrets.compare_digest(supplied, password):
                return
        except Exception:
            pass
    raise HTTPException(status_code=401, headers={"WWW-Authenticate": 'Basic realm="eink-art"'})


ui = Depends(require_admin)


@app.get("/", response_class=HTMLResponse, dependencies=[ui])
def index(request: Request):
    with db.connect() as conn:
        images = conn.execute("SELECT * FROM images ORDER BY id DESC").fetchall()
        devices = conn.execute("SELECT * FROM devices ORDER BY id").fetchall()
        current_id = frames.current_image_id(conn)
        frame = frames.current_frame(conn) if current_id else None
        settings = {
            k: db.get_setting(conn, k)
            for k in (
                "update_interval_secs",
                "mode",
                "auto_rotate",
                "processing_preset",
                "device_token",
            )
        }
        conn.commit()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "images": images,
            "devices": devices,
            "settings": settings,
            "current_id": current_id,
            "frame": frame,
            "now": int(time.time()),
            "uploaded": request.query_params.get("uploaded"),
            "skipped": request.query_params.get("skipped"),
        },
    )


def _ingest_image(conn, filename: str, raw: bytes) -> None:
    """Validate and store one image; raises ValueError on invalid data."""
    try:  # validate + normalize orientation before anything touches disk
        with Image.open(io.BytesIO(raw)) as im:
            im.verify()
    except Exception as exc:
        raise ValueError("not a valid image") from exc
    cur = conn.execute(
        "INSERT INTO images (filename, orig_path, uploaded_at) VALUES (?, '', ?)",
        (filename or "untitled", int(time.time())),
    )
    image_id = cur.lastrowid
    ext = Path(filename or "").suffix.lower() or ".img"
    orig_path = db.ORIGINALS_DIR / f"{image_id}{ext}"
    orig_path.write_bytes(raw)
    conn.execute("UPDATE images SET orig_path = ? WHERE id = ?", (str(orig_path), image_id))
    # thumbnail for the library grid
    with Image.open(io.BytesIO(raw)) as im:
        thumb = ImageOps.exif_transpose(im).convert("RGB")
        thumb.thumbnail((400, 400))
        thumb.save(db.THUMBS_DIR / f"{image_id}.jpg", quality=85)
    # first upload becomes active automatically
    if not db.get_setting(conn, "active_image_id"):
        db.set_setting(conn, "active_image_id", str(image_id))


@app.post("/upload", dependencies=[ui])
async def upload(files: list[UploadFile]):
    uploaded, skipped = 0, 0
    with db.connect() as conn:
        for file in files:
            raw = await file.read()
            try:
                _ingest_image(conn, file.filename or "untitled", raw)
                uploaded += 1
            except ValueError:
                skipped += 1
        conn.commit()
    return RedirectResponse(f"/?uploaded={uploaded}&skipped={skipped}", status_code=303)


@app.post("/images/{image_id}/activate", dependencies=[ui])
def activate(image_id: int):
    with db.connect() as conn:
        db.set_setting(conn, "active_image_id", str(image_id))
        conn.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/images/{image_id}/delete", dependencies=[ui])
def delete_image(image_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        if row:
            Path(row["orig_path"]).unlink(missing_ok=True)
            (db.THUMBS_DIR / f"{image_id}.jpg").unlink(missing_ok=True)
            for f in conn.execute("SELECT * FROM frames WHERE image_id = ?", (image_id,)):
                Path(f["packed_path"]).unlink(missing_ok=True)
                Path(f["preview_path"]).unlink(missing_ok=True)
                if f["device_path"]:
                    Path(f["device_path"]).unlink(missing_ok=True)
            conn.execute("DELETE FROM frames WHERE image_id = ?", (image_id,))
            conn.execute("DELETE FROM images WHERE id = ?", (image_id,))
            if db.get_setting(conn, "active_image_id") == str(image_id):
                db.set_setting(conn, "active_image_id", "")
        conn.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/settings", dependencies=[ui])
async def update_settings(request: Request):
    form = await request.form()
    with db.connect() as conn:
        interval = max(60, int(form.get("update_interval_secs", 3600)))
        db.set_setting(conn, "update_interval_secs", str(interval))
        db.set_setting(conn, "mode", "cycle" if form.get("mode") == "cycle" else "single")
        db.set_setting(conn, "auto_rotate", "1" if form.get("auto_rotate") else "0")
        preset = str(form.get("processing_preset", ""))
        if preset in pipeline.PRESETS:
            db.set_setting(conn, "processing_preset", preset)
        conn.commit()
    return RedirectResponse("/", status_code=303)


@app.get("/thumbs/{image_id}.jpg", dependencies=[ui])
def thumb(image_id: int):
    path = db.THUMBS_DIR / f"{image_id}.jpg"
    if not path.exists():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/jpeg")


@app.get("/preview/{image_id}.png", dependencies=[ui])
def preview(image_id: int):
    """On-screen preview of exactly what the panel will show (dithered 6-color)."""
    with db.connect() as conn:
        try:
            frame = frames.get_frame(conn, image_id)
        except KeyError:
            raise HTTPException(status_code=404)
        conn.commit()
    return FileResponse(frame["preview_path"], media_type="image/png")


@app.get("/healthz")
def healthz():
    return {"ok": True}
