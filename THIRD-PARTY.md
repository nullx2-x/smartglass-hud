# Third-party material

The root MIT LICENSE covers Nullx2's original code. The following bundled
materials have separate terms or provenance. Include applicable notices
with source, standalone sketches and firmware distributions.

- [ricmoo/QRCode](https://github.com/ricmoo/QRCode) is MIT licensed.
  Keep the Richard Moore and Project Nayuki notices and terms in both
  `esp32/SmartGlassHUD/qrcode.c` and `qrcode.h`.
- M PLUS 1 Regular (M+ FONTS Project Authors) and its bitmap conversion
  `esp32/SmartGlassHUD/font_jp.h` are covered by
  [SIL OFL 1.1](tools/fontsrc/OFL.txt). The TTF itself is not bundled in this
  repository; to regenerate the font header, download `MPLUS1-Regular.ttf`
  from github.com/coz-m/MPLUS_FONTS (`fonts/MPLUS1/ttf/`) and place it in
  `tools/fontsrc/` before running `tools/gen_font_jp.py`.
- The GC9107 initialization values in `esp32/SmartGlassHUD/lcd_gc9107.cpp`
  are controller register settings from panel vendor SpotPear's published
  [ESP32-S3 0.85" board demo](https://github.com/HaNA17c/ESP32-S3-0.85-SD)
  (`Arduino/demo/RGB_LCD/Display_ST7789.cpp`). No applicable license or
  redistribution permission for the sequence is documented here.

## Adafruit GFX classic glyphs

`esp32/SmartGlassHUD/font5x7.h` contains glyphs from Adafruit GFX
[glcdfont.c, 1.11.11](https://github.com/adafruit/Adafruit-GFX-Library/blob/1.11.11/glcdfont.c).
The [BSD notice](https://github.com/adafruit/Adafruit-GFX-Library/blob/1.11.11/license.txt) follows.

```
Software License Agreement (BSD License)

Copyright (c) 2012 Adafruit Industries.  All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

- Redistributions of source code must retain the above copyright notice,
  this list of conditions and the following disclaimer.
- Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```
