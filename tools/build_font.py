from __future__ import annotations

import copy
import hashlib
import io
import json
import unicodedata
from collections import defaultdict
from itertools import islice
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont, newTable
from fontTools import subset
from fontTools.otlLib.builder import buildCoverage, buildLookup, buildSingleSubstSubtable
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables._g_l_y_f import Glyph
from fontTools.ttLib.tables.ttProgram import Program
from fontTools.varLib.instancer import instantiateVariableFont

from prepare_data import (
    BASE_FONT_PATH,
    GENERATED_DIR,
    PLANGOTHIC_PATHS,
    collect_coverage,
    selected_regional_characters,
    font_cmap,
    is_han,
)


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "output"
OUTPUT_FONT_PATH = OUTPUT_DIR / "PinyinStudySans-Regular.ttf"
AXIS_FONT_PATH = ROOT / "sources" / "AxisStudyText" / "AxisStudyText-VF.ttf"
CORPUS_FREQUENCIES_PATH = GENERATED_DIR / "corpus_frequencies.json"
CHARACTER_READINGS_PATH = GENERATED_DIR / "character_readings.json"
WORD_READINGS_PATH = GENERATED_DIR / "word_readings.jsonl"
DEFAULT_READINGS_PATH = GENERATED_DIR / "default_readings.json"
FEATURE_PATH = GENERATED_DIR / "contextual_pronunciation.fea"
REPORT_PATH = GENERATED_DIR / "font_build_report.json"

FONT_FAMILY = "Pinyin Study Sans"
FONT_WEIGHT = "Regular"
FONT_FULL_NAME = f"{FONT_FAMILY} {FONT_WEIGHT}"
FONT_POSTSCRIPT_NAME = "PinyinStudySans-Regular"
FONT_VERSION = "1.013"
ANNOTATION_SCALE_Y = 0.46
ANNOTATION_BASELINE = 930
ANNOTATION_MAX_WIDTH = 920
ANNOTATION_AXES = {"wght": 600, "wdth": 82, "HGHT": 100, "opsz": 9, "GRAD": 70}
PREFERRED_READING_MIN_COUNT = 500
PREFERRED_READING_RATIO = 3.0

# Pinyin segments for the 37 modern Mandarin Zhuyin symbols.
ZHUYIN_PINYIN = dict(zip(
    "ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦㄧㄨㄩ",
    "b p m f d t n l g k h j q x zh ch sh r z c s a o e ê ai ei ao ou an en ang eng er i u ü".split(),
    strict=True,
))
DIGIT_PINYIN = "líng yī èr sān sì wǔ liù qī bā jiǔ".split()
EXTENDED_ZHUYIN = dict(zip(
    "ㄪㄫㄬㄭㄮㄯㆠㆡㆢㆣㆤㆥㆦㆧㆨㆩㆪㆫㆬㆭㆮㆯㆰㆱㆲㆳㆴㆵㆶㆷㆸㆹㆺㆻㆼㆽㆾㆿ",
    ("v ng gn -i e n b j j g e enn oo onn ir ann inn unn m ng ainn aunn "
     "am om ong inn -p -t -k -h gh lh zy -k gw kw oe a").split(), strict=True,
))
ZHUYIN_TONE_MARKS = "˪˫"
SYMBOL_PINYIN = {
    **{ord(symbol): reading for symbol, reading in (ZHUYIN_PINYIN | EXTENDED_ZHUYIN).items()},
    **{start + i: reading for start in (0x30, 0xFF10) for i, reading in enumerate(DIGIT_PINYIN)},
}


def normalize_pinyin(value: str) -> str:
    return unicodedata.normalize("NFC", value.lower())


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_word_rows() -> list[dict]:
    rows = []
    with WORD_READINGS_PATH.open(encoding="utf-8") as source:
        for line in source:
            rows.append(json.loads(line))
    return rows


def load_corpus_frequencies() -> dict:
    if CORPUS_FREQUENCIES_PATH.is_file():
        return load_json(CORPUS_FREQUENCIES_PATH)
    return {}


def select_default_readings(
    readings_by_codepoint: dict[str, list[dict]],
    corpus_frequencies: dict,
    requested: set[int],
) -> dict[int, dict]:
    corpus_readings = corpus_frequencies.get(
        "character_reading_frequencies", {}
    )
    defaults: dict[int, dict] = {}
    for codepoint_text, items in readings_by_codepoint.items():
        codepoint = int(codepoint_text, 16)
        if codepoint not in requested:
            continue
        sources = {}
        for item in sorted(items, key=lambda item: (
            "via" in item, "word" in item,
            ("user_supplied", "xiandai7", "hanyu_dazidian", "hanyu_dacidian").index(item["source"])
        )):
            sources.setdefault(normalize_pinyin(item["pinyin"]), item)
        ordered_readings = list(sources)
        if not ordered_readings:
            continue

        preferred = ordered_readings[0]
        counts = {
            pinyin: int(count)
            for pinyin, count in corpus_readings.get(
                f"{codepoint:05X}", {}
            ).items()
        }
        corpus_choice = max(
            ordered_readings,
            key=lambda pinyin: counts.get(pinyin, 0),
        )
        selected = preferred
        reason = sources[preferred]["source"] + "_first_reading"
        preferred_count = counts.get(preferred, 0)
        corpus_choice_count = counts.get(corpus_choice, 0)
        if (
            corpus_choice != preferred
            and corpus_choice_count >= PREFERRED_READING_MIN_COUNT
            and corpus_choice_count
            >= max(1, preferred_count) * PREFERRED_READING_RATIO
        ):
            selected = corpus_choice
            reason = "corpus_clear_majority"
        defaults[codepoint] = {
            "pinyin": selected,
            "reason": reason,
            **sources[selected],
            "counts": counts,
        }
    return defaults


def draw_quadratic_glyph(glyph_set, glyph_name: str):
    pen = TTGlyphPen(None)
    recording = DecomposingRecordingPen(glyph_set)
    glyph_set[glyph_name].draw(recording)
    recording.replay(Cu2QuPen(pen, max_err=1.0, reverse_direction=False, all_quadratic=True))
    return pen.glyph()


def draw_decomposed_glyph(glyph_set, glyph_name: str):
    recording = DecomposingRecordingPen(glyph_set)
    glyph_set[glyph_name].draw(recording)
    pen = TTGlyphPen(None)
    recording.replay(pen)
    return pen.glyph()


def set_font_names(font: TTFont) -> None:
    font["head"].fontRevision = float(FONT_VERSION)
    name_table = font["name"]
    generated_ids = {1, 2, 3, 4, 5, 6, 16, 17}
    name_table.names = [
        record for record in name_table.names if record.nameID not in generated_ids
    ]
    names = {
        1: FONT_FAMILY,
        2: FONT_WEIGHT,
        3: f"{FONT_VERSION};{FONT_POSTSCRIPT_NAME}",
        4: FONT_FULL_NAME,
        5: f"Version {FONT_VERSION}",
        6: FONT_POSTSCRIPT_NAME,
        16: FONT_FAMILY,
        17: FONT_WEIGHT,
    }
    for name_id, value in names.items():
        name_table.setName(value, name_id, 3, 1, 0x409)
        name_table.setName(value, name_id, 1, 0, 0)


