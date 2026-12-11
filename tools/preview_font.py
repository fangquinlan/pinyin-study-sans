"""Check the saved symbol glyphs and render the specimen through HarfBuzz and FreeType."""

import io

import freetype
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from build_font import (
    ANNOTATION_BASELINE, ANNOTATION_MAX_WIDTH, ANNOTATION_SCALE_Y,
    BASE_FONT_PATH, EXTENDED_ZHUYIN, FONT_VERSION, OUTPUT_FONT_PATH,
    SYMBOL_PINYIN, ZHUYIN_PINYIN, ZHUYIN_TONE_MARKS,
    annotation_font, add_pinyin_label, draw_quadratic_glyph, make_harfbuzz_font,
)


def shape(font, text, language):
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    buf.language = language
    hb.shape(font, buf)
    return zip(buf.glyph_infos, buf.glyph_positions, strict=True)


def check_symbols(shaper):
    bopomofo = {*range(0x3105, 0x3130), *range(0x31A0, 0x31C0)}
    if set(SYMBOL_PINYIN) != bopomofo | set(range(48, 58)) | set(range(0xFF10, 0xFF1A)):
        raise ValueError("Unexpected Bopomofo or digit repertoire")
    axis = annotation_font()
    stream = io.BytesIO()
    axis.save(stream)
    axis_shaper = make_harfbuzz_font(stream.getvalue())
    axis_outlines, axis_order, cache = axis.getGlyphSet(), axis.getGlyphOrder(), {}
    with TTFont(BASE_FONT_PATH) as base, TTFont(OUTPUT_FONT_PATH) as saved:
        source = base.getGlyphSet()
        cmap = saved.getBestCmap()
        max_error = 0
        for ch in ZHUYIN_TONE_MARKS:
            original = base.getBestCmap()[ord(ch)]
            outline = draw_quadratic_glyph(source, original)
            for lang in ("zh-Hans", "zh-Hant", "zh-TW"):
                [(info, pos)] = list(shape(shaper, ch, lang))
                actual = saved["glyf"][saved.getGlyphName(info.codepoint)]
                coords, ends, flags = actual.getCoordinates(saved["glyf"])
                if (coords != outline.coordinates or ends != outline.endPtsOfContours
                        or flags != outline.flags or pos.x_advance != base["hmtx"][original][0]):
                    raise ValueError(f"Tone mark {ch} differs from Source Han in {lang}")
        for cp in SYMBOL_PINYIN:
            name = cmap[cp]
            base_name = base.getBestCmap()[cp]
            advance = base["hmtx"][base_name][0]
            outline = draw_quadratic_glyph(source, base_name)
            coords, _, _ = saved["glyf"][name].getCoordinates(saved["glyf"])
            label = coords[len(outline.coordinates):]
            expected, xmin, xmax = add_pinyin_label(
                saved, axis_outlines, axis_order, axis_shaper, SYMBOL_PINYIN[cp], [], cache, set())
            points = saved["glyf"][expected].coordinates
            sx = min(ANNOTATION_SCALE_Y, advance * ANNOTATION_MAX_WIDTH / 1000 / (xmax - xmin))
            dx = round((advance - (xmax + xmin) * sx) / 2)
            if len(label) != len(points) or any(
                abs(x - (px * sx + dx)) > 1 or abs(y - (py * ANNOTATION_SCALE_Y + ANNOTATION_BASELINE)) > 1
                for (x, y), (px, py) in zip(label, points)
            ):
                raise ValueError(f"Incorrect label outline on {chr(cp)}; expected {SYMBOL_PINYIN[cp]}")
            left, right = min(x for x, y in label), max(x for x, y in label)
            error = abs((left + right - advance) / 2)
            max_error = max(max_error, error)
            if error > 1 or min(y for x, y in label) < 700:
                raise ValueError(f"Misplaced label on {chr(cp)}: {left}, {right}, {advance}")
            for lang in ("zh-Hans", "zh-Hant", "zh-TW"):
                [(info, pos)] = list(shape(shaper, chr(cp), lang))
                if info.codepoint != saved.getGlyphID(name) or pos.x_advance != advance:
                    raise ValueError(f"Unexpected shaped glyph or advance for {chr(cp)} in {lang}")
        print(f"{len(SYMBOL_PINYIN)} symbols checked, maximum centering error {max_error:.2f} units")


def main():
    shaper = make_harfbuzz_font(OUTPUT_FONT_PATH.read_bytes())
    check_symbols(shaper)
    face = freetype.Face(str(OUTPUT_FONT_PATH))
    canvas = Image.new("RGB", (1280, 1195), "#faf9f6")
    ink = "#172827"
    draw = ImageDraw.Draw(canvas)
    caption = ImageFont.truetype(str(BASE_FONT_PATH), 22)
    title = ImageFont.truetype(str(BASE_FONT_PATH), 34)
    draw.text((52, 29), "拼音黑体", font=title, fill=ink)
    draw.text((1100, 43), f"v{FONT_VERSION}", font=caption, fill="#436762")

    def line(text, x, y, size, lang):
        face.set_pixel_sizes(0, size)
        scale = size / shaper.face.upem
        cursor = x
        for info, pos in shape(shaper, text, lang):
            face.load_glyph(info.codepoint, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING)
            slot = face.glyph
            bitmap = slot.bitmap
            if bitmap.width and bitmap.rows:
                mask = Image.frombytes("L", (bitmap.width, bitmap.rows), bytes(bitmap.buffer),
                                       "raw", "L", bitmap.pitch)
                left = round(cursor + pos.x_offset * scale) + slot.bitmap_left
                top = round(y - pos.y_offset * scale) - slot.bitmap_top
                canvas.paste(ink, (left, top), mask)
            cursor += pos.x_advance * scale

    def section(label, y):
        draw.line((52, y, 1228, y), fill="#c8d2cc")
        draw.text((52, y + 12), label, font=caption, fill="#436762")

    section("数字", 95)
    line("0123456789", 55, 225, 59, "zh-Hans")
    line("０１２３４５６７８９", 570, 225, 59, "zh-TW")
    section("国语注音符号", 260)
    symbols = "".join(ZHUYIN_PINYIN)
    line(symbols[:21], 54, 385, 55, "zh-TW")
    line(symbols[21:], 54, 478, 55, "zh-TW")
    section("早期注音与方音符号", 514)
    extra = "".join(EXTENDED_ZHUYIN)
    line("　".join(extra[:6]) + "　　 " + "　".join(ZHUYIN_TONE_MARKS), 54, 639, 55, "zh-TW")
    line(extra[6:26], 54, 744, 55, "zh-TW")
    line(extra[26:], 54, 849, 55, "zh-TW")
    section("多音字", 888)
    line("长大衣　他长大了　吉林省长岭县", 52, 1023, 62, "zh-Hans")
    line("曾参　他曾参加会议　误差不超过　広", 52, 1133, 62, "zh-Hans")
    canvas.save(OUTPUT_FONT_PATH.with_name("PinyinStudySans-preview.png"))

    canvas = Image.new("RGB", (1060, 540), "#faf9f6")
    draw = ImageDraw.Draw(canvas)
    draw.text((48, 24), f"拼音字形  ·  {FONT_VERSION}", font=caption, fill="#436762")
    line("妈　麻　马　骂", 48, 240, 140, "zh-Hans")
    line("地震　签名　女儿", 48, 470, 108, "zh-Hans")
    canvas.save(OUTPUT_FONT_PATH.with_name("PinyinStudySans-tone-preview.png"))


if __name__ == "__main__":
    main()
