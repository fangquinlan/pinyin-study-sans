"""Verify the distributed font with HarfBuzz and the original label outlines."""

import csv
import io

import uharfbuzz as hb
from fontTools.ttLib import TTFont

from build_font import (
    ANNOTATION_BASELINE, ANNOTATION_MAX_WIDTH, ANNOTATION_SCALE_Y, OUTPUT_FONT_PATH,
    ROOT, add_pinyin_label, annotation_font, make_harfbuzz_font,
)
from check_reading_contexts import CASES
from convert_font import tone_mark
from preview_font import check_symbols


def verify_readings():
    shaper = make_harfbuzz_font(OUTPUT_FONT_PATH.read_bytes())
    label_font = annotation_font()
    stream = io.BytesIO()
    label_font.save(stream)
    label_shaper = make_harfbuzz_font(stream.getvalue())
    label_outlines, label_order = label_font.getGlyphSet(), label_font.getGlyphOrder()
    font = TTFont(OUTPUT_FONT_PATH)
    glyf = font["glyf"]
    cache = {}

    def check(text, index, reading):
        char = text[index]
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.direction, buffer.script, buffer.language = "ltr", "Hani", "zh-Hans"
        hb.shape(shaper, buffer)
        gid = next(info.codepoint for info in buffer.glyph_infos if info.cluster == index)
        name = font.getGlyphName(gid)
        expected, left, right = add_pinyin_label(
            font, label_outlines, label_order, label_shaper, reading, [], cache, set(),
        )
        points = glyf[expected].coordinates
        advance = font["hmtx"][name][0]
        width = right - left
        sx = min(ANNOTATION_SCALE_Y, (ANNOTATION_MAX_WIDTH / 1000) * advance / width)
        offset = round((advance - sx * width) / 2 - sx * left)
        coords, _, _ = glyf[name].getCoordinates(glyf)
        actual = coords[-len(points):]
        if len(actual) != len(points) or any(
            abs(x - (px * sx + offset)) > 1 or
            abs(y - (py * ANNOTATION_SCALE_Y + ANNOTATION_BASELINE)) > 1
            for (x, y), (px, py) in zip(actual, points)
        ):
            raise ValueError(f"{text} at {index} (U+{ord(char):04X}): expected {reading}")

    words = CASES.strip().splitlines()
    for line in words:
        marked, reading = line.split()
        check(marked.replace("[", "").replace("]", ""), marked.index("["), tone_mark(reading))
    print(f"{len(words)}/{len(words)} contextual cases")

    with (ROOT / "data/inscription-readings-42.tsv").open(encoding="utf-8-sig", newline="") as input_file:
        rows = list(csv.DictReader(input_file, delimiter="\t"))
    for row in rows:
        check(row["字"], 0, row["默认拼音"])
    print(f"{len(rows)}/{len(rows)} reviewed inscription characters")
    check_symbols(shaper)


if __name__ == "__main__":
    verify_readings()