def set_glyf_tables(font: TTFont, glyph_order: list[str]) -> None:
    font.sfntVersion = "\x00\x01\x00\x00"
    font["glyf"] = newTable("glyf")
    font["glyf"].glyphs = {}
    font["glyf"].glyphOrder = glyph_order
    font["loca"] = newTable("loca")
    font["post"].formatType = 3.0

    maxp = newTable("maxp")
    maxp.tableVersion = 0x00010000
    maxp.numGlyphs = len(glyph_order)
    maxp.maxPoints = 0
    maxp.maxContours = 0
    maxp.maxCompositePoints = 0
    maxp.maxCompositeContours = 0
    maxp.maxZones = 2
    maxp.maxTwilightPoints = 0
    maxp.maxStorage = 0
    maxp.maxFunctionDefs = 0
    maxp.maxInstructionDefs = 0
    maxp.maxStackElements = 0
    maxp.maxSizeOfInstructions = 0
    maxp.maxComponentElements = 0
    maxp.maxComponentDepth = 0
    font["maxp"] = maxp

    for tag in ("CFF ", "CFF2", "VORG", "DSIG"):
        if tag in font:
            del font[tag]


def convert_base_font(allowed: set[int], path=BASE_FONT_PATH, *, face=0, location=None) -> tuple[TTFont, dict[int, str]]:
    font = TTFont(path, fontNumber=face)
    if "fvar" in font:
        axes = {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}
        axes.update(location or {})
        font = instantiateVariableFont(font, axes, inplace=True, static=True)
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.name_languages = ["*"]
    subsetter = subset.Subsetter(options=options)
    selectors = {v for t in font["cmap"].tables if t.format == 14 for v in t.uvsDict}
    subsetter.populate(unicodes=selectors.union(cp for cp in font.getBestCmap() if cp in allowed or not is_han(chr(cp))))
    subsetter.subset(font)
    glyph_order = font.getGlyphOrder()
    source_glyph_set = font.getGlyphSet()
    source_cmap = font.getBestCmap()
    source_metrics = dict(font["hmtx"].metrics)
    if "glyf" not in font:
        converted_glyphs = {}
        for index, glyph_name in enumerate(glyph_order, start=1):
            converted_glyphs[glyph_name] = draw_quadratic_glyph(source_glyph_set, glyph_name)
            if index % 5000 == 0:
                print(f"Converted {index:,} glyphs", flush=True)
        set_glyf_tables(font, glyph_order)
        font["glyf"].glyphs = converted_glyphs
    font["hmtx"].metrics = source_metrics
    font.setGlyphOrder(glyph_order)
    font.flavor = None
    font["head"].indexToLocFormat = 1
    font.recalcBBoxes = True
    codepoint_glyphs = {
        codepoint: glyph_name for codepoint, glyph_name in source_cmap.items()
    }
    print(f"Prepared {len(glyph_order):,} source glyphs", flush=True)
    return font, codepoint_glyphs


def add_supplement_glyphs(
    font: TTFont,
    codepoint_glyphs: dict[int, str],
    requested_with_pronunciation: set[int],
) -> tuple[int, set[int]]:
    source_fonts = [TTFont(path) for path in PLANGOTHIC_PATHS]
    source_maps = [source_font.getBestCmap() for source_font in source_fonts]
    source_glyph_sets = [source_font.getGlyphSet() for source_font in source_fonts]
    base_missing = {
        codepoint
        for codepoint in requested_with_pronunciation
        if codepoint not in codepoint_glyphs
    }
    supplement_added = 0
    unresolved: set[int] = set()

    for codepoint in sorted(base_missing):
        source_index = next(
            (
                index
                for index, cmap in enumerate(source_maps)
                if codepoint in cmap
            ),
            None,
        )
        if source_index is None:
            unresolved.add(codepoint)
            continue
        source_font = source_fonts[source_index]
        source_glyph_name = source_maps[source_index][codepoint]
        base_glyph_name = f"han_base_u{codepoint:05X}"
        if base_glyph_name in font["glyf"].glyphs:
            raise ValueError(f"Duplicate supplement glyph name: {base_glyph_name}")
        font["glyf"].glyphs[base_glyph_name] = draw_decomposed_glyph(
            source_glyph_sets[source_index], source_glyph_name
        )
        font["hmtx"].metrics[base_glyph_name] = source_font["hmtx"].metrics[
            source_glyph_name
        ]
        codepoint_glyphs[codepoint] = base_glyph_name
        for cmap_table in font["cmap"].tables:
            if not cmap_table.isUnicode() or cmap_table.format == 14:
                continue
            if cmap_table.format == 4 and codepoint > 0xFFFF:
                continue
            cmap_table.cmap[codepoint] = base_glyph_name
        font.setGlyphOrder(font.getGlyphOrder() + [base_glyph_name])
        supplement_added += 1

    return supplement_added, unresolved


def make_harfbuzz_font(axis_bytes: bytes) -> hb.Font:
    face = hb.Face(axis_bytes)
    font = hb.Font(face)
    font.scale = (face.upem, face.upem)
    return font


def annotation_font(version=FONT_VERSION):
    font = instantiateVariableFont(TTFont(AXIS_FONT_PATH), ANNOTATION_AXES, static=True)
    if tuple(map(int, version.split("."))) < (1, 10):
        return font
    glyf = font["glyf"]
    # Keep existing advances and mark anchors. Accented composites reference "a".
    original = glyf["a"]
    alternate = copy.deepcopy(glyf["a.alt"])
    scale = (original.xMax - original.xMin) / (alternate.xMax - alternate.xMin)
    for i, (x, y) in enumerate(alternate.coordinates):
        alternate.coordinates[i] = (round(original.xMin + (x - alternate.xMin) * scale), y)
    glyf["a"] = alternate
    alternate.recalcBounds(glyf)
    # The last contour of each combined mark is its acute or grave stroke.
    for suffix, thick_at_bottom in (("0301", True), ("0300", False)):
        names = ["acutecomb" if thick_at_bottom else "gravecomb",
                 "uni0302" + suffix, "uni0306" + suffix]
        for name in names:
            mark = glyf[name]
            start = mark.endPtsOfContours[-2] + 1 if len(mark.endPtsOfContours) > 1 else 0
            levels = defaultdict(list)
            for i in range(start, mark.endPtsOfContours[-1] + 1):
                x, y = mark.coordinates[i]
                levels[y].append((x, i))
            if len(levels) != 2 or any(len(points) != 2 for points in levels.values()):
                raise ValueError(f"Unexpected tone contour: {name}")
            mean_width = sum(abs(p[0][0] - p[1][0]) for p in levels.values()) / 2
            for y, points in levels.items():
                (left, i), (right, j) = sorted(points)
                center = (left + right) / 2
                width = mean_width * (1.47 if (y == min(levels)) == thick_at_bottom else 0.53)
                mark.coordinates[i] = round(center - width / 2), y
                mark.coordinates[j] = round(center + width / 2), y
            mark.recalcBounds(glyf)
    return font


