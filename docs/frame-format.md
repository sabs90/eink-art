# Frame format — Spectra 6, 4bpp, dual controller

This is the exact byte layout the server produces and the device blits. Getting this right
is the crux of the whole project, so it lives in its own doc.

## Panel facts

- Resolution: **1200 (wide) × 1600 (tall)**.
- 6 displayable colors: **black, white, yellow, red, blue, green**.
- Driven by **two SPI controllers**:
  - **Master** → left half, columns `0..599`
  - **Slave** → right half, columns `600..1199`
- Each pixel is stored as a **4-bit nibble**; **2 pixels per byte**.

## Size math

```
full frame   = 1200 × 1600 pixels ÷ 2 px/byte = 960,000 bytes
per half      =  600 × 1600 pixels ÷ 2 px/byte = 480,000 bytes
```

The `GET /frame` body is these two halves concatenated: **master (480,000) then slave
(480,000)**.

## Pixel ordering

Within each half: **left-to-right, top-to-bottom**, row-major.

Within a byte: the pixel at the lower column index goes in the **high nibble**, the next
pixel in the **low nibble** (i.e. `byte = (px_even << 4) | px_odd`).

> ✅ **Verified against Waveshare's official demo** (`ESP32-S3-ePaper-13.3E6` repo,
> `GUI_Paint.cpp` Scale-6 branch): even column → high nibble, odd column → low nibble,
> and `EPD_13IN3E_Display()` sends the left `Width/2` columns to the master CS first.
> Final eyeball check still happens at hardware bring-up.

## Color codes (nibble values)

Standard E Ink Spectra 6 (E6) mapping used by Waveshare examples:

| Color  | Nibble |
|--------|:------:|
| Black  | `0x0`  |
| White  | `0x1`  |
| Yellow | `0x2`  |
| Red    | `0x3`  |
| Blue   | `0x5`  |
| Green  | `0x6`  |

`0x4` and `0x7` are unused. ✅ **Verified**: these codes match Waveshare's official
`EPD_13in3e.h` (`EPD_13IN3E_BLACK 0x0` … `EPD_13IN3E_GREEN 0x6`) exactly.

## Server pipeline (produces the frame)

1. **Fit/crop** the source image to exactly 1200×1600 (cover-crop by default).
2. **Palette map + dither**: quantize to the 6-color palette using **Floyd–Steinberg**
   error diffusion. Use a calibrated palette (sRGB values that match how the panel
   actually renders each ink) — a rough default first, tune later.
3. **Pack**: for each pixel emit its nibble; combine pairs into bytes.
4. **Split**: write left 600 columns as the master half, right 600 as the slave half;
   concatenate.
5. **Hash** the packed bytes (e.g. SHA-256, truncated) → this is the `hash` in the device
   API and the cache key.

The reference implementation is [server/app/pipeline.py](../server/app/pipeline.py)
(Pillow quantize + NumPy nibble-pack; runs in well under a second).

## Palette (initial sRGB approximations)

Starting point for the dither target — expect to calibrate against a photo of the real
panel:

```
black   #000000
white   #FFFFFF
yellow  #FFEB3B   (leans warm/mustard on E6)
red     #E03030
blue    #2030A0   (deep, slightly purple)
green   #308040   (muted)
```
