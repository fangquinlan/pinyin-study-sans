"""Add tone-marked Mandarin annotations and contextual readings to a CJK font."""

import argparse
from collections import defaultdict
import csv
import gzip
import io
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata
from zipfile import ZipFile

from fontTools.ttLib import TTFont
from fontTools.ttLib.scaleUpem import scale_upem

from build_font import (
    ROOT, SYMBOL_PINYIN, annotation_font, build_annotation_glyphs,
    build_word_lookups, collect_context_rules, convert_base_font, fit_glyph_limit,
    install_context_feature, is_han, normalize_pinyin, update_metrics,
)

DATA = ROOT / "data"
SOURCES = ROOT / "sources"
CEDICT = SOURCES / "CC-CEDICT" / "cedict.txt.gz"
UNIHAN = SOURCES / "RegionalRepertoires" / "Unihan.zip"
TONE_MARKS = ("", "\u0304", "\u0301", "\u030c", "\u0300", "")
SYLLABLE = re.compile(r"([a-züê]+)([1-5])")


def tone_mark(label):
    match = SYLLABLE.fullmatch(label.lower().replace("u:", "ü").replace("v", "ü"))
    if not match:
        return None
    syllable, tone = match.groups()
    vowels = [index for index, letter in enumerate(syllable) if letter in "aeiouüê"]
    primary = next((syllable.index(v) for v in "aeê" if v in syllable), None)
    if primary is None:
        primary = syllable.index("ou") if "ou" in syllable else (vowels[-1] if vowels else 0)
    return normalize_pinyin(syllable[:primary + 1] + TONE_MARKS[int(tone)] + syllable[primary + 1:])


def unihan_defaults():
    readings = {}
    with ZipFile(UNIHAN) as archive, archive.open("Unihan_Readings.txt") as stream:
        for line in io.TextIOWrapper(stream, encoding="utf-8"):
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 3 and parts[1] == "kMandarin":
                readings[int(parts[0][2:], 16)] = normalize_pinyin(parts[2].split()[0])
    return readings


def cedict_readings():
    entries = defaultdict(set)
    with gzip.open(CEDICT, "rt", encoding="utf-8") as stream:
        for line in stream:
            match = re.match(r"(\S+) (\S+) \[([^\[\]]+)\]", line)
            if match is None:
                continue
            traditional, simplified, labels = match.groups()
            reading = tuple(tone_mark(label) for label in labels.split())
            if not all(reading):
                continue
            for word in (traditional, simplified):
                if len(word) == len(reading) and all(map(is_han, word)):
                    entries[word].add(reading)
    return entries


def project_readings():
    with (DATA / "inscription-readings-42.tsv").open(encoding="utf-8-sig", newline="") as stream:
        readings = {ord(row["字"]): row["默认拼音"] for row in csv.DictReader(stream, delimiter="\t")}
    with (DATA / "coverage" / "additional_readings.tsv").open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip() and not line.startswith("#"):
                _, character, reading = line.strip().split("\t")
                if not reading.startswith("同"):
                    readings[ord(character)] = reading
    return readings


def pronunciation_data():
    defaults = unihan_defaults()
    entries = cedict_readings()
    for word, variants in entries.items():
        if len(word) == 1 and len(variants) == 1:
            defaults.setdefault(ord(word), next(iter(variants))[0])
    defaults.update(project_readings())
    return defaults, {word: variants for word, variants in entries.items() if len(word) > 1}


def write_pronunciation_data(directory, defaults, entries):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "characters.tsv").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("codepoint\tcharacter\tpinyin\n")
        for cp, reading in sorted(defaults.items()):
            stream.write(f"U+{cp:04X}\t{chr(cp)}\t{reading}\n")
    with (directory / "words.tsv").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("word\tpinyin\n")
        for word, variants in sorted(entries.items()):
            for reading in sorted(variants):
                stream.write(f"{word}\t{' '.join(reading)}\n")


def read_overrides(path, defaults, entries):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            word, syllables = row["word"], tuple(map(normalize_pinyin, row["pinyin"].split()))
            if not word or not all(map(is_han, word)) or len(word) != len(syllables):
                raise ValueError(f"{path}: expected one pinyin syllable per Han character: {row}")
            if len(word) == 1:
                defaults[ord(word)] = syllables[0]
            else:
                entries[word] = {syllables}


def rename_font(font, family, input_notice):
    style = font["name"].getDebugName(2) or "Regular"
    postscript = re.sub(r"[^a-zA-Z0-9-]", "", f"{family}-{style}")[:63]
    if not postscript.strip("-") or not postscript.startswith(tuple("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")):
        raise ValueError("--family must contain a name starting with a Latin letter for the PostScript name.")
    if family.casefold() == (font["name"].getBestFamilyName() or "").casefold():
        raise ValueError("--family must differ from the input font family.")
    names = font["name"]
    replaced = {0, 1, 2, 3, 4, 6, 16, 17, 18, 20, 21, 22, 25}
    names.names = [record for record in names.names if record.nameID not in replaced]
    values = {
        0: "\n".join(filter(None, (input_notice,
            "Pinyin annotation outlines: Copyright 2025 The Google Sans Project Authors; "
            "Copyright 2022 The Google Sans Flex Project Authors."))),
        1: family, 2: style, 3: postscript, 4: f"{family} {style}",
        6: postscript, 16: family, 17: style,
    }
    for name_id, value in values.items():
        names.setName(value, name_id, 3, 1, 0x409)