def add_pinyin_label(
    font: TTFont,
    axis_glyph_set,
    axis_glyph_order: list[str],
    shaping_font: hb.Font,
    reading: str,
    glyph_order: list[str],
    label_cache: dict[str, tuple[str, int, int]],
    unsupported_readings: set[str],
) -> tuple[str, int, int] | None:
    reading = normalize_pinyin(reading)
    if reading in label_cache:
        return label_cache[reading]
    normalized = unicodedata.normalize("NFD", reading)
    buffer = hb.Buffer()
    buffer.add_str(normalized)
    buffer.guess_segment_properties()
    hb.shape(shaping_font, buffer)
    if not buffer.glyph_infos or any(
        info.codepoint == 0 for info in buffer.glyph_infos
    ):
        unsupported_readings.add(reading)
        return None

    label_name = f"pinyin_label_{hashlib.sha1(reading.encode('utf-8')).hexdigest()[:12]}"
    pen = TTGlyphPen(None)
    cursor = 0
    for info, position in zip(buffer.glyph_infos, buffer.glyph_positions):
        glyph_name = axis_glyph_order[info.codepoint]
        recording = DecomposingRecordingPen(axis_glyph_set)
        axis_glyph_set[glyph_name].draw(recording)
        transformed = TransformPen(
            pen,
            (
                1,
                0,
                0,
                1,
                cursor + position.x_offset,
                position.y_offset,
            ),
        )
        recording.replay(transformed)
        cursor += position.x_advance
    if cursor <= 0:
        unsupported_readings.add(reading)
        return None

    glyph_order.append(label_name)
    label_glyph = pen.glyph()
    font["glyf"].glyphs[label_name] = label_glyph
    label_glyph.recalcBounds(font["glyf"])
    font["hmtx"].metrics[label_name] = (cursor, 0)
    label_cache[reading] = (
        label_name,
        label_glyph.xMin,
        label_glyph.xMax,
    )
    return label_cache[reading]


def add_annotated_glyph(
    font: TTFont,
    codepoint: int,
    reading: str,
    base_glyph_name: str,
    base_metric: tuple[int, int],
    label_name: str,
    label_bounds: tuple[int, int],
    glyph_order: list[str],
    glyphs_by_codepoint_reading: dict[tuple[int, str], str],
    name_suffix: str = "",
    adaptive_baseline: bool = False,
) -> str:
    reading = normalize_pinyin(reading)
    key = (codepoint, reading)
    if key in glyphs_by_codepoint_reading:
        return glyphs_by_codepoint_reading[key]
    suffix = hashlib.sha1(reading.encode("utf-8")).hexdigest()[:8]
    glyph_name = f"annotated_u{codepoint:05X}_{suffix}{name_suffix}"
    label_min_x, label_max_x = label_bounds
    label_width = label_max_x - label_min_x
    advance = base_metric[0]
    unit_scale = font["head"].unitsPerEm / 1000
    baseline = round(ANNOTATION_BASELINE * unit_scale)
    if adaptive_baseline:
        glyf = font["glyf"]
        base_glyph = glyf[base_glyph_name]
        base_glyph.recalcBounds(glyf)
        label_bottom = glyf[label_name].yMin
        baseline = max(baseline, getattr(base_glyph, "yMax", 0) +
                       round(55 * unit_scale - label_bottom * ANNOTATION_SCALE_Y))
    vertical_scale = ANNOTATION_SCALE_Y
    horizontal_scale = min(
        vertical_scale,
        (ANNOTATION_MAX_WIDTH / 1000) * advance / label_width,
    )
    horizontal_offset = round(
        (advance - label_width * horizontal_scale) / 2
        - label_min_x * horizontal_scale
    )
    pen = TTGlyphPen(font["glyf"].glyphs)
    pen.addComponent(base_glyph_name, (1, 0, 0, 1, 0, 0))
    pen.addComponent(
        label_name,
        (
            horizontal_scale,
            0,
            0,
            vertical_scale,
            horizontal_offset,
            baseline,
        ),
    )
    glyph_order.append(glyph_name)
    font["glyf"].glyphs[glyph_name] = pen.glyph()
    font["hmtx"].metrics[glyph_name] = base_metric
    glyphs_by_codepoint_reading[key] = glyph_name
    return glyph_name


def build_annotation_glyphs(
    font: TTFont,
    codepoint_glyphs: dict[int, str],
    defaults: dict[int, dict],
    word_rows: list[dict],
    axis_font: TTFont,
    axis_bytes: bytes,
    *,
    adaptive_baseline=False,
) -> tuple[dict[int, str], dict[tuple[int, str], str], dict[str, list[str]], set[str]]:
    glyph_order = font.getGlyphOrder()
    axis_glyph_set = axis_font.getGlyphSet()
    axis_glyph_order = axis_font.getGlyphOrder()
    shaping_font = make_harfbuzz_font(axis_bytes)
    label_cache: dict[str, tuple[str, int, int]] = {}
    glyphs_by_codepoint_reading: dict[tuple[int, str], str] = {}
    unsupported_readings: set[str] = set()
    default_glyphs: dict[int, str] = {}

    for codepoint, choice in sorted(defaults.items()):
        base_glyph_name = codepoint_glyphs.get(codepoint)
        if base_glyph_name is None:
            continue
        label = add_pinyin_label(
            font,
            axis_glyph_set,
            axis_glyph_order,
            shaping_font,
            choice["pinyin"],
            glyph_order,
            label_cache,
            unsupported_readings,
        )
        if label is None:
            continue
        default_glyphs[codepoint] = add_annotated_glyph(
            font,
            codepoint,
            choice["pinyin"],
            base_glyph_name,
            font["hmtx"].metrics[base_glyph_name],
            label[0],
            (label[1], label[2]),
            glyph_order,
            glyphs_by_codepoint_reading,
            adaptive_baseline=adaptive_baseline,
        )

    rule_plans: dict[str, dict[int, str]] = {}
    for row in word_rows:
        word = row["word"]
        variants = row["readings"]
        if not word or not variants or any(len(variant) != len(word) for variant in variants):
            continue
        if len(word) < 2 or any(codepoint not in default_glyphs for codepoint in map(ord, word)):
            continue
        changes: dict[int, str] = {}
        for index, character in enumerate(word):
            codepoint = ord(character)
            if codepoint not in default_glyphs:
                continue
            pronunciations = {
                normalize_pinyin(variant[index]) for variant in variants
            }
            if len(pronunciations) != 1:
                continue
            pronunciation = next(iter(pronunciations))
            if pronunciation != defaults[codepoint]["pinyin"]:
                changes[index] = pronunciation
        if changes:
            rule_plans[word] = changes

    alternative_readings = {
        (ord(word[index]), pronunciation)
        for word, changes in rule_plans.items()
        for index, pronunciation in changes.items()
    }
    for codepoint, pronunciation in sorted(alternative_readings):
        base_glyph_name = codepoint_glyphs[codepoint]
        label = add_pinyin_label(
            font,
            axis_glyph_set,
            axis_glyph_order,
            shaping_font,
            pronunciation,
            glyph_order,
            label_cache,
            unsupported_readings,
        )
        if label is not None:
            add_annotated_glyph(
                font,
                codepoint,
                pronunciation,
                base_glyph_name,
                font["hmtx"].metrics[base_glyph_name],
                label[0],
                (label[1], label[2]),
                glyph_order,
                glyphs_by_codepoint_reading,
                adaptive_baseline=adaptive_baseline,
            )

    variants_by_codepoint: dict[int, list[str]] = defaultdict(list)
    for (codepoint, _), glyph_name in glyphs_by_codepoint_reading.items():
        variants_by_codepoint[codepoint].append(glyph_name)

    for codepoint, glyph_name in default_glyphs.items():
        for cmap_table in font["cmap"].tables:
            if not cmap_table.isUnicode() or cmap_table.format == 14:
                continue
            if cmap_table.format == 4 and codepoint > 0xFFFF:
                continue
            cmap_table.cmap[codepoint] = glyph_name

    for table in font["cmap"].tables:
        if table.format != 14:
            continue
        for selector, entries in table.uvsDict.items():
            updated = []
            for cp, base in entries:
                if base and cp in defaults:
                    pronunciation = defaults[cp]["pinyin"]
                    label, left, right = label_cache[pronunciation]
                    base = add_annotated_glyph(
                        font, cp, pronunciation, base, font["hmtx"][base], label,
                        (left, right), glyph_order, {}, f"_vs{selector:X}",
                        adaptive_baseline=adaptive_baseline,
                    )
                updated.append((cp, base))
            table.uvsDict[selector] = updated
    font.setGlyphOrder(glyph_order)
    return (
        default_glyphs,
        glyphs_by_codepoint_reading,
        dict(variants_by_codepoint),
        unsupported_readings,
    )


