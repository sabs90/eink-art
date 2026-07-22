# Waveshare ESP32-S3-ePaper-13.3E6 board port

Adds the Waveshare ESP32-S3-ePaper-13.3E6 driver board to Snille/esp32-photoframe as a
selectable board (`BOARD_DRIVER_WAVESHARE_EPAPER_133E6`).

- `files/board_waveshare_epaper_133e6.h` — pin map (from Waveshare's official demo
  `03_E-Paper_Example/DEV_Config.h`)
- `files/driver_waveshare_epaper_133e6.c` — board HAL (modeled on the XIAO EE02 driver,
  which drives the same 13.3" panel; battery ADC per Waveshare's `01_ADC_Test` demo)
- `files/sdkconfig.defaults.waveshare_epaper_133e6` — 32MB OPI flash + build defaults
- `apply.py` — copies the files and patches the four registration points
  (board_hal `Kconfig`, `CMakeLists.txt`, `board_hal.h`, `boards/boards.json`).
  Idempotent; errors out with a clear message if upstream drift breaks an anchor.

Run after every fresh clone or upstream pull:

```bash
python3 apply.py [path-to-esp32-photoframe]
```

Once this port is proven on hardware, the right home for it is an upstream PR — then
this overlay disappears.
