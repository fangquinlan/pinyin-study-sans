"""Rank encoded Han in transcription bodies, relative to a specified release."""
import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

from fontTools.ttLib import TTFont
from prepare_data import BASE_FONT_PATH, GENERATED_DIR, PLANGOTHIC_PATHS, is_han


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    with TTFont(args.baseline) as font:
        existing = set(font.getBestCmap())
    supplied = set()
    for path in (BASE_FONT_PATH, *PLANGOTHIC_PATHS):
        with TTFont(path) as font:
            supplied.update(font.getBestCmap())
    counts, documents, examples = [], [], {}
    for name in ("jiagu", "jinwen"):
        data = json.loads((args.corpus / f"{name}.json").read_bytes())
        rows = data["records"].items() if name == "jiagu" else ((r["通鉴编号"], r) for r in data)
        counts.append(Counter())
        documents.append(Counter())
        for key, row in rows:
            text = row.get("释文") or ""
            # Preserve restored characters in square brackets, but not image
            # references, graph descriptions, interpretative glosses or notes.
            body = re.sub(r"〖[^〗]*〗|〔GT-[^〕]*〕|［image[^］]*］", " ", text, flags=re.I)
            body = re.sub(r"\{[^{}\n]*\}|（[^（）\n]*）|\([^()\n]*\)", " ", body)
            body = re.sub(r"\{[^{}\n]*\}|（[^（）\n]*）|\([^()\n]*\)", " ", body)
            chars = Counter(c for c in body if ord(c) not in existing and is_han(c))
            counts[-1].update(chars)
            documents[-1].update(chars.keys())
            for c in chars:
                examples.setdefault((name, c), key)
    order = sorted(documents[0].keys() | documents[1].keys(), key=lambda c:
                   (-sum(x[c] for x in documents), -sum(x[c] for x in counts), ord(c)))
    with (GENERATED_DIR / "inscription_missing_rank.tsv").open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f, delimiter="\t")
        out.writerow(("排名", "码位", "字", "甲骨条数", "金文条数", "甲骨字次", "金文字次",
                      "甲骨示例编号", "金文示例编号", "本地有字形"))
        for i, c in enumerate(order, 1):
            out.writerow((i, f"U+{ord(c):X}", c, *(x[c] for x in documents + counts),
                          examples.get(("jiagu", c), ""), examples.get(("jinwen", c), ""), int(ord(c) in supplied)))


if __name__ == "__main__":
    main()
