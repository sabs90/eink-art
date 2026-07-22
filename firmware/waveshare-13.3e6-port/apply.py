#!/usr/bin/env python3
"""Apply the Waveshare ESP32-S3-ePaper-13.3E6 board port to a Snille
esp32-photoframe checkout.

Usage:  python3 apply.py [path-to-esp32-photoframe]   (default: ../esp32-photoframe)

Idempotent: running twice is a no-op. Copies the new board files and patches
the four registration points (Kconfig, CMakeLists, board_hal.h, boards.json).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
FILES = HERE / "files"
MARKER = "WAVESHARE_EPAPER_133E6"


def patch(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    if new in text:  # replacement already present -> already applied
        print(f"  = {path.name} already patched")
        return
    if old not in text:
        sys.exit(f"ERROR: anchor not found in {path} — upstream changed; patch by hand.\n  anchor: {old[:80]!r}")
    path.write_text(text.replace(old, new, 1))
    print(f"  ~ patched {path.name}")


def main() -> None:
    fw = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent / "esp32-photoframe").resolve()
    hal = fw / "components" / "board_hal"
    if not hal.is_dir():
        sys.exit(f"ERROR: {fw} does not look like an esp32-photoframe checkout")
    print(f"Applying Waveshare 13.3E6 port to {fw}")

    # 1. New files ---------------------------------------------------------
    copies = {
        FILES / "board_waveshare_epaper_133e6.h": hal / "include" / "board_waveshare_epaper_133e6.h",
        FILES / "driver_waveshare_epaper_133e6.c": hal / "src" / "driver_waveshare_epaper_133e6.c",
        FILES / "sdkconfig.defaults.waveshare_epaper_133e6": fw / "boards" / "sdkconfig.defaults.waveshare_epaper_133e6",
    }
    for src, dst in copies.items():
        shutil.copyfile(src, dst)
        print(f"  + {dst.relative_to(fw)}")

    # 2. Kconfig: add board to the BOARD_TYPE choice ----------------------
    patch(
        hal / "Kconfig",
        '        config BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02',
        '''        config BOARD_DRIVER_WAVESHARE_EPAPER_133E6
            bool "Waveshare ESP32-S3-ePaper-13.3E6"
            select EP_DRIVER_ED2208_NCA
            help
                Driver for the Waveshare ESP32-S3-ePaper-13.3E6 driver board
                (ESP32-S3-WROOM-2-N32R16V, 32MB OPI flash / 16MB octal PSRAM)
                with the 13.3" Spectra 6 (E6) 1200x1600 panel, dual-controller
                SPI. Battery voltage via ADC divider on GPIO8 (factor 3).
                No SD card driver wired up yet; no external RTC.

        config BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02''',
    )

    # 3. CMakeLists: compile the driver when selected ---------------------
    patch(
        hal / "CMakeLists.txt",
        'elseif(CONFIG_BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02)',
        'elseif(CONFIG_BOARD_DRIVER_WAVESHARE_EPAPER_133E6)\n'
        '    list(APPEND SRCS "src/driver_waveshare_epaper_133e6.c")\n'
        'elseif(CONFIG_BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02)',
    )

    # 4. board_hal.h: enum entry + include selection ----------------------
    patch(
        hal / "include" / "board_hal.h",
        '    BOARD_TYPE_SEEEDSTUDIO_XIAO_EE02,',
        '    BOARD_TYPE_WAVESHARE_EPAPER_133E6,\n    BOARD_TYPE_SEEEDSTUDIO_XIAO_EE02,',
    )
    patch(
        hal / "include" / "board_hal.h",
        '#elif defined(CONFIG_BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02)',
        '#elif defined(CONFIG_BOARD_DRIVER_WAVESHARE_EPAPER_133E6)\n'
        '#include "board_waveshare_epaper_133e6.h"\n'
        '#elif defined(CONFIG_BOARD_DRIVER_SEEEDSTUDIO_XIAO_EE02)',
    )

    # 5. WiFi modem power-save workaround ---------------------------------
    # On this board (IDF v6.0.2) modem-sleep's PHY re-enable path crashes with
    # ESP_ERR_NO_MEM in phy_track_pll_init (pm_dream -> esp_phy_enable ->
    # esp_timer_create) ~20s after boot, causing a reboot loop. Disabling WiFi
    # power save removes the pm_dream path; battery impact is negligible since
    # the frame deep-sleeps between rotations. Revisit when upstream/IDF fixes.
    patch(
        fw / "main" / "wifi_manager.c",
        "    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_MIN_MODEM));  // Enable power save at boot/connect",
        "    // WAVESHARE_EPAPER_133E6: WIFI_PS_MIN_MODEM triggers a NO_MEM crash loop in\n"
        "    // phy_track_pll_init on IDF v6.0.2 (pm_dream PHY re-enable). Keep PS off.\n"
        "    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));",
    )

    # 6. boards.json: register for build tooling --------------------------
    boards_path = fw / "boards" / "boards.json"
    boards = json.loads(boards_path.read_text())
    if not any(b["id"] == "waveshare_epaper_133e6" for b in boards):
        boards.insert(
            0,
            {
                "id": "waveshare_epaper_133e6",
                "label": "Waveshare ESP32-S3-ePaper-13.3E6",
                "display": '13.3" 6-color',
                "resolution": [1200, 1600],
                "storage": "Internal flash",
                "chip": "esp32s3",
                "flash_size": "32MB",
                "url": "https://www.waveshare.com/esp32-s3-epaper-13.3e6.htm",
            },
        )
        boards_path.write_text(json.dumps(boards, indent=1) + "\n")
        print("  ~ patched boards.json")
    else:
        print("  = boards.json already patched")

    print("Done. Build with:\n"
          f"  cd {fw}\n"
          "  idf.py -DSDKCONFIG_DEFAULTS=\"sdkconfig.defaults;boards/sdkconfig.defaults.waveshare_epaper_133e6\" build")


if __name__ == "__main__":
    main()
