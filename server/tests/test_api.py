import io
import importlib

import pytest
from PIL import Image


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EINK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    # Reload so module-level DATA_DIR paths pick up the env var.
    from app import db as db_mod

    importlib.reload(db_mod)
    from app import frames as frames_mod, main as main_mod

    importlib.reload(frames_mod)
    importlib.reload(main_mod)

    from fastapi.testclient import TestClient

    with TestClient(main_mod.app) as c:
        yield c


def png_bytes(color=(10, 120, 200)):
    buf = io.BytesIO()
    Image.new("RGB", (1200, 1600), color).save(buf, format="PNG")
    return buf.getvalue()


def upload_png(client, color=(10, 120, 200), name="art.png"):
    return client.post(
        "/upload",
        files={"files": (name, png_bytes(color), "image/png")},
        follow_redirects=False,
    )


def device_token(client):
    from app import db

    with db.connect() as conn:
        return db.get_setting(conn, "device_token")


def auth(client):
    return {"Authorization": f"Bearer {device_token(client)}"}


def test_device_auth_required(client):
    assert client.get("/api/device/frame1/frame/info").status_code == 401
    bad = {"Authorization": "Bearer wrong"}
    assert client.get("/api/device/frame1/frame/info", headers=bad).status_code == 401


def test_no_active_image_returns_204(client):
    r = client.get("/api/device/frame1/frame/info", headers=auth(client))
    assert r.status_code == 204


def test_full_device_flow(client):
    assert upload_png(client).status_code == 303  # first upload auto-activates

    info = client.get("/api/device/frame1/frame/info", headers=auth(client))
    assert info.status_code == 200
    body = info.json()
    assert body["frame_bytes"] == 960_000
    assert body["next_wake_secs"] == 3600
    assert body["format"] == "spectra6-4bpp-dual"

    r = client.get("/api/device/frame1/frame", headers=auth(client))
    assert r.status_code == 200
    assert len(r.content) == 960_000
    assert r.headers["x-frame-hash"] == body["hash"]

    # hash-gated: If-None-Match short-circuits the 960KB download
    r304 = client.get(
        "/api/device/frame1/frame",
        headers={**auth(client), "If-None-Match": f'"{body["hash"]}"'},
    )
    assert r304.status_code == 304

    # status report lands in the device table
    r = client.post(
        "/api/device/frame1/status",
        headers=auth(client),
        json={"battery_mv": 3900, "fw_version": "0.1.0", "applied_hash": body["hash"]},
    )
    assert r.status_code == 200


def test_changing_image_changes_hash(client):
    upload_png(client, (10, 120, 200))
    h1 = client.get("/api/device/d/frame/info", headers=auth(client)).json()["hash"]
    upload_png(client, (200, 30, 30), name="art2.png")
    # second upload is not auto-activated; activate image 2 via UI route
    assert client.post("/images/2/activate", follow_redirects=False).status_code == 303
    h2 = client.get("/api/device/d/frame/info", headers=auth(client)).json()["hash"]
    assert h1 != h2


def test_interval_setting_reflected_in_info(client):
    upload_png(client)
    client.post(
        "/settings",
        data={"update_interval_secs": "1800", "mode": "single"},
        follow_redirects=False,
    )
    info = client.get("/api/device/d/frame/info", headers=auth(client)).json()
    assert info["next_wake_secs"] == 1800


def test_snille_endpoint_serves_device_ready_png_with_etag(client):
    upload_png(client)
    r = client.get("/api/snille/image", headers=auth(client))
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.size == (1200, 1600)
        # Every pixel must exactly match the firmware's theoretical palette so
        # image_processor_is_processed() passes and no on-device re-dither runs.
        colors = {rgb for _, rgb in im.convert("RGB").getcolors(maxcolors=16)}
    theoretical = {
        (0, 0, 0), (255, 255, 255), (255, 255, 0),
        (255, 0, 0), (0, 0, 255), (0, 255, 0),
    }
    assert colors <= theoretical
    r304 = client.get(
        "/api/snille/image",
        headers={**auth(client), "If-None-Match": r.headers["etag"]},
    )
    assert r304.status_code == 304


def test_preview_shows_measured_panel_colors(client):
    upload_png(client, (255, 255, 255))  # pure white source
    r = client.get("/preview/1.png")
    with Image.open(io.BytesIO(r.content)) as im:
        colors = {rgb for _, rgb in im.convert("RGB").getcolors(maxcolors=16)}
    assert colors == {(190, 200, 200)}  # measured white, not pure white
    r = client.get("/api/snille/image", headers=auth(client))
    with Image.open(io.BytesIO(r.content)) as im:
        colors = {rgb for _, rgb in im.convert("RGB").getcolors(maxcolors=16)}
    assert colors == {(255, 255, 255)}  # device PNG uses theoretical white


def gradient_png():
    im = Image.new("RGB", (1200, 1600))
    px = im.load()
    for y in range(0, 1600, 16):
        for x in range(0, 1200, 16):
            block = (x * 255 // 1200, y * 255 // 1600, 128)
            for dy in range(16):
                for dx in range(16):
                    px[x + dx, y + dy] = block
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_preset_change_invalidates_frame(client):
    client.post(
        "/upload",
        files={"files": ("grad.png", gradient_png(), "image/png")},
        follow_redirects=False,
    )
    h1 = client.get("/api/device/d/frame/info", headers=auth(client)).json()["hash"]
    client.post(
        "/settings",
        data={"update_interval_secs": "3600", "mode": "single",
              "auto_rotate": "on", "processing_preset": "off"},
        follow_redirects=False,
    )
    h2 = client.get("/api/device/d/frame/info", headers=auth(client)).json()["hash"]
    assert h1 != h2


def test_bulk_upload(client):
    r = client.post(
        "/upload",
        files=[
            ("files", ("a.png", png_bytes((10, 20, 30)), "image/png")),
            ("files", ("b.png", png_bytes((200, 20, 30)), "image/png")),
            ("files", ("junk.txt", b"not an image", "text/plain")),
        ],
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/?uploaded=2&skipped=1"

    from app import db

    with db.connect() as conn:
        rows = conn.execute("SELECT id, filename FROM images ORDER BY id").fetchall()
        assert [row["filename"] for row in rows] == ["a.png", "b.png"]
        # first valid image of the batch became active
        assert db.get_setting(conn, "active_image_id") == str(rows[0]["id"])
    # both get thumbnails and previews
    assert client.get("/thumbs/1.jpg").status_code == 200
    assert client.get("/preview/2.png").status_code == 200


def test_ui_pages_render(client):
    assert client.get("/").status_code == 200
    upload_png(client)
    assert client.get("/").status_code == 200
    assert client.get("/thumbs/1.jpg").status_code == 200
    assert client.get("/preview/1.png").status_code == 200


def test_delete_image_clears_active(client):
    upload_png(client)
    assert client.post("/images/1/delete", follow_redirects=False).status_code == 303
    r = client.get("/api/device/d/frame/info", headers=auth(client))
    assert r.status_code == 204


def test_admin_password_protects_ui(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "hunter2")
    assert client.get("/").status_code == 401
    import base64

    ok = {"Authorization": "Basic " + base64.b64encode(b"admin:hunter2").decode()}
    assert client.get("/", headers=ok).status_code == 200
    # device API is token-authed, not admin-authed
    assert client.get("/api/device/d/frame/info", headers=auth(client)).status_code in (200, 204)