def collect_context_rules(
    word_rows: list[dict],
    defaults: dict[int, dict],
    codepoint_glyphs: dict[int, str],
    default_glyphs: dict[int, str],
    glyphs_by_codepoint_reading: dict[tuple[int, str], str],
) -> list[tuple[str, int, str]]:
    rules: list[tuple[str, int, str]] = []
    for row in word_rows:
        word = row["word"]
        variants = row["readings"]
        if len(word) < 2 or not variants or any(len(variant) != len(word) for variant in variants):
            continue
        if any(ord(c) not in default_glyphs for c in word):
            continue
        for index, character in enumerate(word):
            codepoint = ord(character)
            if codepoint not in defaults:
                continue
            pronunciations = {
                normalize_pinyin(variant[index]) for variant in variants
            }
            if len(pronunciations) != 1:
                continue
            pronunciation = next(iter(pronunciations))
            if pronunciation == defaults[codepoint]["pinyin"]:
                continue
            replacement = glyphs_by_codepoint_reading.get(
                (codepoint, pronunciation)
            )
            default_glyph = glyphs_by_codepoint_reading.get(
                (codepoint, defaults[codepoint]["pinyin"])
            )
            if replacement is None or default_glyph is None:
                continue
            rules.append((word, index, replacement))
    return sorted(rules, key=lambda rule: (-len(rule[0]), rule[0], rule[1]))


def build_word_lookups(font, rules, defaults, word_rows, counts, isolated, variants, *, feature_path=FEATURE_PATH, frequencies=None):
    """Match one target at a time. Context classes accept already annotated neighbours."""
    if frequencies is None:
        import jieba
        jieba.initialize()
        frequencies = jieba.dt.FREQ
    changes = {(word, pos): alt for word, pos, alt in rules}
    outputs = defaultdict(set)
    for (word, pos), alt in changes.items():
        outputs[defaults[ord(word[pos])]].add(alt)
    singles = []
    replacement = {}
    for glyph, alts in sorted(outputs.items()):
        for index, alt in enumerate(sorted(alts)):
            if index == len(singles):
                singles.append({})
            singles[index][glyph] = alt
            replacement[glyph, alt] = index
    lookups = [buildLookup([buildSingleSubstSubtable(mapping)]) for mapping in singles]
    ids = font.getReverseGlyphMap()
    cmap = font.getBestCmap()
    changing = {chr(cp) for cp, glyph in defaults.items() if glyph in outputs}
    # Only guard a default if a shorter or crossing rule could change this target.
    left_edges, right_edges = set(), set()
    for word, pos in changes:
        left_edges.add(word[pos:])
        right_edges.add(word[:pos+1])
    by_char = defaultdict(list)
    isolated_positions = defaultdict(list)
    for row in word_rows:
        word = row['word']
        if len(word) < 2 or any(ord(c) not in defaults for c in word):
            continue
        for pos, c in enumerate(word):
            if c not in changing or len({v[pos] for v in row['readings']}) != 1:
                continue
            alt = changes.get((word, pos))
            embedded = (word[:pos+1] in right_edges or word[pos:] in left_edges or
                        any((word[a:b], pos-a) in changes for a in range(pos+1)
                            for b in range(pos+1, len(word)+1)))
            if not alt and not embedded and not (c == '只' and pos == 0):
                continue
            standalone = word in isolated
            freq = frequencies.get(word, 0)
            priority = (standalone, len(word), bool(freq), row.get("source") == "xiandai7",
                        bool(alt), freq, counts.get(word, 0))
            if standalone:
                isolated_positions[pos].append((priority, word, pos, alt))
            else:
                by_char[c].append((priority, word, pos, alt))

    lines = ['languagesystem DFLT dflt;', 'languagesystem hani dflt;']
    for i, mapping in enumerate(singles):
        lines.append(f'lookup Reading{i} {{')
        lines.extend(f'  sub {g} by {h};' for g, h in mapping.items())
        lines.append(f'}} Reading{i};')
    classes = {}
    def class_name(c):
        if c not in classes:
            names = variants.get(ord(c), [cmap[ord(c)]])
            classes[c] = f'@C{ord(c):X}'
            lines.append(f'{classes[c]} = [{" ".join(names)}];')
        return classes[c]

    subtables, feature = [], []
    def emit_batch(batch):
        # Use local class numbers to keep every 16-bit subtable offset in range.
        alphabet = sorted({c for _, w, _, _ in batch for c in w}, key=ord)
        codes = {c: i for i, c in enumerate(alphabet, 1)}
        context = ot.ClassDef()
        context.classDefs = {g: codes[c] for c in alphabet for g in variants[ord(c)]}
        targets = {defaults[ord(w[pos])]: w[pos] for _, w, pos, _ in batch}
        table = ot.ChainContextSubst(); table.Format = 2
        table.Coverage = buildCoverage(targets, ids)
        table.BacktrackClassDef = table.LookAheadClassDef = context
        table.InputClassDef = ot.ClassDef()
        table.InputClassDef.classDefs = {g: i for i, g in enumerate(table.Coverage.glyphs, 1)}
        groups = [None]
        for _ in targets:
            group = ot.ChainSubClassSet(); group.ChainSubClassRule = []; groups.append(group)
        for _, word, pos, alt in batch:
            g = defaults[ord(word[pos])]
            rule = ot.ChainSubClassRule()
            rule.Backtrack = [codes[c] for c in reversed(word[:pos])]
            rule.LookAhead = [codes[c] for c in word[pos+1:]]
            rule.Input = []
            rule.InputGlyphCount = 1
            rule.SubstLookupRecord = []
            context_names = [class_name(c) for c in word]
            context_names[pos] = g + "'"
            if alt:
                rec = ot.SubstLookupRecord(); rec.SequenceIndex = 0
                rec.LookupListIndex = replacement[g, alt]
                rule.SubstLookupRecord.append(rec)
                context_names[pos] += f' lookup Reading{rec.LookupListIndex}'
            groups[table.InputClassDef.classDefs[g]].ChainSubClassRule.append(rule)
            feature.append('  ' + ('sub ' if alt else 'ignore sub ') + ' '.join(context_names) + ';')
        table.ChainSubClassSet = groups
        subtables.append(table)

    active = []
    for pos, rows in sorted(isolated_positions.items()):
        name = f'Isolated{pos}'
        feature.append(f'lookup {name} useExtension {{')
        # These dictionary-only two-character words keep their citation reading
        # in isolation. A third glyph anywhere in the run selects running text.
        coverage = buildCoverage({defaults[ord(w[pos])] for _, w, _, _ in rows}, ids)
        for back, ahead in ((pos + 1, 0), (0, 2 - pos)):
            guard = ot.ChainContextSubst(); guard.Format = 2; guard.Coverage = coverage
            empty = ot.ClassDef(); empty.classDefs = {}
            guard.InputClassDef = guard.BacktrackClassDef = guard.LookAheadClassDef = empty
            rule = ot.ChainSubClassRule(); rule.Input = []; rule.InputGlyphCount = 1
            rule.Backtrack = [0] * back; rule.LookAhead = [0] * ahead; rule.SubstLookupRecord = []
            group = ot.ChainSubClassSet(); group.ChainSubClassRule = [rule]
            guard.ChainSubClassSet = [group]; subtables.append(guard)
            feature.append("  ignore sub " + " ".join(["@Any"] * back + ["@Any'"] + ["@Any"] * ahead) + ";")
        for start in range(0, len(rows), 320):
            emit_batch(rows[start:start+320])
        feature.append(f'}} {name};')
        lookups.append(buildLookup(subtables, extension=True, table='GSUB'))
        active.append(len(lookups)-1)
        subtables = []
    if isolated_positions:
        lines.append('@Any = [' + ' '.join(font.getGlyphOrder()) + '];')
    feature.append('lookup PinyinWords useExtension {')
    batch = []
    for c in sorted(by_char):
        ranked = sorted(by_char[c], reverse=True)
        for row in ranked:
            batch.append(row)
            if len(batch) == 320:
                emit_batch(batch); batch = []
    if batch:
        emit_batch(batch)
    # Quantity/demonstrative + classifier, after lexical rules such as 只能.
    classifier = changes.get(('一只', 1)) or changes.get(('两只', 1))
    if classifier:
        glyph = defaults[ord('只')]
        nums = '一二两兩三四五六七八九十百千万萬亿億几幾这這那每半0123456789０１２３４５６７８９'
        preceding = sorted({g for c in nums for g in variants.get(ord(c), ())})
        cls = ot.ChainContextSubst(); cls.Format = 3
        cls.BacktrackCoverage = [buildCoverage(preceding, ids)]
        cls.InputCoverage = [buildCoverage([glyph], ids)]; cls.LookAheadCoverage = []
        rec = ot.SubstLookupRecord(); rec.SequenceIndex = 0; rec.LookupListIndex = replacement[glyph, classifier]
        cls.SubstLookupRecord = [rec]; subtables.append(cls)
        lines.append('@ClassifierPrefix = [' + ' '.join(preceding) + '];')
        feature.append(f"  sub @ClassifierPrefix {glyph}' lookup Reading{rec.LookupListIndex};")
    ordered = [f'Isolated{i}' for i in sorted(isolated_positions)] + ['PinyinWords']
    if feature_path is not None:
        feature_path.write_text('\n'.join(lines + feature + ['} PinyinWords;', 'feature calt { ' +
                                ' '.join(f'lookup {name};' for name in ordered) + ' } calt;']) + '\n', encoding='utf-8')
    lookups.append(buildLookup(subtables, extension=True, table='GSUB'))
    return lookups, active + [len(lookups)-1]


