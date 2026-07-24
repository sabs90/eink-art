# Architecture

## Goals & constraints

- Display fine art on a 13.3" Spectra-6 e-paper frame, updating **hourly**.
- **Battery powered** → the device must spend almost all its time in deep sleep.
- Images are **local uploads** managed through a web UI (no external photo services in v1).
- Runs as a **single Docker container on a Synology NAS**.
- Priority: **get a picture on the wall fast**, then iterate.

## The core idea: a dumb device, a smart server

The device has no image-processing responsibilities. The server converts a source image
all the way into the exact 960,000 bytes the panel wants and caches that blob. The device
fetches it and blits it. Everything you'd want to change (which image, how often, how it's
cropped/dithered) lives on the server and is editable from the web UI — **no reflashing**.

```
 SOURCE IMAGE (jpg/png, any size)
        │  server-side pipeline (Pillow + NumPy)
        ▼
 1. fit/crop to 1200×1600
 2. map to 6-color Spectra palette + Floyd–Steinberg dither
 3. pack to 4bpp, split into master (left 600px) + slave (right 600px)
        ▼
 PACKED FRAME  (960,000 bytes, cached on disk, addressed by content hash)
        │  HTTP GET
        ▼
 DEVICE  → writes master half + slave half to the two SPI controllers → refresh
```

## Components

### 1. Firmware (ESP32-S3)

**As built:** stock [Snille/esp32-photoframe](https://github.com/Snille/esp32-photoframe)
plus our board port for the Waveshare driver board
([firmware/waveshare-13.3e6-port/](../firmware/waveshare-13.3e6-port/)). Its 13.3"
Spectra-6 panel driver matches Waveshare's command set exactly, and it brings deep sleep,
WiFi provisioning, battery reporting, and ETag-cached fetching for free.

One deviation from the original plan: Snille's firmware decodes and dithers **on-device**
(the S3 has plenty of PSRAM), fetching a plain image URL. So the device is pointed at
`/api/snille/image`, which serves a **device-ready PNG** with an ETag. The server runs
the full color pipeline itself (exposure/saturation/tone-map/CDR, then dithering against
the panel's *measured* pigment colors — ported from upstream's
`@aitjcize/epaper-image-convert`) and writes the result in pure theoretical palette
colors at panel size. That satisfies the firmware's `image_processor_is_processed()`
check, so the frame displays the file untouched instead of re-dithering it, and the
server-side preview (rendered with the measured colors) stays an honest simulation of
the panel. The raw-frame device API below remains implemented and tested, ready for a
future minimal firmware.

Wake cycle (raw-frame API design):

1. Wake from deep sleep (RTC timer).
2. Connect to WiFi (~8 s).
3. `GET /api/device/{id}/frame/info` → `{ hash, next_wake_secs, ... }`.
4. If `hash` == the hash stored in RTC memory → **skip download**, go to step 7.
5. `GET /api/device/{id}/frame` → stream 960 KB into PSRAM.
6. Blit master half + slave half to the panel; full refresh (~20–30 s).
7. Store new `hash` in RTC memory, report battery voltage, deep sleep for `next_wake_secs`.

The 16 MB PSRAM comfortably holds a full frame, so we fetch-then-blit rather than
streaming directly to the panel (simpler, more robust).

### 2. Server (Docker on Synology) — FastAPI

| Concern | Choice |
|---|---|
| Web framework | **FastAPI** (async, serves both the UI and the device API) |
| Image pipeline | **Pillow + NumPy** (crop, palette map, dither, bit-pack) |
| State | **SQLite** (settings, image library metadata, device state) |
| Storage | `/data` volume: original uploads + cached packed frames |
| UI | Server-rendered **HTMX** pages (minimal JS) for v1 |
| Auth | Per-device bearer token; UI behind LAN + simple password |

Responsibilities:

- **Library**: store uploaded images and their metadata.
- **Selection**: decide which image is "current" (v1: a single active image or a simple
  rotation; scheduling comes later — see [roadmap](roadmap.md)).
- **Pipeline**: convert the current image to a packed frame, cache it, compute its hash.
- **Device API**: serve `frame/info` and `frame` (see [device-api.md](device-api.md)).
- **UI**: upload/pick image, set update frequency, preview the dithered result, see device
  status (last seen, battery).

### 3. Data model (v1)

```
settings         ( key, value )                      # update_interval_secs, active_image_id, ...
images           ( id, filename, uploaded_at, orig_path )
frames           ( image_id, hash, packed_path, params_json, built_at )  # cache
devices          ( id, token, last_seen, battery_mv, current_hash )
```

## Request flow (happy path)

```
Device                         Server
  │  GET /frame/info (Bearer)    │
  │─────────────────────────────►│  look up active image → ensure packed frame exists
  │                              │  (build+cache if missing) → return {hash, next_wake_secs}
  │◄─────────────────────────────│
  │  hash changed? yes           │
  │  GET /frame (Bearer)         │
  │─────────────────────────────►│  stream cached 960KB packed frame
  │◄═════════════════════════════│
  │  blit + refresh + sleep      │
```

## Key design decisions

- **Server pre-packs the frame.** The device never decodes JPEG or dithers. This is the
  single most important decision — it makes the firmware trivial and the panel format a
  server concern. See [frame-format.md](frame-format.md).
- **Hash-gated downloads.** Saves battery: an unchanged hourly wake costs ~1 WiFi
  round-trip, not a 960 KB transfer + 30 s refresh.
- **Server dictates cadence.** `next_wake_secs` is returned by the server, so update
  frequency is a UI setting, not firmware.
- **Content-addressed frame cache.** The packed frame is keyed by a hash of
  (image + processing params). Changing the image or dither settings yields a new hash,
  which is exactly the signal the device uses to decide whether to redraw.

## Open questions

- ~~Exact Spectra-6 nibble color codes~~ — ✅ verified against Waveshare's official demo
  headers; see [frame-format.md](frame-format.md).
- ~~WiFi provisioning~~ — Snille firmware provides Improv/captive-portal provisioning.
- **Color calibration**: the default palette may need per-panel tweaking so reds/greens
  look right. Deferred past MVP (Snille also supports per-device palettes on its side).
