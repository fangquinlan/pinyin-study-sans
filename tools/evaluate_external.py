"""Score the shipped font on published sets and a reproducible CVTE holdout."""

import argparse
from collections import Counter
import json
from pathlib import Path

from build_font import CHARACTER_READINGS_PATH, load_json
from evaluate_polyphones import FontReader
from polyphone_datasets import REVISIONS, evaluation_sets, marked_samples, sentence_key


def main():
    parser = argparse.ArgumentParser()
    for name in ("font", "defaults", "baseline", "baseline-defaults", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    chars = load_json(CHARACTER_READINGS_PATH)
    def reader(path, defaults):
        return FontReader(path, {int(k, 16): v for k, v in load_json(defaults).items()})
    old, new = reader(args.baseline, args.baseline_defaults), reader(args.font, args.defaults)
    cpp = {sentence_key(t) for t, _, _ in marked_samples("CPP", "train")}
    stats = Counter()
    result = {"sources": REVISIONS, "baseline": old.font["name"].getDebugName(5),
              "version": new.font["name"].getDebugName(5),
              "cvte_partition": "BLAKE2b-64(normalized sentence) modulo 100 < 5", "sets": {}}
    for name, rows in evaluation_sets(stats):
        rows = list(rows)
        cases = [r for r in rows if f"{ord(r[0][r[1]]):05X}" in chars]
        a = old.decode(cases, chars)
        b = a if args.baseline.resolve() == args.font.resolve() else new.decode(cases, chars)
        def summarize(indices):
            pairs = Counter((a[i] == cases[i][2], b[i] == cases[i][2]) for i in indices)
            return {"targets": pairs.total(), "before": pairs[True, True] + pairs[True, False],
                    "after": pairs[True, True] + pairs[False, True],
                    "fixed": pairs[False, True], "regressed": pairs[True, False]}
        # One vote per distinct target and gold label in the unseen-sentence view.
        unique = {r: i for i, r in enumerate(cases) if sentence_key(r[0]) not in cpp}
        counts = summarize(range(len(cases)))
        examples = {"fixed": [], "regressed": []}
        for (t, pos, gold), first, last in zip(cases, a, b, strict=True):
            section = "fixed" if last == gold else "regressed"
            if (first == gold) != (last == gold) and len(examples[section]) < 30:
                examples[section].append([t[max(0,pos-6):pos]+"["+t[pos]+"]"+t[pos+1:pos+7], first, last, gold])
        result["sets"][name] = {**counts, "outside_font": len(rows) - len(cases),
                                "distinct_targets_outside_cpp_train": summarize(unique.values()),
                                "examples": examples}
        if name == "PolyBench-ALLinONE":
            sentences = {t for t, _, _ in cases}
            failed_old = {t for (t, _, g), p in zip(cases, a) if p != g}
            failed_new = {t for (t, _, g), p in zip(cases, b) if p != g}
            result["sets"][name]["all_targets_in_sentence_correct"] = {
                "sentences": len(sentences), "before": len(sentences - failed_old),
                "after": len(sentences - failed_new)}
        print(name, counts, flush=True)
    result["cvte_skipped"] = dict(stats)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