def shift_lookup_references(value, offset: int, seen: set[int] | None = None) -> None:
    if seen is None:
        seen = set()
    if isinstance(value, (list, tuple)):
        for item in value:
            shift_lookup_references(item, offset, seen)
        return
    if value is None or id(value) in seen:
        return
    seen.add(id(value))
    if value.__class__.__name__ in ("SubstLookupRecord", "PosLookupRecord"):
        value.LookupListIndex += offset
    if hasattr(value, "__dict__"):
        for item in vars(value).values():
            shift_lookup_references(item, offset, seen)


def remap_added_langsys(langsys, feature_index_map: dict[int, int]) -> None:
    if langsys is None:
        return
    if langsys.ReqFeatureIndex != 0xFFFF:
        langsys.ReqFeatureIndex = feature_index_map[langsys.ReqFeatureIndex]
    langsys.FeatureIndex = [
        feature_index_map[index] for index in langsys.FeatureIndex
    ]
    langsys.FeatureIndex.sort()
    langsys.FeatureCount = len(langsys.FeatureIndex)


def merge_langsys(
    existing,
    added,
    feature_index_map: dict[int, int],
    additional_indices: tuple[int, ...] = (),
):
    if existing is None:
        merged = copy.deepcopy(added)
        if merged is not None:
            remap_added_langsys(merged, feature_index_map)
            merged.FeatureIndex = sorted(
                set(merged.FeatureIndex).union(additional_indices)
            )
            merged.FeatureCount = len(merged.FeatureIndex)
        return merged
    added_indices = [
        feature_index_map[index] for index in added.FeatureIndex
    ] if added is not None else []
    existing.FeatureIndex = sorted(
        set(existing.FeatureIndex).union(added_indices, additional_indices)
    )
    existing.FeatureCount = len(existing.FeatureIndex)
    return existing


