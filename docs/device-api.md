# Device API

The HTTP contract between the ESP32-S3 device and the server. This is the "how does the
display ask for data" piece — deliberately just plain HTTP + a binary blob.

All device endpoints live under `/api/device/{device_id}` and require:

```
Authorization: Bearer <device-token>
```

The token is issued by the server (shown in the web UI) and baked into the firmware config.

---

## `GET /api/device/{id}/frame/info`

The cheap "did anything change?" call. Made on every wake.

**Response** `200 application/json`

```json
{
  "hash": "a1b2c3d4e5f6...",     // content hash of the current packed frame
  "frame_bytes": 960000,          // size the device should expect to download
  "next_wake_secs": 3600,         // how long to deep-sleep after this cycle
  "width": 1200,
  "height": 1600,
  "format": "spectra6-4bpp-dual"  // packing format id (see frame-format.md)
}
```

The device compares `hash` to the value it stored in RTC memory last cycle:

- **unchanged** → skip the frame download, just apply `next_wake_secs` and sleep.
- **changed** → proceed to `GET .../frame`.

`204 No Content` MAY be returned to mean "no active image; sleep and try again later."

---

## `GET /api/device/{id}/frame`

Returns the panel-ready packed frame.

**Response** `200 application/octet-stream`, body = exactly **960,000 bytes**.

```
Content-Type: application/octet-stream
Content-Length: 960000
X-Frame-Hash: a1b2c3d4e5f6...
```

Byte layout is defined in [frame-format.md](frame-format.md): the first 480,000 bytes are
the **master (left) half**, the next 480,000 are the **slave (right) half**.

Supports conditional requests so an unchanged frame is a no-op even if the device skipped
the `info` call:

- Request may send `If-None-Match: "<hash>"`.
- Server replies `304 Not Modified` when the hash matches.

---

## `POST /api/device/{id}/status` (optional, fire-and-forget)

Lets the device report health for display in the UI. Sent right before sleeping.

**Request** `application/json`

```json
{
  "battery_mv": 3820,
  "rssi": -61,
  "applied_hash": "a1b2c3d4e5f6...",   // what it actually drew this cycle
  "fw_version": "0.1.0"
}
```

**Response** `200` (body ignored by device).

---

## `GET /api/snille/image` — Snille-firmware compatibility

The endpoint the frame actually uses today (stock Snille firmware dithers on-device and
fetches a plain image URL). Same bearer token. Returns the server's **pre-dithered
1200×1600 PNG** — every pixel an exact palette color, so on-device quantization is a
lossless 1:1 mapping — with `ETag` support (`If-None-Match` → `304 Not Modified`, and the
e-paper simply retains the last image). The raw-frame endpoints above are the contract
for a future minimal firmware.

---

## Errors & resilience

- On any non-2xx/304 or timeout, the device does **not** redraw; it keeps the current
  image and sleeps for a short fallback (e.g. 15 min) before retrying. This protects
  battery and avoids half-drawn frames.
- The 960 KB download should use a generous read timeout; a partial download must be
  discarded (never blitted).
- All device calls are idempotent and safe to retry.

## Notes

- Everything is unencrypted HTTP over the LAN in v1. If the frame is ever exposed beyond
  the LAN, put it behind the Synology reverse proxy with TLS. The bearer token is the only
  access control.
- Keeping `next_wake_secs` server-controlled means changing the update frequency in the UI
  takes effect on the device's *next* wake — no reflash, no push channel needed.
