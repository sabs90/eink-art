# eink-art

A hourly-updating fine-art display built on the **Waveshare ESP32-S3-ePaper-13.3E6**
(13.3" E Ink Spectra 6, 6-color, 1200×1600).

A small server runs in Docker on a Synology NAS. It stores an image library, does all
the image processing, and hands the battery-powered e-paper frame a **panel-ready binary
frame** over WiFi. The device stays dumb: wake → check if the picture changed → download
960 KB of packed pixels → blit to the panel → deep sleep.

```
┌──────────────── Synology NAS (Docker) ────────────────┐
│  Web UI  ──►  FastAPI server  ──►  SQLite (settings)   │
│  upload/       - image pipeline    /data (images +     │
│  pick/         - frame cache        packed .bin frames)│
│  frequency     - device API                            │
└───────────────────────┬────────────────────────────────┘
                        │ HTTP over LAN
                        ▼
              ESP32-S3 firmware (thin client)
              wake → hash check → fetch frame → blit → sleep
```

## Why this shape

- **The server does the hard work** (crop, dither to 6 colors, pack to the panel's
  format). The device just streams bytes to the panel. This keeps the firmware tiny and
  robust, and lets you change images/frequency from the web UI without reflashing.
- **The wire protocol is just HTTP.** The device asks *"did the picture change?"* (cheap
  hash check), and only downloads the 960 KB frame when it did. See
  [docs/device-api.md](docs/device-api.md).

## Hardware

| | |
|---|---|
| Panel | 13.3" E Ink Spectra 6 (E6), 1200×1600, colors: black/white/red/yellow/blue/green |
| MCU | ESP32-S3-WROOM-2-N32R16V — 32 MB flash, 16 MB PSRAM, WiFi/BT |
| Frame size | 960,000 bytes (4 bpp, dual SPI controller: 480 KB left + 480 KB right) |
| Full refresh | ~20–30 s |
| Power | Battery (deep-sleep between hourly updates) |

## Repo layout

```
docs/                          architecture, protocol spec, frame-format spec, roadmap
server/                        Dockerized FastAPI app (pipeline + web UI + device API)
firmware/waveshare-13.3e6-port/  board port applied onto Snille/esp32-photoframe
firmware/esp32-photoframe/     upstream firmware clone (gitignored; see firmware/README.md)
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — the full design and component breakdown
- [docs/deployment.md](docs/deployment.md) — **deploying the server container (self-contained; start here for NAS deploy)**
- [docs/device-api.md](docs/device-api.md) — the HTTP contract between device and server
- [docs/frame-format.md](docs/frame-format.md) — the 960 KB Spectra-6 packing format
- [docs/roadmap.md](docs/roadmap.md) — MVP scope and what comes after

## Prior art we build on

- [Snille/esp32-photoframe](https://github.com/Snille/esp32-photoframe) — firmware base (13.3 E6, deep sleep, raw-frame fetch)
- [aitjcize/esp32-photoframe-server](https://github.com/aitjcize/esp32-photoframe-server) — server/dashboard reference
- [stephanebhiri/esp32-eink-spectra6-display](https://github.com/stephanebhiri/esp32-eink-spectra6-display) — dual-controller packing reference

## Quick start (server)

```bash
cd server
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                      # 17 tests
.venv/bin/uvicorn app.main:app        # UI at http://localhost:8000
```

Deploy on the NAS: point Synology Container Manager at
[server/docker-compose.yml](server/docker-compose.yml).

Firmware build + flash: [firmware/README.md](firmware/README.md).

## Status

Server complete and tested. Firmware compiled, **flashed to the board, and WiFi
provisioned** (boots cleanly: OPI flash, 16MB PSRAM, battery ADC all verified on
hardware). Remaining: deploy the server container on the NAS
([docs/deployment.md](docs/deployment.md)), point the frame at it, first-light image
checks. See [docs/roadmap.md](docs/roadmap.md).