def merge_gsub(existing, added):
    old_lookup_count = existing.LookupList.LookupCount
    old_feature_records = existing.FeatureList.FeatureRecord
    added_feature_records = added.FeatureList.FeatureRecord
    added_lookup_count = added.LookupList.LookupCount

    for lookup in added.LookupList.Lookup:
        for subtable in lookup.SubTable:
            shift_lookup_references(subtable, old_lookup_count)
        existing.LookupList.Lookup.append(lookup)
    existing.LookupList.LookupCount = old_lookup_count + added_lookup_count

    for record in added_feature_records:
        for index, lookup_index in enumerate(record.Feature.LookupListIndex):
            record.Feature.LookupListIndex[index] = lookup_index + old_lookup_count

    combined_records = [
        (record.FeatureTag, "old", index, record)
        for index, record in enumerate(old_feature_records)
    ] + [
        (record.FeatureTag, "new", index, record)
        for index, record in enumerate(added_feature_records)
    ]
    combined_records.sort(key=lambda value: (value[0], value[1], value[2]))
    feature_index_map = {
        (kind, old_index): new_index
        for new_index, (_, kind, old_index, _) in enumerate(combined_records)
    }
    existing.FeatureList.FeatureRecord = [
        record for _, _, _, record in combined_records
    ]
    existing.FeatureList.FeatureCount = len(combined_records)

    for script_record in existing.ScriptList.ScriptRecord:
        script = script_record.Script
        if script.DefaultLangSys is not None:
            langsys = script.DefaultLangSys
            if langsys.ReqFeatureIndex != 0xFFFF:
                langsys.ReqFeatureIndex = feature_index_map[
                    ("old", langsys.ReqFeatureIndex)
                ]
            langsys.FeatureIndex = sorted(
                feature_index_map[("old", index)]
                for index in langsys.FeatureIndex
            )
            langsys.FeatureCount = len(langsys.FeatureIndex)
        for language_record in script.LangSysRecord:
            langsys = language_record.LangSys
            if langsys.ReqFeatureIndex != 0xFFFF:
                langsys.ReqFeatureIndex = feature_index_map[
                    ("old", langsys.ReqFeatureIndex)
                ]
            langsys.FeatureIndex = sorted(
                feature_index_map[("old", index)]
                for index in langsys.FeatureIndex
            )
            langsys.FeatureCount = len(langsys.FeatureIndex)

    old_scripts = {
        record.ScriptTag: record.Script
        for record in existing.ScriptList.ScriptRecord
    }
    for added_record in added.ScriptList.ScriptRecord:
        script_tag = added_record.ScriptTag
        added_script = added_record.Script
        existing_script = old_scripts.get(script_tag)
        if existing_script is None:
            cloned_script = copy.deepcopy(added_script)
            added_index_map = {
                index: feature_index_map[("new", index)]
                for index in range(len(added_feature_records))
            }
            remap_added_langsys(
                cloned_script.DefaultLangSys,
                added_index_map,
            )
            default_indices = (
                tuple(cloned_script.DefaultLangSys.FeatureIndex)
                if cloned_script.DefaultLangSys is not None
                else ()
            )
            for language_record in cloned_script.LangSysRecord:
                remap_added_langsys(
                    language_record.LangSys,
                    added_index_map,
                )
                language_record.LangSys.FeatureIndex = sorted(
                    set(language_record.LangSys.FeatureIndex).union(
                        default_indices
                    )
                )
                language_record.LangSys.FeatureCount = len(
                    language_record.LangSys.FeatureIndex
                )
            existing.ScriptList.ScriptRecord.append(
                copy.deepcopy(added_record)
            )
            existing.ScriptList.ScriptRecord[-1].Script = cloned_script
            continue
        added_index_map = {
            index: feature_index_map[("new", index)]
            for index in range(len(added_feature_records))
        }
        default_indices = (
            tuple(
                added_index_map[index]
                for index in added_script.DefaultLangSys.FeatureIndex
            )
            if added_script.DefaultLangSys is not None
            else ()
        )
        existing_script.DefaultLangSys = merge_langsys(
            existing_script.DefaultLangSys,
            added_script.DefaultLangSys,
            added_index_map,
        )
        old_languages = {
            record.LangSysTag: record
            for record in existing_script.LangSysRecord
        }
        for added_language in added_script.LangSysRecord:
            current = old_languages.get(added_language.LangSysTag)
            if current is None:
                cloned = copy.deepcopy(added_language)
                remap_added_langsys(
                    cloned.LangSys,
                    added_index_map,
                )
                cloned.LangSys.FeatureIndex = sorted(
                    set(cloned.LangSys.FeatureIndex).union(default_indices)
                )
                cloned.LangSys.FeatureCount = len(
                    cloned.LangSys.FeatureIndex
                )
                existing_script.LangSysRecord.append(cloned)
            else:
                current.LangSys = merge_langsys(
                    current.LangSys,
                    added_language.LangSys,
                    added_index_map,
                    default_indices,
                )
        added_language_tags = {
            language_record.LangSysTag
            for language_record in added_script.LangSysRecord
        }
        for language_record in existing_script.LangSysRecord:
            if language_record.LangSysTag not in added_language_tags:
                language_record.LangSys.FeatureIndex = sorted(
                    set(language_record.LangSys.FeatureIndex).union(
                        default_indices
                    )
                )
                language_record.LangSys.FeatureCount = len(
                    language_record.LangSys.FeatureIndex
                )

    existing.ScriptList.ScriptRecord.sort(key=lambda record: record.ScriptTag)
    existing.ScriptList.ScriptCount = len(existing.ScriptList.ScriptRecord)
    return existing


def install_context_feature(font, lookups, active):
    table = ot.GSUB()
    table.Version = 0x10000
    table.LookupList = ot.LookupList()
    table.LookupList.Lookup = lookups
    table.LookupList.LookupCount = len(lookups)
    record = ot.FeatureRecord()
    record.FeatureTag = "calt"
    record.Feature = ot.Feature()
    record.Feature.FeatureParams = None
    record.Feature.LookupListIndex = active
    record.Feature.LookupCount = len(active)
    table.FeatureList = ot.FeatureList()
    table.FeatureList.FeatureRecord = [record]
    table.FeatureList.FeatureCount = 1
    table.ScriptList = ot.ScriptList()
    table.ScriptList.ScriptRecord = []
    for tag in ("DFLT", "hani"):
        script = ot.ScriptRecord()
        script.ScriptTag = tag
        script.Script = ot.Script()
        script.Script.LangSysCount = 0
        script.Script.LangSysRecord = []
        lang = ot.LangSys()
        lang.LookupOrder = None
        lang.ReqFeatureIndex = 0xFFFF
        lang.FeatureIndex = [0]
        lang.FeatureCount = 1
        script.Script.DefaultLangSys = lang
        table.ScriptList.ScriptRecord.append(script)
    table.ScriptList.ScriptCount = 2
    if "GSUB" in font:
        table = merge_gsub(font["GSUB"].table, table)
    else:
        font["GSUB"] = newTable("GSUB")
    font["GSUB"].table = table
    return len(lookups)


def update_metrics(
    font: TTFont,
    annotation_glyphs: set[str],
) -> None:
    glyph_order = font.getGlyphOrder()
    for glyph_name in glyph_order:
        font["glyf"][glyph_name].recalcBounds(font["glyf"])
        if glyph_name.startswith(("annotated_", "pinyin_label_")):
            advance, _ = font["hmtx"][glyph_name]
            font["hmtx"][glyph_name] = (advance, font["glyf"][glyph_name].xMin)
    font["maxp"].recalc(font)
    hhea = font["hhea"]
    os2 = font["OS/2"]
    if annotation_glyphs:
        annotation_top = max(
            font["glyf"][glyph_name].yMax
            for glyph_name in annotation_glyphs
        )
        annotation_bottom = min(
            font["glyf"][glyph_name].yMin
            for glyph_name in annotation_glyphs
        )
        ascent = max(hhea.ascent, annotation_top + 20)
        descent = min(hhea.descent, annotation_bottom - 20)
    else:
        ascent = hhea.ascent
        descent = hhea.descent
    hhea.ascent = ascent
    hhea.descent = descent
    hhea.advanceWidthMax = max(
        advance for advance, _ in font["hmtx"].metrics.values()
    )
    hhea.numberOfHMetrics = len(glyph_order)
    os2.sTypoAscender = max(os2.sTypoAscender, ascent)
    os2.sTypoDescender = min(os2.sTypoDescender, descent)
    os2.usWinAscent = max(os2.usWinAscent, ascent)
    os2.usWinDescent = max(os2.usWinDescent, -descent)
    os2.usMaxContext = max(os2.usMaxContext, 16)

    if "vmtx" in font:
        update_vertical_metrics(font)

    unicode_codepoints = sorted(font.getBestCmap())
    bmp_codepoints = [value for value in unicode_codepoints if value <= 0xFFFF]
    if bmp_codepoints:
        os2.usFirstCharIndex = bmp_codepoints[0]
        os2.usLastCharIndex = min(bmp_codepoints[-1], 0xFFFF)
    os2.recalcUnicodeRanges(font)


