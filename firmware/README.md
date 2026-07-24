# Firmware

The frame runs [Snille/esp32-photoframe](https://github.com/Snille/esp32-photoframe)
(ESP-IDF based), plus our board port for the **Waveshare ESP32-S3-ePaper-13.3E6**.
The upstream checkout lives at `firmware/esp32-photoframe/` (gitignored — it's a plain
clone); everything of ours lives in [waveshare-13.3e6-port/](waveshare-13.3e6-port/).

## Why Snille instead of a from-scratch client?

Its 13.3" Spectra 6 panel driver (`epaper_driver_ed2208_nca`) matches the Waveshare
panel's command set exactly (verified against Waveshare's official demo), and it brings
deep-sleep wake cycles, on-device JPEG/PNG decode + dithering, ETag-cached fetching,
battery reporting, WiFi provisioning, and a device web UI — all battle-tested.

Consequence for the server: the device fetches a **plain image URL** (our server's
`/api/snille/image`, which serves a device-ready PNG with an ETag), rather than our
custom raw-frame API. The raw-frame API ([docs/device-api.md](../docs/device-api.md))
still exists for a future minimal firmware.

The server does all color processing itself (saturation/tone-map/CDR + dithering
against the panel's *measured* pigment colors, ported from upstream's
`@aitjcize/epaper-image-convert`) and writes the PNG in pure theoretical palette
colors at 1200×1600. That makes the firmware's `image_processor_is_processed()`
check pass, so it displays the file untouched — no on-device re-dither, shorter
awake time. On the serial log expect `Image already processed, skipping processing`;
if you instead see `Pixel (x,y) color (...) not in palette`, the server sent a
non-device-ready image and the firmware fell back to reprocessing it.

## Setup

```bash
# 1. Get the firmware (once)
git clone https://github.com/Snille/esp32-photoframe firmware/esp32-photoframe

# 2. Apply our board port (idempotent; re-run after upstream pulls)
python3 firmware/waveshare-13.3e6-port/apply.py

# 3. Build (needs ESP-IDF v6.0 — the version upstream CI uses for S3 boards —
#    plus Node.js for the webapp/splash steps)
cd firmware/esp32-photoframe
. ~/esp/esp-idf/export.sh
python3 build.py --board waveshare_epaper_133e6      # webapp + splash + firmware

# 4. Flash over USB
idf.py -p /dev/cu.usbmodem* flash monitor
```

ESP-IDF v6.0 install (macOS):

```bash
git clone --depth 1 --branch release/v6.0 --recurse-submodules --shallow-submodules \
    https://github.com/espressif/esp-idf.git ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
```

## Configure the device

After first boot, provision WiFi (Improv over USB, or the firmware's captive portal),
then in the firmware's own web UI set:

- **Image URL**: `http://<NAS-IP>:8080/api/snille/image`
- **Auth token**: the *device token* shown in the eink-art server UI (sent as
  `Authorization: Bearer …`)
- **Rotation interval**: how often to wake and fetch (e.g. 60 min) — this is the
  device-side counterpart of the server's update interval

## Watching serial logs

The board exposes **two** USB serial ports — logs are only on the UART0 one:

- `/dev/cu.wchusbserial*` → **UART0 console: all logs, 115200 baud** ← use this
- `/dev/cu.usbmodem*` → native USB: flashing only (console deliberately not routed
  here — a host holding the port open without draining it can stall the firmware)

```bash
# ESP-IDF monitor (best: auto-decodes crash backtraces; exit Ctrl+])
cd firmware/esp32-photoframe && . ~/esp/esp-idf/export.sh
idf.py -p /dev/cu.wchusbserial* monitor

# or PlatformIO
pio device monitor -p /dev/cu.wchusbserial* -b 115200

# or plain screen (exit: Ctrl+A then K)
screen /dev/cu.wchusbserial* 115200
```

Expect **silence during deep sleep** — that's normal operation, not a dead board. On
wake (hourly timer or BOOT press) the boot sequence scrolls by, the frame does its
work, then goes silent again when it re-sleeps. The web UI is likewise only reachable
while awake; activity on it resets the auto-sleep countdown.

## Bring-up checklist (first light)

1. Upload a bold, simple test image in the server UI (hard edges, all 6 colors).
2. Watch `idf.py monitor` on UART0 (GPIO43 TX / GPIO44 RX if native USB console is quiet).
3. Verify: colors correct (not swapped), left/right halves not mirrored/swapped,
   no vertical seam offset. If halves are swapped, swap `BOARD_HAL_EPD_CS_PIN` /
   `BOARD_HAL_EPD_CS1_PIN` in the board header.
4. Check reported battery voltage against a multimeter; calibrate scale in the
   firmware UI if off (divider factor 3 is from Waveshare's demo).

## Board port summary

| | |
|---|---|
| Module | ESP32-S3-WROOM-2-N32R16V — 32MB **OPI** flash (QIO won't boot), 16MB octal PSRAM |
| Panel driver | `EP_DRIVER_ED2208_NCA` (dual-controller 13.3" Spectra 6) |
| EPD pins | SCLK 9, MOSI 46, DC 11, CS(master) 10, CS1(slave) 3, RST 2, BUSY 12, PWR 1 |
| Battery | ADC1_CH7 (GPIO8), divider ×3, no load switch |
| Buttons | BOOT (GPIO0) = wake; no rotate/clear buttons |
| Charge status / USB sense | not GPIO-readable; server infers from voltage trend |
