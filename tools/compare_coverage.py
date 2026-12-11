"""Compare shipped cmaps with all requested repertoires and the dictionary index."""

import argparse
import io
import json
import unicodedata
from contextlib import ExitStack
from pathlib import Path

from fontTools.ttLib import TTFont

from build_font import CHARACTER_READINGS_PATH, DEFAULT_READINGS_PATH, GENERATED_DIR, OUTPUT_FONT_PATH, load_json
from prepare_data import collect_coverage, is_han, selected_regional_characters
from preview_font import shape
from build_font import (ANNOTATION_BASELINE, ANNOTATION_MAX_WIDTH,
                        ANNOTATION_SCALE_Y, annotation_font, add_pinyin_label, make_harfbuzz_font,
                        BASE_FONT_PATH, PLANGOTHIC_PATHS, draw_quadratic_glyph, draw_decomposed_glyph)


def cmap(path):
    with TTFont(path) as font:
        return {cp for cp, glyph in font.getBestCmap().items()
                if is_han(chr(cp)) and font.getGlyphID(glyph) != 0}


def verify_added_labels(codepoints, defaults):
    axis = annotation_font()
    stream = io.BytesIO()
    axis.save(stream)
    axis_shaper = make_harfbuzz_font(stream.getvalue())
    shaper = make_harfbuzz_font(OUTPUT_FONT_PATH.read_bytes())
    outlines, order, cache = axis.getGlyphSet(), axis.getGlyphOrder(), {}
    with TTFont(OUTPUT_FONT_PATH) as font:
        glyf = font["glyf"]
        for cp in sorted(codepoints):
            sound = defaults[f"{cp:05X}"]["pinyin"]
            [(info, position)] = list(shape(shaper, chr(cp), "zh-Hans"))
            actual = glyf[font.getGlyphName(info.codepoint)].getCoordinates(glyf)[0]
            label, xmin, xmax = add_pinyin_label(font, outlines, order, axis_shaper, sound, [], cache, set())
            points = glyf[label].coordinates
            advance = position.x_advance
            sx = min(ANNOTATION_SCALE_Y, advance * ANNOTATION_MAX_WIDTH / 1000 / (xmax - xmin))
            dx = round((advance - (xmax + xmin) * sx) / 2)
            if len(actual) <= len(points) or any(
                abs(x - (px * sx + dx)) > 1 or abs(y - (py * ANNOTATION_SCALE_Y + ANNOTATION_BASELINE)) > 1
                for (x, y), (px, py) in zip(actual[-len(points):], points, strict=True)
            ):
                raise ValueError(f"Incorrect shaped label: U+{cp:04X} {sound}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    args = parser.parse_args()
    before, after = cmap(args.baseline), cmap(OUTPUT_FONT_PATH)
    index = load_json(CHARACTER_READINGS_PATH)
    defaults = load_json(DEFAULT_READINGS_PATH)
    annotated = {int(k, 16) for k in index}
    plain = selected_regional_characters().keys() - annotated
    with ExitStack() as stack:
        sources = [stack.enter_context(TTFont(p)) for p in (BASE_FONT_PATH, *PLANGOTHIC_PATHS)]
        font = stack.enter_context(TTFont(OUTPUT_FONT_PATH))
        engine = make_harfbuzz_font(OUTPUT_FONT_PATH.read_bytes())
        for cp in sorted(plain):
            source = next(f for f in sources if cp in f.getBestCmap())
            name = source.getBestCmap()[cp]
            draw = draw_quadratic_glyph if source is sources[0] else draw_decomposed_glyph
            outline = draw(source.getGlyphSet(), name)
            actual = font["glyf"][font.getBestCmap()[cp]].getCoordinates(font["glyf"])
            if not outline.numberOfContours or actual != (outline.coordinates, outline.endPtsOfContours, outline.flags):
                raise ValueError(f"Plain glyph differs from source: U+{cp:X}")
            for lang in ("ja", "ko", "zh-Hans"):
                [(info, pos)] = list(shape(engine, chr(cp), lang))
                displayed = font["glyf"][font.getGlyphName(info.codepoint)]
                if not info.codepoint or not displayed.numberOfContours or displayed.yMax > 1000 or pos.x_advance <= 0:
                    raise ValueError(f"Invalid unannotated glyph in {lang}: U+{cp:X}")
    verify_added_labels((after - before) & annotated, defaults)
    if after != annotated | selected_regional_characters().keys() or before - after:
        raise ValueError("Shipped cmap differs from dictionary coverage, or an old character was lost")
    coverage = collect_coverage()
    results = {}
    changes = ["码位\t字\t默认拼音\t依据\t参照字\t字集"]
    for name, repertoire in coverage.items():
        ideographs = {cp for cp in repertoire if "RADICAL" not in unicodedata.name(chr(cp), "")}
        results[name] = {
            "han": len(ideographs), "before": len(before & ideographs),
            "after": len(after & ideographs), "missing": len(ideographs - after),
            "including_radicals": len(repertoire), "covered_including_radicals": len(after & repertoire)
        }
    for cp in sorted(after - before):
        key = f"{cp:05X}"
        sets = "、".join(name for name, values in coverage.items() if cp in values and name != "RequestedUnion")
        if cp not in annotated:
            changes.append(f"U+{cp:04X}\t{chr(cp)}\t\t指定收字，仅字形\t\t{sets}")
            continue
        record = defaults[key]
        basis = index[key][0]
        evidence = "Unicode NFC" if "canonical" in basis else basis["source"]
        reference = basis.get("canonical") or record.get("via") or basis.get("via", "")
        if "error_for" in basis:
            evidence = "汉语大字典：讹字"
            reference = "→".join(dict.fromkeys((basis["via"], basis["error_for"])))
        if "regional_reference" in basis:
            evidence, reference = "指定同字，沿用默认音", basis["regional_reference"]
        elif basis["source"] == "user_supplied":
            evidence = "指定拼音"
        changes.append(f"U+{cp:04X}\t{chr(cp)}\t{record['pinyin']}\t{evidence}\t{reference}\t{sets}")
    (GENERATED_DIR / "added_characters.tsv").write_text("\n".join(changes) + "\n", encoding="utf-8-sig")
    (GENERATED_DIR / "coverage_comparison.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