def update_vertical_metrics(font):
    vertical_metrics = font["vmtx"].metrics
    glyph_order = font.getGlyphOrder()
    fallback_metric = None
    for codepoint in (0x4E2D, 0x4E00, 0x3000):
        glyph_name = font.getBestCmap().get(codepoint)
        if glyph_name is None:
            continue
        glyph = font["glyf"][glyph_name]
        if glyph.isComposite() and glyph.components:
            glyph_name = glyph.components[0].glyphName
        fallback_metric = vertical_metrics.get(glyph_name)
        if fallback_metric is not None:
            break
    if fallback_metric is None:
        fallback_metric = next(iter(vertical_metrics.values()))
    for glyph_name in glyph_order:
        if glyph_name in vertical_metrics:
            continue
        glyph = font["glyf"][glyph_name]
        if glyph.isComposite() and glyph.components:
            base_name = glyph.components[0].glyphName
            vertical_metrics[glyph_name] = vertical_metrics.get(
                base_name, fallback_metric
            )
        else:
            vertical_metrics[glyph_name] = fallback_metric
    font["vhea"].numberOfVMetrics = len(glyph_order)

def restrict_hanzi_cmap(
    font: TTFont,
    allowed_hanzi: set[int],
) -> None:
    for cmap_table in font["cmap"].tables:
        if not cmap_table.isUnicode():
            continue
        if cmap_table.format == 14:
            for selector, entries in list(cmap_table.uvsDict.items()):
                cmap_table.uvsDict[selector] = [
                    (cp, glyph) for cp, glyph in entries
                    if not is_han(chr(cp)) or cp in allowed_hanzi
                ]
            continue
        for codepoint in list(cmap_table.cmap):
            if is_han(chr(codepoint)) and codepoint not in allowed_hanzi:
                del cmap_table.cmap[codepoint]


def write_defaults(defaults: dict[int, dict]) -> None:
    output = {
        f"{codepoint:05X}": value
        for codepoint, value in sorted(defaults.items())
    }
    DEFAULT_READINGS_PATH.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def fit_glyph_limit(font, variants, annotations):
    """Inline infrequently shared outlines until unused component glyphs can be dropped."""
    candidates = iter(names[0] for cp, names in sorted(variants.items(), reverse=True)
                      if len(names) == 1)
    while (excess := len(font.getGlyphOrder()) - 65535) > 0:
        batch = list(islice(candidates, excess + 128))
        if not batch:
            raise ValueError("The annotated font exceeds 65,535 glyphs. Subset the input font and try again.")
        for name in batch:
            coordinates, ends, flags = font["glyf"][name].getCoordinates(font["glyf"])
            coordinates.toInt()
            glyph = Glyph()
            glyph.numberOfContours = len(ends)
            glyph.coordinates, glyph.endPtsOfContours, glyph.flags = coordinates, ends, flags
            glyph.program = Program()
            glyph.program.fromBytecode(b"")
            font["glyf"][name] = glyph
        options = subset.Options()
        options.layout_features = ["*"]
        options.name_IDs = options.name_languages = ["*"]
        subsetter = subset.Subsetter(options=options)
        selectors = {v for t in font["cmap"].tables if t.format == 14 for v in t.uvsDict}
        subsetter.populate(unicodes=selectors.union(font.getBestCmap()), glyphs=annotations)
        # New glyphs need vertical metrics before the subsetter visits vmtx.
        if "vmtx" in font:
            vmetrics = font["vmtx"].metrics
            for name in font.getGlyphOrder():
                if name not in vmetrics:
                    glyph = font["glyf"][name]
                    base = glyph.components[0].glyphName if glyph.isComposite() else ".notdef"
                    vmetrics[name] = vmetrics.get(base, vmetrics[".notdef"])
        subsetter.subset(font)


def verify_word_shaping(path, font, rows, defaults, glyphs):
    shaper = make_harfbuzz_font(path.read_bytes())
    gids = {key: font.getGlyphID(name) for key, name in glyphs.items()}
    checked = 0
    errors = []
    for row in rows:
        word = row["word"]
        if len(word) < 2 or any(ord(c) not in defaults for c in word):
            continue
        buffer = hb.Buffer()
        buffer.add_str(word)
        buffer.guess_segment_properties()
        buffer.language = "zh-Hans"
        hb.shape(shaper, buffer)
        actual = [info.codepoint for info in buffer.glyph_infos]
        for i, c in enumerate(word):
            sounds = {r[i] for r in row["readings"]}
            if len(sounds) == 1:
                sound = sounds.pop()
                if len(actual) != len(word) or gids.get((ord(c), sound)) != actual[i]:
                    errors.append((word, i, sound))
                    if len(errors) == 10:
                        raise ValueError(f"Shaping mismatches: {errors}")
                    break
        checked += 1
    if errors:
        raise ValueError(f"Shaping mismatches: {errors}")
    return checked


