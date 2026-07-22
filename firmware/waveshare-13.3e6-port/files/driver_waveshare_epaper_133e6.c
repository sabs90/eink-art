#include "battery_adc.h"
#include "board_hal.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "epaper.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "board_hal_ws133e6";

// Waveshare ESP32-S3-ePaper-13.3E6 battery sensing, per the official demo
// (example/ESP-IDF-5.5.1/01_ADC_Test): VBAT divider on GPIO8 = ADC1_CH7,
// factor 3 (the demo computes volts as 0.001 * mv * 3). No load switch —
// the divider is hardwired, so there is no enable pin to toggle/hold.
#define VBAT_ADC_CHANNEL ADC_CHANNEL_7  // GPIO8
#define VBAT_VOLTAGE_DIVIDER 3.0f

#ifndef VBAT_CAL_SCALE_DEFAULT
#define VBAT_CAL_SCALE_DEFAULT 1.0f
#endif

static battery_adc_t *vbat_adc = NULL;

esp_err_t board_hal_init(void)
{
    ESP_LOGI(TAG, "Initializing Waveshare ePaper-13.3E6 Board HAL");

    // Initialize SPI bus
    spi_bus_config_t bus_cfg = {
        .mosi_io_num = BOARD_HAL_SPI_MOSI_PIN,
        .miso_io_num = -1,
        .sclk_io_num = BOARD_HAL_SPI_SCLK_PIN,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = 1200 * 1600 / 2 + 100,  // Sufficient for 13.3" EPD
    };
    ESP_ERROR_CHECK(spi_bus_initialize(SPI2_HOST, &bus_cfg, SPI_DMA_CH_AUTO));

    // Initialize E-Paper Display Port (dual-controller: CS = left, CS1 = right;
    // the panel driver also owns the EPD power-enable pin incl. sleep holds)
    epaper_config_t ep_cfg = {
        .spi_host = SPI2_HOST,
        .pin_cs = BOARD_HAL_EPD_CS_PIN,
        .pin_dc = BOARD_HAL_EPD_DC_PIN,
        .pin_rst = BOARD_HAL_EPD_RST_PIN,
        .pin_busy = BOARD_HAL_EPD_BUSY_PIN,
        .pin_cs1 = BOARD_HAL_EPD_CS1_PIN,
        .pin_enable = BOARD_HAL_EPD_ENABLE_PIN,
    };
    epaper_init(&ep_cfg);

    // Shared, eFuse-calibrated + averaged battery ADC reader. No enable pin:
    // the divider is permanently connected on this board.
    battery_adc_config_t vbat_cfg = {
        .unit = ADC_UNIT_1,
        .channel = VBAT_ADC_CHANNEL,
        .atten = ADC_ATTEN_DB_12,
        .enable_pin = -1,
        .settle_ms = 0,
        .samples = 8,
        .divider = VBAT_VOLTAGE_DIVIDER,
        .cal_scale = 1.0f,  // per-unit correction applied via s_vbat_cal_scale
    };
    esp_err_t ret = battery_adc_create(&vbat_cfg, &vbat_adc);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Battery ADC init failed: %s", esp_err_to_name(ret));
        return ret;
    }

    return ESP_OK;
}

esp_err_t board_hal_prepare_for_sleep(void)
{
    ESP_LOGI(TAG, "Preparing 13.3E6 for sleep");

    epaper_enter_deepsleep();

    if (vbat_adc) {
        battery_adc_destroy(vbat_adc);
        vbat_adc = NULL;
    }

    return ESP_OK;
}

bool board_hal_is_battery_connected(void)
{
    return board_hal_get_battery_voltage() > 2500;
}

// Lowest believable resting voltage for a running pack; reads below this are
// treated as WiFi-TX rail sag. Same rationale/values as the XIAO EE02 driver.
#define VBAT_MIN_PLAUSIBLE_MV 3300
#define VBAT_SUSPECT_DROP_MV 300
#define VBAT_CONFIRM_TOLERANCE_MV 150
#define VBAT_REQUIRED_AGREEMENTS 3

// One reading per wake, primed before WiFi starts (see EE02 driver for the
// full explanation of the cache + sag-confirmation scheme mirrored here).
static int s_vbat_cached_mv = -1;
static float s_vbat_cal_scale = VBAT_CAL_SCALE_DEFAULT;

RTC_DATA_ATTR static int s_vbat_last_confirmed_mv = -1;
RTC_DATA_ATTR static int s_vbat_pending_mv = -1;
RTC_DATA_ATTR static int s_vbat_pending_streak = 0;

static int apply_vbat_cal(int mv)
{
    return mv > 0 ? (int) ((float) mv * s_vbat_cal_scale + 0.5f) : mv;
}

static int read_vbat_mv_robust(void)
{
    return apply_vbat_cal(battery_adc_read_mv_multi(vbat_adc, 5, VBAT_MIN_PLAUSIBLE_MV));
}