def verify_output(path, defaults, annotated, glyph_ids):
    with TTFont(path) as saved:
        cmap = saved.getBestCmap()
        for cp in defaults:
            if saved.getGlyphID(cmap[cp]) != glyph_ids[annotated[cp]]:
                raise ValueError(f"Missing saved annotation for U+{cp:04X}")


def convert(args, readings, entries):
    if args.source.resolve() == args.output.resolve():
        raise ValueError("Choose an output path different from the input font.")
    with TTFont(args.source, fontNumber=args.face) as source:
        if not ("glyf" in source or "CFF " in source or "CFF2" in source):
            raise ValueError("The input must contain TrueType or CFF outlines.")
        if any(tag in source for tag in ("COLR", "SVG ", "CBDT", "sbix", "EBDT")):
            raise ValueError("Color and bitmap fonts are outside the supported input formats.")
        cmap = source.getBestCmap() or {}
        available = {cp for cp in cmap if is_han(chr(cp))}
        notice = "\n".join(dict.fromkeys(
            record.toUnicode() for record in source["name"].names if record.nameID == 0
        ))
        axes = {axis.axisTag for axis in source["fvar"].axes} if "fvar" in source else set()
    location = {tag: float(value) for tag, value in (axis.split("=", 1) for axis in args.axis)}
    if unknown := location.keys() - axes:
        raise ValueError(f"Unknown variation axes: {', '.join(sorted(unknown))}")
    defaults = {cp: {"pinyin": readings[cp]} for cp in available & readings.keys()}
    if not defaults:
        raise ValueError("The input font has no Han characters with matching readings.")
    rows = [{"word": word, "readings": sorted(variants)}
            for word, variants in sorted(entries.items()) if all(ord(c) in defaults for c in word)]
    if args.symbols:
        defaults.update({cp: {"pinyin": sound} for cp, sound in SYMBOL_PINYIN.items() if cp in cmap})

    font, bases = convert_base_font(available, args.source, face=args.face, location=location)
    font["post"].formatType = 3.0
    # Cached pixel widths and vertical bounds belong to the original glyph set.
    for tag in ("hdmx", "LTSH", "VDMX", "DSIG"):
        if tag in font:
            del font[tag]
    rename_font(font, args.family, notice)
    label_font = annotation_font()
    scale_upem(label_font, font["head"].unitsPerEm)
    stream = io.BytesIO()
    label_font.save(stream)
    annotated, glyphs, variants, unsupported = build_annotation_glyphs(
        font, bases, defaults, rows, label_font, stream.getvalue(), adaptive_baseline=True,
    )
    if unsupported or len(annotated) != len(defaults):
        raise ValueError(f"Unrenderable annotation syllables: {sorted(unsupported)}")
    rules = collect_context_rules(rows, defaults, bases, annotated, glyphs)
    fit_glyph_limit(font, variants, set(glyphs.values()))
    if rules:
        lookups, active = build_word_lookups(
            font, rules, annotated, rows, {}, set(), variants,
            feature_path=None, frequencies={},
        )
        install_context_feature(font, lookups, active)
    update_metrics(font, set(glyphs.values()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as temp:
        staged = Path(temp) / args.output.name
        font.save(staged)
        verify_output(staged, defaults, annotated, font.getReverseGlyphMap())
        staged.replace(args.output)
    print(f"{args.output}: {len(annotated):,} annotations, {len(rules):,} contextual replacements. "
          f"{len(available - defaults.keys()):,} Han characters kept without annotations.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Annotate an existing font")
    build.add_argument("source", type=Path, help="Input TTF, OTF, TTC or OTC")
    build.add_argument("output", type=Path, help="Output TrueType font")
    build.add_argument("--family", required=True, help="New, distinct font family name")
    build.add_argument("--face", type=int, default=0, help="Zero-based collection face index")
    build.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    build.add_argument("--overrides", type=Path, help="UTF-8 TSV with word and pinyin columns")
    build.add_argument("--symbols", action="store_true", help="Also annotate available digits and Zhuyin letters")
    export = commands.add_parser("export-data", help="Export reusable character and word reading TSVs")
    export.add_argument("directory", type=Path)
    args = parser.parse_args()
    defaults, entries = pronunciation_data()
    if args.command == "export-data":
        write_pronunciation_data(args.directory, defaults, entries)
    else:
        if args.overrides:
            read_overrides(args.overrides, defaults, entries)
        convert(args, defaults, entries)


if __name__ == "__main__":
    main()