def build_font(corpus_dir=ROOT / "corpus") -> None:
    from polyphone_context import conflicting_pairs, learn_contexts, reconcile_modern_words

    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    readings_by_codepoint = load_json(CHARACTER_READINGS_PATH)
    word_rows = load_word_rows()
    corpus_frequencies = load_corpus_frequencies()
    requested = collect_coverage()["RequestedUnion"]
    defaults = select_default_readings(
        readings_by_codepoint, corpus_frequencies, requested
    )
    original_words = word_rows
    confirmed = reconcile_modern_words(original_words, readings_by_codepoint)
    import jieba
    import jieba.posseg as posseg
    jieba.initialize()
    # Keep precise historical and technical collocations in running text.
    # Isolate only pairs liable to be ordinary cross-boundary sequences.
    tags = posseg.dt.word_tag_tab
    def boundary_risk(word):
        return any((tags.get(c, "")[:1] in {"u", "p", "r", "c", "d"}
                    and (jieba.dt.FREQ.get(c) or 0) >= 10000)
                   for c in word) or all((jieba.dt.FREQ.get(c) or 0) >= 50000 for c in word)
    isolated = {r["word"] for r in original_words if len(r["word"]) == 2
                and r["source"] == "hanyu_dacidian" and not jieba.dt.FREQ.get(r["word"])
                and boundary_risk(r["word"])
                and r["word"] not in confirmed}
    disputed = conflicting_pairs(original_words, defaults) - confirmed.keys()
    isolated.update(disputed)
    running_words = [{**r, "readings": [confirmed[r["word"]]]} if r["word"] in confirmed
                     else r for r in original_words if r["word"] not in isolated]
    word_rows, learned_report = learn_contexts(
        running_words, defaults, readings_by_codepoint, isolated, corpus_dir=corpus_dir,
    )
    word_rows += [r for r in original_words if r["word"] in isolated]
    learned_report["historical_pairs_isolated_only"] = len(isolated)
    learned_report["historical_pairs_contradicted_in_training"] = len(disputed)
    learned_report["modern_readings_corroborated"] = len(confirmed)
    for key, entries in readings_by_codepoint.items():
        error_for = entries[0].get("error_for")
        if error_for and ord(error_for) in defaults:
            target_sound = defaults[ord(error_for)]["pinyin"]
            match = next((r for r in entries if normalize_pinyin(r["pinyin"]) == target_sound), None)
            if match:
                defaults[int(key, 16)].update(match, pinyin=target_sound, reason="dictionary_error_form")
        canonical = entries[0].get("canonical")
        if canonical and ord(canonical) in defaults:
            defaults[int(key, 16)] = {**defaults[ord(canonical)], "canonical": canonical}
    for key, entries in readings_by_codepoint.items():
        if target := entries[0].get("regional_reference"):
            defaults[int(key, 16)] = {**defaults[ord(target)], "regional_reference": target}
    write_defaults(defaults)

    plain = selected_regional_characters().keys() - defaults.keys()
    included = set(defaults) | plain
    font, codepoint_glyphs = convert_base_font(included)
    supplement_count, unresolved_supplement = add_supplement_glyphs(
        font,
        codepoint_glyphs,
        included,
    )
    if unresolved_supplement:
        raise ValueError(f"Missing source outlines: {sorted(unresolved_supplement)}")
    annotation_defaults = {**defaults, **{cp: {"pinyin": sound} for cp, sound in SYMBOL_PINYIN.items()}}

    axis_coordinates = ANNOTATION_AXES
    axis_font = annotation_font()
    axis_bytes_stream = io.BytesIO()
    axis_font.save(axis_bytes_stream)
    axis_bytes = axis_bytes_stream.getvalue()

    (
        default_glyphs,
        glyphs_by_codepoint_reading,
        variants_by_codepoint,
        unsupported_readings,
    ) = build_annotation_glyphs(
        font,
        codepoint_glyphs,
        annotation_defaults,
        word_rows,
        axis_font,
        axis_bytes,
    )
    context_rules = collect_context_rules(
        word_rows,
        defaults,
        codepoint_glyphs,
        default_glyphs,
        glyphs_by_codepoint_reading,
    )
    if set(default_glyphs) != set(annotation_defaults) or unsupported_readings:
        raise ValueError(f"Incomplete annotation: missing={set(annotation_defaults)-set(default_glyphs)}, unsupported={unsupported_readings}")
    restrict_hanzi_cmap(font, included)
    fit_glyph_limit(font, variants_by_codepoint, set(glyphs_by_codepoint_reading.values()))
    print(f"Compiling {len(context_rules):,} contextual replacements", flush=True)
    lookups, active = build_word_lookups(font, context_rules, default_glyphs, word_rows,
                                         corpus_frequencies.get("word_frequencies", {}),
                                         isolated, variants_by_codepoint)
    lookup_count = install_context_feature(font, lookups, active)

    if len(font.getGlyphOrder()) > 0xFFFF:
        raise ValueError(
            f"Generated font has {len(font.getGlyphOrder())} glyphs; "
            "TrueType maxp supports at most 65,535."
        )
    coverage = collect_coverage()
    requested_with_readings = {
        int(codepoint, 16) for codepoint in readings_by_codepoint
    } & coverage["RequestedUnion"]
    restrict_hanzi_cmap(font, requested_with_readings | plain)
    set_font_names(font)
    update_metrics(font, set(glyphs_by_codepoint_reading.values()))
    build_path = OUTPUT_FONT_PATH.with_suffix(".building.ttf")
    font.save(build_path)

    with TTFont(build_path) as saved_font:
        final_map = set(saved_font.getBestCmap())
        glyph_ids = {cp: font.getGlyphID(default_glyphs[cp]) for cp in defaults}
        glyph_ids.update((cp, font.getGlyphID(codepoint_glyphs[cp])) for cp in plain)
        for table in saved_font["cmap"].tables:
            if table.isUnicode() and table.format != 14:
                mapped = {cp: saved_font.getGlyphID(name) for cp, name in table.cmap.items() if is_han(chr(cp))}
                expected = {cp: gid for cp, gid in glyph_ids.items() if table.format != 4 or cp <= 0xffff}
                if mapped != expected:
                    raise ValueError(f"Unicode cmap format {table.format} differs from annotated Han set")
                for cp in SYMBOL_PINYIN:
                    if saved_font.getGlyphID(table.cmap[cp]) != font.getGlyphID(default_glyphs[cp]):
                        raise ValueError(f"Missing symbol annotation U+{cp:04X}")
    checked_words = verify_word_shaping(build_path, font, original_words, defaults, glyphs_by_codepoint_reading)
    original_by_word = {row["word"]: row["readings"] for row in original_words}
    learned_words = [row for row in word_rows if row["readings"] != original_by_word.get(row["word"])]
    learned_report["changed_words_verified"] = verify_word_shaping(build_path, font, learned_words, defaults, glyphs_by_codepoint_reading)
    build_path.replace(OUTPUT_FONT_PATH)
    report = {
        "output_font": str(OUTPUT_FONT_PATH),
        "coverage_counts": {
            name: len(codepoints) for name, codepoints in coverage.items()
        },
        "requested_hanzi": len(coverage["RequestedUnion"]),
        "characters_with_pronunciation": len(readings_by_codepoint),
        "characters_annotated": len(defaults),
        "digit_glyphs_annotated": 2 * len(DIGIT_PINYIN),
        "zhuyin_symbols_annotated": len(ZHUYIN_PINYIN) + len(EXTENDED_ZHUYIN),
        "zhuyin_letters_annotated": len(ZHUYIN_PINYIN) + len(EXTENDED_ZHUYIN),
        "zhuyin_tone_marks_annotated": 0,
        "learned_contexts": learned_report,
        "source_font_hanzi": len(font_cmap(BASE_FONT_PATH) & coverage["RequestedUnion"]),
        "supplement_glyphs_added": supplement_count,
        "supplement_glyphs_unresolved": len(unresolved_supplement),
        "requested_hanzi_without_pronunciation": len(
            coverage["RequestedUnion"] - requested_with_readings
        ),
        "requested_hanzi_missing_in_output": len(
            included - final_map
        ),
        "requested_hanzi_without_pronunciation_in_output": len(
            (coverage["RequestedUnion"] - requested_with_readings) & final_map
        ),
        "contextual_rules": len(context_rules),
        "contextual_lookups": lookup_count,
        "words_verified_with_harfbuzz": checked_words,
        "unsupported_pinyin_readings": sorted(unsupported_readings),
        "glyph_count": len(font.getGlyphOrder()),
        "annotation_font_axes": axis_coordinates,
        "annotation_scale_y": ANNOTATION_SCALE_Y,
        "annotation_max_width": ANNOTATION_MAX_WIDTH,
        "corpus_frequency_file_used": CORPUS_FREQUENCIES_PATH.is_file(),
        "file_size_bytes": OUTPUT_FONT_PATH.stat().st_size,
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build the original Pinyin Study Sans edition.")
    parser.add_argument("--corpus-dir", type=Path, default=ROOT / "corpus")
    build_font(parser.parse_args().corpus_dir)
