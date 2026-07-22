#ifndef BOARD_WAVESHARE_EPAPER_133E6_H
#define BOARD_WAVESHARE_EPAPER_133E6_H

#include "driver/gpio.h"

// Board Info
#define BOARD_HAL_NAME "waveshare_epaper_133e6"
#define BOARD_HAL_TYPE BOARD_TYPE_WAVESHARE_EPAPER_133E6

// Buttons: only BOOT (GPIO0) is user-readable on this board; no rotate/clear
// buttons. RESET is a hard reset line, not a GPIO.
#define BOARD_HAL_WAKEUP_KEY GPIO_NUM_0
#define BOARD_HAL_WAKEUP_KEY_NAME "BOOT button"
#define BOARD_HAL_ROTATE_KEY GPIO_NUM_NC
#define BOARD_HAL_CLEAR_KEY GPIO_NUM_NC

// SPI Pins (from Waveshare demo: example/.../03_E-Paper_Example/DEV_Config.h)
#define BOARD_HAL_SPI_SCLK_PIN GPIO_NUM_9
#define BOARD_HAL_SPI_MOSI_PIN GPIO_NUM_46
#define BOARD_HAL_SPI_MISO_PIN GPIO_NUM_NC

// E-Paper Display Pins (13.3" Spectra 6 / E6, dual-controller)
#define BOARD_HAL_EPD_DC_PIN GPIO_NUM_11
#define BOARD_HAL_EPD_CS_PIN GPIO_NUM_10   // master (left half)
#define BOARD_HAL_EPD_CS1_PIN GPIO_NUM_3   // slave (right half)
#define BOARD_HAL_EPD_RST_PIN GPIO_NUM_2
#define BOARD_HAL_EPD_BUSY_PIN GPIO_NUM_12
#define BOARD_HAL_EPD_ENABLE_PIN GPIO_NUM_1  // EPD_PWR (9-pin panel connector)

// Display Configuration
#define BOARD_HAL_DISPLAY_ROTATION_DEG 0

#endif  // BOARD_WAVESHARE_EPAPER_133E6_H
