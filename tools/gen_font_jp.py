#!/usr/bin/env python3
# ============================================================
# gen_font_jp.py — SmartGlass HUD v0.4.0 用 日本語ビットマップフォント生成
#
# 素材: M PLUS 1 Regular (静的TTF) — M+ FONTS Project, SIL OFL 1.1
#   取得元: github.com/coz-m/MPLUS_FONTS  fonts/MPLUS1/ttf/MPLUS1-Regular.ttf
#   (第一候補の M+ 1m Regular は配布元 (TESTFLIGHT/OSDN/SourceForge/
#    Debian現行パッケージ等) から取得できず、指定の代替として
#    M PLUS 1 を使用。経緯は V04_NOTES.md 参照)
#
# 方式: Pillow で 16px に描画し閾値128で二値化。
#   全角セル 16x16 (32 bytes/字), 半角セル 8x16 (16 bytes/字)。
#   全グリフ共通のウィンドウ規則 (ベースライン = セル内14行目) で
#   ベースライン/センタリングを一貫させる。
#
# 対象: JIS X 0208 レパートリ (EUC-JP 2バイト列を全数デコードして列挙)
#       + 半角 ASCII (0x20-0x7E) + (フォントにあれば) 半角カナ。
#       フォントの cmap に無い字は含めない (捏造しない)。
#
# 出力: esp32/SmartGlassHUD/font_jp.h
#   FONT_JP_FULL_CP[] / FONT_JP_FULL_BITS[]  (uint16 CP昇順, 32B/字)
#   FONT_JP_HALF_CP[] / FONT_JP_HALF_BITS[]  (uint16 CP昇順, 16B/字)
#   ビットマップは行優先・MSB=左端ピクセル。
# ============================================================
import os
import sys

from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont

HERE = os.path.dirname(os.path.abspath(__file__))
TTF = os.path.join(HERE, "fontsrc", "MPLUS1-Regular.ttf")
OUT = os.path.join(HERE, "..", "esp32", "SmartGlassHUD", "font_jp.h")

SIZE = 16          # 描画emサイズ (px)
THRESHOLD = 128    # 二値化閾値
CELL_H = 16
BASELINE_ROW = 14  # セル内でのベースライン行 (0起点)。残り2行はディセンダ用
OX, OY = 16, 16    # 作業キャンバス上の描画原点 (左=送り幅ボックス左端, 上=アセンダライン)


def jis_x0208_repertoire():
    """EUC-JP の2バイト列 (JIS X 0208) を全数デコードして codepoint -> (b1,b2) を返す。"""
    rep = {}
    for b1 in range(0xA1, 0xFF):
        for b2 in range(0xA1, 0xFF):
            try:
                ch = bytes([b1, b2]).decode("euc_jp")
            except UnicodeDecodeError:
                continue
            if len(ch) == 1:
                rep.setdefault(ord(ch), (b1, b2))
    return rep


