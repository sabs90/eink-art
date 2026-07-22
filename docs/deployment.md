# Deploying the server (Synology NAS / Docker)

Self-contained instructions for deploying the eink-art server container. No other
context needed beyond the repo's `server/` directory.

## What this container is

A FastAPI app (Python 3.12) serving:
- a web UI on **port 8080** for managing an art library and settings
- an authenticated device API that a battery-powered e-paper frame polls
  (`/api/snille/image` and `/api/device/...` — see [device-api.md](device-api.md))

State lives entirely in **`/data`** (SQLite DB + image files). No other services,
no external network calls, no database server needed.

## Deploy

Only the **`server/` directory** is needed (Dockerfile, docker-compose.yml,
pyproject.toml, `app/`). Copy it to the NAS (e.g. `/volume1/docker/eink-art/`).

Via Synology **Container Manager → Project → Create**: point at
`server/docker-compose.yml`, or use it as reference:

| Setting | Value | Notes |
|---|---|---|
| Build context | `server/` | plain `docker build`, no build args |
| Port | `8080:8080` | UI + device API on the same port |
| Volume | `eink-data:/data` | REQUIRED — all state; back it up |
| Env `TZ` | e.g. `America/New_York` | affects cycle-mode timing only |
| Env `ADMIN_PASSWORD` | optional | if set, web UI requires HTTP Basic (any username); device API is unaffected |
| Restart | `unless-stopped` | |
| Healthcheck | `GET /healthz` → `{"ok": true}` | already in the Dockerfile |

No secrets are needed at deploy time: the device bearer token is **generated
automatically on first startup** and stored in the volume.

## Post-deploy checklist

1. Open `http://<NAS-IP>:8080` — the UI should load with an empty library.
2. Upload an image (first upload auto-activates).
3. Note the **Device token** shown in the Settings card of the UI.
4. Verify the device endpoint (replace TOKEN):

```bash
curl -s http://<NAS-IP>:8080/healthz
# {"ok":true}
curl -s -H "Authorization: Bearer TOKEN" -o /dev/null -w "%{http_code} %{size_download}\n" \
  http://<NAS-IP>:8080/api/snille/image
# 200 <several hundred KB>  ← the pre-dithered PNG the frame will fetch
```

## Connect the frame (one-time, done on the frame's own web UI)

The physical frame (ESP32 e-paper display, hostname `photoframe`, mDNS name
"PhotoFrame") polls this server. In ITS settings page set:

- **Image URL**: `http://<NAS-IP>:8080/api/snille/image`
- **Auth token**: the device token from step 3 (sent as `Authorization: Bearer`)
- **Rotation interval**: e.g. 60 minutes

The frame deep-sleeps between fetches — its web UI is only reachable while awake
(wake it with its BOOT button). Battery/last-seen then appear in this server's UI.

## Operational notes

- **HTTP only, LAN only.** The device API is bearer-token-authed but unencrypted.
  Do not port-forward it. If remote access is ever wanted, put it behind the
  Synology reverse proxy with TLS.
- **Backup** = the `/data` volume (SQLite + originals). Frames cache is rebuilt
  automatically if lost.
- The UI's dither preview shows exactly what the panel will render (the panel
  shows 6 colors only — this is expected, not a bug).
- Changing an image/settings takes effect at the frame's NEXT wake (up to one
  rotation interval later). Nothing pushes to the device.