// Require a suspiciously large single-wake drop to repeat across consecutive
// wakes before trusting it; rises are trusted immediately (sag only goes down).
static int confirm_vbat_reading(int raw_mv)
{
    if (raw_mv <= 0) {
        return s_vbat_last_confirmed_mv;
    }
    if (s_vbat_last_confirmed_mv <= 0) {
        s_vbat_last_confirmed_mv = raw_mv;
        s_vbat_pending_mv = -1;
        s_vbat_pending_streak = 0;
        return raw_mv;
    }

    int drop = s_vbat_last_confirmed_mv - raw_mv;
    if (drop < VBAT_SUSPECT_DROP_MV) {
        s_vbat_last_confirmed_mv = raw_mv;
        s_vbat_pending_mv = -1;
        s_vbat_pending_streak = 0;
        return raw_mv;
    }

    int pending_diff = s_vbat_pending_mv > 0 ? raw_mv - s_vbat_pending_mv : 0;
    if (pending_diff < 0)
        pending_diff = -pending_diff;
    if (s_vbat_pending_mv > 0 && pending_diff < VBAT_CONFIRM_TOLERANCE_MV) {
        s_vbat_pending_streak++;
    } else {
        s_vbat_pending_mv = raw_mv;
        s_vbat_pending_streak = 1;
    }

    if (s_vbat_pending_streak >= VBAT_REQUIRED_AGREEMENTS) {
        s_vbat_last_confirmed_mv = raw_mv;
        s_vbat_pending_mv = -1;
        s_vbat_pending_streak = 0;
        return raw_mv;
    }

    return s_vbat_last_confirmed_mv;
}

esp_err_t board_hal_battery_prime_reading(void)
{
    int mv = confirm_vbat_reading(
        apply_vbat_cal(battery_adc_read_mv_multi(vbat_adc, 3, VBAT_MIN_PLAUSIBLE_MV)));
    if (mv <= 0) {
        return ESP_FAIL;
    }
    s_vbat_cached_mv = mv;
    ESP_LOGI(TAG, "Battery primed: %d mV", mv);
    return ESP_OK;
}

int board_hal_get_battery_voltage(void)
{
    if (s_vbat_cached_mv > 0) {
        return s_vbat_cached_mv;
    }
    int mv = confirm_vbat_reading(read_vbat_mv_robust());
    if (mv > 0) {
        s_vbat_cached_mv = mv;
    }
    return mv;
}

int board_hal_get_battery_percent(void)
{
    int voltage = board_hal_get_battery_voltage();
    if (voltage < 0)
        return -1;

    // Simple linear approximation for LiPo: 4.2V = 100%, 3.3V = 0%
    if (voltage >= 4200)
        return 100;
    if (voltage <= 3300)
        return 0;

    return (voltage - 3300) * 100 / (4200 - 3300);
}

bool board_hal_is_charging(void)
{
    // No charger STAT line is documented as GPIO-readable on this board;
    // don't guess. The server infers charge direction from the voltage trend.
    return false;
}

bool board_hal_supports_charge_status(void)
{
    return false;
}

int board_hal_get_battery_adc_pin_options(const board_hal_battery_adc_pin_t **out_pins)
{
    (void) out_pins;
    return 0;
}

esp_err_t board_hal_set_battery_adc_pin(int gpio_num)
{
    (void) gpio_num;
    return ESP_ERR_NOT_SUPPORTED;
}

int board_hal_get_battery_adc_pin(void)
{
    return -1;
}

bool board_hal_supports_battery_cal(void)
{
    return true;
}

float board_hal_get_battery_cal_scale(void)
{
    return s_vbat_cal_scale;
}

esp_err_t board_hal_set_battery_cal_scale(float scale)
{
    if (scale <= 0.0f) {
        s_vbat_cal_scale = VBAT_CAL_SCALE_DEFAULT;
        s_vbat_cached_mv = -1;
        ESP_LOGI(TAG, "Battery cal scale reset to default %.4f", s_vbat_cal_scale);
        return ESP_OK;
    }
    if (scale < BOARD_HAL_BATTERY_CAL_SCALE_MIN || scale > BOARD_HAL_BATTERY_CAL_SCALE_MAX) {
        return ESP_ERR_INVALID_ARG;
    }
    s_vbat_cal_scale = scale;
    s_vbat_cached_mv = -1;
    ESP_LOGI(TAG, "Battery cal scale set to %.4f", scale);
    return ESP_OK;
}

bool board_hal_is_usb_connected(void)
{
    // VBUS presence is not broken out to a documented GPIO; report nothing
    // rather than a misleading value.
    return false;
}

void board_hal_shutdown(void)
{
    ESP_LOGI(TAG, "No PMIC shutdown available, entering deep sleep instead");
    board_hal_prepare_for_sleep();
    esp_deep_sleep_start();
}

esp_err_t board_hal_rtc_init(void)
{
    return ESP_ERR_NOT_SUPPORTED;  // no external RTC on this board
}

esp_err_t board_hal_rtc_get_time(time_t *t)
{
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t board_hal_rtc_set_time(time_t t)
{
    return ESP_ERR_NOT_SUPPORTED;
}

bool board_hal_rtc_is_available(void)
{
    return false;
}

esp_err_t board_hal_get_temperature(float *t)
{
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t board_hal_get_humidity(float *h)
{
    return ESP_ERR_NOT_SUPPORTED;
}

void board_hal_led_set(board_hal_led_t led, bool on)
{
    // Onboard RGB LED (if any) not wired into the HAL yet
    (void) led;
    (void) on;
}
