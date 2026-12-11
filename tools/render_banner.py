"""Render the README specimen from the released font's actual shaped glyphs."""

import io
import math
from functools import lru_cache

import freetype
import uharfbuzz as hb
from PIL import Image, ImageDraw, ImageFont

from build_font import BASE_FONT_PATH, FONT_VERSION, OUTPUT_FONT_PATH, ROOT, annotation_font


WIDTH, HEIGHT = 1120, 430
INK, PAPER, ACCENT = "#221f26", "#fff1d8", "#ffb694"
MUTED, PANEL, RULE = "#d0bfb9", "#322b35", "#635562"
SAMPLES = (("行业", "行走", "行"), ("重来", "重庆", "重"),
           ("校长", "长大", "长"), ("音乐", "快乐", "乐"))


def main():
    output = ROOT / "assets"
    output.mkdir(exist_ok=True)
    cjk = str(BASE_FONT_PATH)
    han_title = ImageFont.truetype(cjk, 99)
    han_caption = ImageFont.truetype(cjk, 23)
    han_eyebrow = ImageFont.truetype(cjk, 19)
    latin = io.BytesIO()
    annotation_font().save(latin)
    face = freetype.Face(str(OUTPUT_FONT_PATH))
    shaper = hb.Font(hb.Face(OUTPUT_FONT_PATH.read_bytes()))

    def latin_font(size):
        return ImageFont.truetype(io.BytesIO(latin.getvalue()), size)

    title_latin, caption_latin = latin_font(31), latin_font(16)

    @lru_cache(maxsize=None)
    def specimen(word, target):
        layer = Image.new("RGBA", (216, 170))
        buffer = hb.Buffer()
        buffer.add_str(word)
        buffer.direction, buffer.script, buffer.language = "ltr", "Hani", "zh-Hans"
        hb.shape(shaper, buffer)
        size = 89
        face.set_pixel_sizes(0, size)
        scale = size / shaper.face.upem
        cursor = (216 - sum(pos.x_advance for pos in buffer.glyph_positions) * scale) / 2
        for info, pos in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
            face.load_glyph(info.codepoint, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING)
            slot = face.glyph
            raster = slot.bitmap
            if raster.width and raster.rows:
                alpha = Image.frombytes("L", (raster.width, raster.rows), bytes(raster.buffer),
                                        "raw", "L", raster.pitch)
                glyph = Image.new("RGBA", alpha.size, PAPER)
                if word[info.cluster] == target:
                    top = max(0, min(raster.rows, slot.bitmap_top - round(0.88 * size)))
                    glyph.paste(ACCENT, (0, 0, raster.width, top))
                glyph.putalpha(alpha)
                layer.alpha_composite(glyph, (
                    round(cursor + pos.x_offset * scale) + slot.bitmap_left,
                    round(137 - pos.y_offset * scale) - slot.bitmap_top,
                ))
            cursor += pos.x_advance * scale
        return layer

    background = Image.new("RGB", (WIDTH, HEIGHT), INK)
    draw = ImageDraw.Draw(background)
    draw.line((47, 63, 1073, 63), fill=RULE)
    draw.line((47, 365, 1073, 365), fill=RULE)
    draw.text((48, 24), "MANDARIN TYPE SPECIMEN", font=caption_latin, fill=ACCENT)
    draw.text((1072, 25), f"TrueType  /  {FONT_VERSION}", font=caption_latin, fill=MUTED, anchor="ra")
    draw.text((48, 124), "拼音黑体", font=han_title, fill=PAPER)
    draw.text((54, 263), "Pinyin Study Sans", font=title_latin, fill=ACCENT)
    draw.text((55, 307), "把带声调的拼音写进字形。", font=han_caption, fill=MUTED)
    draw.text((48, 391), "29,524 annotated Han characters", font=caption_latin, fill=MUTED)
    draw.text((1072, 391), "OpenType  /  SIL OFL 1.1", font=caption_latin, fill=MUTED, anchor="ra")
    draw.text((555, 87), "同字异音", font=han_eyebrow, fill=PAPER)
    draw.text((1072, 94), "CONTEXTUAL PRONUNCIATION", font=caption_latin, fill=MUTED, anchor="ra")
    for x in (555, 822):
        draw.rounded_rectangle((x, 129, x + 250, 320), radius=13, fill=PANEL, outline=RULE)

    def frame(index, blend):
        canvas = background.copy().convert("RGBA")
        previous, following = SAMPLES[index], SAMPLES[(index + 1) % len(SAMPLES)]
        for column, x in enumerate((572, 839)):
            first = specimen(previous[column], previous[2])
            second = specimen(following[column], following[2])
            blend_canvas = Image.new("RGBA", (216, 178))
            blend_canvas.alpha_composite(first, (0, 4 - round(7 * blend)))
            next_canvas = Image.new("RGBA", (216, 178))
            next_canvas.alpha_composite(second, (0, 11 - round(7 * blend)))
            canvas.alpha_composite(Image.blend(blend_canvas, next_canvas, blend), (x, 143))
        indicator = ImageDraw.Draw(canvas)
        for position in range(len(SAMPLES)):
            x = 777 + 21 * position
            indicator.rounded_rectangle((x, 343, x + 12, 346), radius=1, fill=RULE)
        marker = 777 + 21 * (index + blend)
        if index == len(SAMPLES) - 1:
            marker = 777 + 63 * (1 - blend)
        indicator.rounded_rectangle((round(marker), 343, round(marker) + 12, 346), radius=1, fill=ACCENT)
        return canvas.convert("RGB")

    still = frame(0, 0)
    still.save(output / "banner.png", optimize=True)
    palette = still.quantize(colors=96)
    frames, durations = [], []
    for index in range(len(SAMPLES)):
        frames.append(frame(index, 0).quantize(palette=palette, dither=Image.Dither.NONE))
        durations.append(1450)
        for step in range(1, 9):
            mix = (1 - math.cos(math.pi * step / 9)) / 2
            frames.append(frame(index, mix).quantize(palette=palette, dither=Image.Dither.NONE))
            durations.append(45)
    frames[0].save(output / "banner.gif", save_all=True, append_images=frames[1:],
                   duration=durations, loop=0, optimize=True)


if __name__ == "__main__":
    main()
