"""Compare actual HarfBuzz output at the annotated character of each CPP sentence."""

import argparse
from collections import Counter
import io
import json
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont

from build_font import (
    CHARACTER_READINGS_PATH, DEFAULT_READINGS_PATH,
    GENERATED_DIR, OUTPUT_FONT_PATH, WORD_READINGS_PATH, annotation_font, add_pinyin_label, load_corpus_frequencies,
    load_json, make_harfbuzz_font, select_default_readings,
)
from polyphone_context import numbered, samples


class FontReader:
    def __init__(self, path, defaults):
        self.font = TTFont(path)
        self.shaper = hb.Font(hb.Face(path.read_bytes()))
        self.readings = {}
        self.labels = {}
        cmap = self.font.getBestCmap()
        for cp, choice in defaults.items():
            name = cmap[cp]
            self.readings[self.font.getGlyphID(name)] = choice["pinyin"]
            glyph = self.font["glyf"][name]
            if glyph.isComposite():
                self.labels[glyph.components[-1].glyphName] = choice["pinyin"]

    def shape(self, text):
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.direction, buffer.script, buffer.language = "ltr", "Hani", "zh-Hans"
        hb.shape(self.shaper, buffer)
        return {i.cluster: i.codepoint for i in buffer.glyph_infos}

    def read(self, gid):
        if gid not in self.readings and gid is not None:
            glyph = self.font["glyf"][self.font.getGlyphName(gid)]
            if glyph.isComposite():
                self.readings[gid] = self.labels.get(glyph.components[-1].glyphName)
        return self.readings.get(gid)

    def decode(self, cases, character_readings):
        gids = [self.shape(text).get(pos) for text, pos, _ in cases]
        unknown = {gid for gid in gids if not self.read(gid)}
        if unknown:
            # Match the actual outlines for syllables that no default character uses.
            # This also covers alternates introduced solely by a learned phrase.
            candidates = {r["pinyin"] for entries in character_readings.values() for r in entries}
            with WORD_READINGS_PATH.open(encoding="utf-8") as source:
                for line in source:
                    for variant in json.loads(line)["readings"]:
                        candidates.update(variant)
            axis = annotation_font(self.font["name"].getDebugName(5).removeprefix("Version "))
            stream = io.BytesIO()
            axis.save(stream)
            shaper = make_harfbuzz_font(stream.getvalue())
            outlines = axis.getGlyphSet()
            glyf = self.font["glyf"]

            def signature(name):
                coords, ends, flags = glyf[name].getCoordinates(glyf)
                return tuple(coords), tuple(ends), bytes(flags)

            wanted = {}
            for gid in unknown:
                glyph = glyf[self.font.getGlyphName(gid)] if gid else None
                if glyph is None or not glyph.isComposite():
                    raise ValueError(f"Missing annotation at glyph ID {gid}")
                wanted.setdefault(signature(glyph.components[-1].glyphName), []).append(gid)
            axis_order = axis.getGlyphOrder()
            for reading in sorted(candidates):
                result = add_pinyin_label(self.font, outlines, axis_order, shaper, reading, [], {}, set())
                if result:
                    for gid in wanted.pop(signature(result[0]), []):
                        self.readings[gid] = reading
                if not wanted:
                    break
            if wanted:
                raise ValueError(f"Unidentified label outlines at glyph IDs {list(wanted.values())}")
        return [numbered(self.readings[gid]) for gid in gids]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path, help="Previous TTF")
    parser.add_argument("--baseline-defaults", type=Path, help="Default readings from that build (required from 1.003 onwards)")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    args = parser.parse_args()
    data = load_json(CHARACTER_READINGS_PATH)
    if args.baseline_defaults:
        before = {int(cp, 16): row for cp, row in load_json(args.baseline_defaults).items()}
    else:
        if TTFont(args.baseline)["name"].getDebugName(5) != "Version 1.002":
            parser.error("--baseline-defaults is required for baselines other than 1.002")
        before = select_default_readings(data, load_corpus_frequencies(), {int(k, 16) for k in data})
    after = {int(cp, 16): row for cp, row in load_json(DEFAULT_READINGS_PATH).items()}
    cases = list(samples(args.split))
    training_sentences = {text for text, _, _ in samples("train")}
    old = FontReader(args.baseline, before).decode(cases, data)
    new = FontReader(OUTPUT_FONT_PATH, after).decode(cases, data)
    breakdown = Counter()
    novel = Counter()
    corrected = []
    regressed = []
    for (text, pos, gold), first, last in zip(cases, old, new, strict=True):
        outcome = (first == gold, last == gold)
        breakdown[outcome] += 1
        if text not in training_sentences:
            novel[outcome] += 1
        if outcome[0] != outcome[1]:
            sample = [text[max(0, pos-6):pos] + "[" + text[pos] + "]" + text[pos+1:pos+7], first, last, gold]
            (corrected if outcome[1] else regressed).append(sample)

    def totals(counts):
        return {"targets": counts.total(), "baseline_correct": counts[True, True] + counts[True, False],
                "new_correct": counts[True, True] + counts[False, True],
                "corrected": counts[False, True], "regressed": counts[True, False]}

    with TTFont(args.baseline, lazy=True) as previous, TTFont(OUTPUT_FONT_PATH, lazy=True) as current:
        versions = {"baseline_version": previous["name"].getDebugName(5),
                    "font_version": current["name"].getDebugName(5)}
    report = {"split": args.split, **versions, "all": totals(breakdown), "unseen_sentences": totals(novel),
              "corrected_examples": corrected[:50], "regressed_examples": regressed[:50]}
    (GENERATED_DIR / f"cpp_{args.split}_evaluation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report["all"], report["unseen_sentences"])
    print("Improvements", corrected[:12], "Regressions", regressed[:8])


if __name__ == "__main__":
    main()