def render_cell(font, asc, ch, cell_w, adv_px=16.0):
    """1グリフを描画し、cell_w x 16 の二値ビットマップ (bytes, 行優先MSB左) を返す。

    半角セル: M PLUS 1 のラテンはプロポーショナル (送り幅 9.7-14.8px @em16)
    のため、送り幅ウィンドウを 8px に均一圧縮 (LANCZOS, 閾値100) して
    全角グリフと同じ文字高に揃える。送り幅が 8px 以下の字 (真の半角字形)
    は圧縮せずインクを中央に置く (閾値128)。
    """
    canvas = Image.new("L", (64, 64), 0)
    d = ImageDraw.Draw(canvas)
    d.text((OX, OY), ch, font=font, fill=255)
    # 16行ウィンドウ: アセンダライン基準で全グリフ共通
    y0 = OY + asc - BASELINE_ROW
    if cell_w == 16:
        win = canvas.crop((OX, y0, OX + 16, y0 + CELL_H))
        bw = win.point(lambda v: 255 if v >= THRESHOLD else 0)
    else:
        crop_w = max(1, min(24, int(round(adv_px)) + 2))
        win = canvas.crop((OX, y0, OX + crop_w, y0 + CELL_H))
        if crop_w > 8:
            bw = win.resize((8, CELL_H), Image.LANCZOS).point(
                lambda v: 255 if v >= 100 else 0)
        else:
            ink = win.point(lambda v: 255 if v >= THRESHOLD else 0)
            bbox = ink.getbbox()
            cell = Image.new("L", (8, CELL_H), 0)
            if bbox is not None:
                sub = ink.crop(bbox)
                cell.paste(sub, ((8 - sub.width) // 2, bbox[1]))
            bw = cell
    # bytes 化 (行優先, MSB=左)
    px = bw.load()
    out = bytearray()
    for r in range(CELL_H):
        for b in range(cell_w // 8):
            v = 0
            for bit in range(8):
                if px[b * 8 + bit, r]:
                    v |= 0x80 >> bit
            out.append(v)
    return bytes(out)


def preview(name, data, w):
    print(f"--- {name} ---")
    for r in range(CELL_H):
        row = ""
        for c in range(w):
            byte = data[r * (w // 8) + c // 8]
            row += "#" if byte & (0x80 >> (c % 8)) else "."
        print(row)


def emit(cp_list, blobs, name, fh):
    fh.write(f"static const uint16_t {name}_CP[{len(cp_list)}] PROGMEM = {{\n")
    for i in range(0, len(cp_list), 10):
        fh.write("  " + ", ".join(f"0x{c:04X}" for c in cp_list[i:i + 10]) + ",\n")
    fh.write("};\n")
    bpg = len(blobs[0]) if blobs else 0
    fh.write(f"static const uint8_t {name}_BITS[{len(cp_list) * bpg}] PROGMEM = {{\n")
    flat = b"".join(blobs)
    for i in range(0, len(flat), 16):
        fh.write("  " + ", ".join(f"0x{v:02X}" for v in flat[i:i + 16]) + ",\n")
    fh.write("};\n")


def main():
    tt = TTFont(TTF)
    cmap = tt.getBestCmap()
    upm = tt["head"].unitsPerEm
    hmtx = tt["hmtx"]
    glyf_order = tt.getGlyphOrder()

    font = ImageFont.truetype(TTF, SIZE)
    asc, desc = font.getmetrics()
    print(f"font metrics @size{SIZE}: ascent={asc} descent={desc}")

    rep = jis_x0208_repertoire()
    print(f"JIS X 0208 repertoire: {len(rep)}")

    targets = {}  # cp -> 'full' | 'half'
    # 半角 ASCII
    for cp in range(0x20, 0x7F):
        if cp in cmap:
            targets[cp] = "half"
    # JIS X 0208: 送り幅で全角/半角を分類
    miss_l1 = miss_l2 = miss_other = 0
    for cp, (b1, _b2) in rep.items():
        if cp in targets:
            continue
        if cp not in cmap:
            ku = b1 - 0xA0
            if 16 <= ku <= 47:
                miss_l1 += 1
            elif 48 <= ku <= 84:
                miss_l2 += 1
            else:
                miss_other += 1
            continue
        adv = hmtx[cmap[cp]][0] * SIZE / upm
        targets[cp] = "full" if adv >= 12 else "half"
    # 半角カナ (あれば)
    for cp in range(0xFF61, 0xFFA0):
        if cp in cmap and cp not in targets:
            targets[cp] = "half"
    print(f"missing in font: JIS L1={miss_l1} L2={miss_l2} other={miss_other}")

    full_cps = sorted(cp for cp, k in targets.items() if k == "full")
    half_cps = sorted(cp for cp, k in targets.items() if k == "half")
    print(f"full glyphs: {len(full_cps)}, half glyphs: {len(half_cps)}")

    def adv_px(cp):
        return hmtx[cmap[cp]][0] * SIZE / upm

    full_blobs = [render_cell(font, asc, chr(cp), 16) for cp in full_cps]
    half_blobs = [render_cell(font, asc, chr(cp), 8, adv_px(cp)) for cp in half_cps]

    # サニティプレビュー
    for cp, w, blobs, cps in ((0x3042, 16, full_blobs, full_cps),
                              (0x65E5, 16, full_blobs, full_cps),
                              (0xFF21, 16, full_blobs, full_cps),
                              (0x41, 8, half_blobs, half_cps),
                              (0x57, 8, half_blobs, half_cps),
                              (0x4D, 8, half_blobs, half_cps)):
        if cp in cps:
            preview(f"U+{cp:04X} {chr(cp)}", blobs[cps.index(cp)], w)

    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("// ============================================================\n")
        fh.write("// font_jp.h — v0.4.0 日本語ビットマップフォント (生成ファイル・手編集禁止)\n")
        fh.write("// 生成: tools/gen_font_jp.py\n")
        fh.write("// 素材: M PLUS 1 Regular v1.100 (M+ FONTS Project, SIL OFL 1.1)\n")
        fh.write("//   github.com/coz-m/MPLUS_FONTS — fonts/MPLUS1/ttf/MPLUS1-Regular.ttf\n")
        fh.write(f"// 全角 {len(full_cps)} 字 (16x16, 32B/字) / 半角 {len(half_cps)} 字 (8x16, 16B/字)\n")
        fh.write("// CP表は昇順。グリフの byte offset = index * (32 or 16)。行優先・MSB=左。\n")
        fh.write("// ============================================================\n")
        fh.write("#pragma once\n#include <Arduino.h>\n\n")
        fh.write(f"#define FONT_JP_FULL_COUNT {len(full_cps)}\n")
        fh.write(f"#define FONT_JP_HALF_COUNT {len(half_cps)}\n\n")
        emit(full_cps, full_blobs, "FONT_JP_FULL", fh)
        fh.write("\n")
        emit(half_cps, half_blobs, "FONT_JP_HALF", fh)

    full_bytes = len(full_cps) * 32 + len(full_cps) * 2
    half_bytes = len(half_cps) * 16 + len(half_cps) * 2
    print(f"font_jp.h written: {OUT}")
    print(f"full: {len(full_cps)} glyphs, bits+table = {full_bytes} bytes")
    print(f"half: {len(half_cps)} glyphs, bits+table = {half_bytes} bytes")
    print(f"total font data: {full_bytes + half_bytes} bytes")


if __name__ == "__main__":
    sys.exit(main())
