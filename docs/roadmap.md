# Roadmap

Priority: **get a picture on the wall fast**, then harden and add features.

## Milestone 0 — Frame packer (no hardware needed) ✅ DONE

- [x] `server/app/pipeline.py`: source image → 1200×1600 → 6-color Floyd–Steinberg dither
      → 4bpp dual-controller packed bytes.
- [x] Preview PNG of the dithered result (verified visually with real art).
- [x] Unit tests: exact 960,000 bytes, valid nibbles, half-split order, stable hashing.
- [x] Bonus: color codes + nibble order verified against Waveshare's official demo code
      (no longer waiting on hardware for this).

## Milestone 1 — Minimal server + device API ✅ DONE

- [x] FastAPI app with the [device API](device-api.md): `frame/info`, `frame`, `status` —
      plus `/api/snille/image` (ETag'd pre-dithered PNG) for stock Snille firmware.
- [x] SQLite + `/data` volume; active image + cycle mode; frame cache keyed by hash.
- [x] Dockerfile + `docker-compose.yml` for Synology Container Manager.
- [x] Web UI: upload, activate, delete, interval/mode settings, dither preview, device
      status. Optional `ADMIN_PASSWORD` basic auth.
- [x] 17 passing tests + live end-to-end exercise of every endpoint.

## Milestone 2 — First light on hardware  ← WE ARE HERE

- [x] Firmware: stock Snille/esp32-photoframe + our board port
      ([firmware/waveshare-13.3e6-port/](../firmware/waveshare-13.3e6-port/)) —
      pin map, battery ADC, 32MB-OPI sdkconfig, ED2208-NCA panel driver.
- [x] Compile with ESP-IDF v6.0 (toolchain at `~/esp/esp-idf`; see
      [firmware/README.md](../firmware/README.md)) — clean build, incl. the
      `ESPTOOLPY_OCT_FLASH` fix for the WROOM-2's OPI flash.
- [x] Flash over USB (native port `/dev/cu.usbmodem*`); verified boot log: our board
      driver loads, OPI flash + 16MB PSRAM detected, battery reads 4209 mV, 960KB
      frame buffer allocated.
- [x] Provision WiFi via the frame's captive portal (`PhotoFrame - 6DF10`).
- [x] Deploy server container on the NAS (`woodhouse:8080`); frame configured with
      URL rotation mode + bearer token.
- [x] **First light achieved 2026-07-23**: full download → decode → 960KB dual-controller
      render verified over serial. Required fixing an IDF v6.0.2 crash loop
      (`WIFI_PS_NONE` patch in the board port — modem-sleep PHY re-init hit NO_MEM ~20s
      after boot, which also deadlocked rotation via a prematurely-persisted ETag).
- [ ] Full wake→fetch→display→sleep cycle validated on battery at hourly cadence
      (unplug USB, let it run a day).
- [ ] Colors/halves eyeball check against the on-screen preview; battery reading vs
      multimeter.

**Exit:** an uploaded image shows on the panel; changing the image in the UI updates it on
the next wake.

## Milestone 3 — Livable daily use

- [x] Simple rotation (cycle mode) — built into the server already.
- [x] Device status in UI: last seen, battery, firmware version.
- [x] WiFi provisioning — comes with Snille firmware (Improv / captive portal).
- [ ] Field-validate error/retry behavior + battery life over a week of real use.
- [ ] Upstream the board port as a PR to Snille/esp32-photoframe.

## Later / nice-to-have

- Per-panel color calibration workflow (photograph output, tune palette).
- Scheduling (different images by time of day / day of week).
- Crop/framing controls per image in the UI.
- Optional external sources (Immich, Synology Photos, museum open APIs, AI generation) —
  the pipeline already outputs frames, these just add new *inputs*.
- Battery life instrumentation and low-battery notification.

## Risks / watch-items

- **Panel byte format** — the one thing we can't fully verify without hardware. Mitigated
  by M0 preview + the reference repos, confirmed in M2.
- **Battery vs. full-refresh cost** — a 13.3" full refresh is power-hungry; hourly cadence
  keeps duty cycle tiny, but validate real-world battery life in M2/M3.
- **Color fidelity** — Spectra 6 is a limited, muted gamut; art with subtle gradients will
  look very different. Preview-first (M0) sets expectations early.
