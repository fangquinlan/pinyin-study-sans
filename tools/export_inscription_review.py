"""Prepare a single editable shortlist, keeping glosses separate from dictionary sounds."""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont
from prepare_data import BASE_FONT_PATH, GENERATED_DIR, PLANGOTHIC_PATHS, ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-readings", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.candidate_readings.read_bytes())
    with (GENERATED_DIR / "inscription_missing_rank.tsv").open(encoding="utf-8-sig") as f:
        pool = [r for r in csv.DictReader(f, delimiter="\t") if r["字"] not in "𠀤𰻝𰻞"]
    groups = ("甲骨", "金文")
    orders = {g: sorted((r for r in pool if int(r[g+"条数"])),
                        key=lambda r: (-int(r[g+"条数"]), -int(r[g+"字次"]), ord(r["字"]))) for g in groups}
    excluded = {g: set() for g in groups}
    while True:
        picks = {g: [r for r in orders[g] if r["字"] not in excluded[g]][:40] for g in groups}
        common = [r for r in picks["甲骨"] if r in picks["金文"]]
        if not common:
            break
        for r in common:
            loser = min(groups, key=lambda g: (int(r[g+"条数"]), int(r[g+"字次"])))
            excluded[loser].add(r["字"])
    rows = [r for g in groups for r in picks[g]]
    chars = "".join(r["字"] for r in rows)
    # Require immediate attachment; don't let the end of an IDS become a headword.
    pattern = re.compile(rf"([{chars}])[\]］]?(?:\{{([^{{}}\n]+)\}}|（([^（）\n]+)）)")
    glosses = defaultdict(Counter)
    for name in ("jiagu", "jinwen"):
        corpus = json.loads((args.corpus / f"{name}.json").read_bytes())
        records = corpus["records"].values() if name == "jiagu" else corpus
        for record in records:
            text = re.sub(r"〖[^〗]*〗", " ", record.get("释文") or "")
            for m in pattern.finditer(text):
                gloss = m[2] or m[3]
                if len(gloss) <= 6:
                    glosses[m[1]][gloss] += 1
    outdir = ROOT / "output"
    names = {"hanyu_dazidian": "汉语大字典", "hanyu_dacidian": "汉语大词典", "xiandai7": "现汉7"}
    image = Image.new("RGB", (1200, 1450), "white")
    draw = ImageDraw.Draw(image)
    caption = ImageFont.truetype(str(BASE_FONT_PATH), 19)
    body = []
    for path in (BASE_FONT_PATH, *PLANGOTHIC_PATHS):
        with TTFont(path) as font:
            body.append((font.getBestCmap(), ImageFont.truetype(str(path), 43)))
    with (outdir / "甲骨金文释文_80字审校.tsv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(("序号", "分组", "字", "码位", "词典候选音", "词典依据（含参照字）", "原释文括注（字次，供辨义）",
                         "甲骨条数", "金文条数", "甲骨字次", "金文字次", "甲骨示例编号", "金文示例编号", "审定音或淘汰"))
        for i, r in enumerate(rows):
            c = r["字"]
            entries = data.get(f"{ord(c):05X}", [])
            sounds = list(dict.fromkeys(a["pinyin"] for a in entries))
            evidence = [names[a["source"]] + ("→" + a["via"] if "via" in a else "") +
                        ("〔" + a["word"] + "〕" if "word" in a else "") + ":" + a["pinyin"] for a in entries]
            writer.writerow((i + 1, groups[i//40], c, r["码位"], " / ".join(sounds), "；".join(evidence),
                             "；".join(f"{k}×{v}" for k, v in glosses[c].most_common(5)),
                             *(r[k] for k in ("甲骨条数", "金文条数", "甲骨字次", "金文字次", "甲骨示例编号", "金文示例编号")), ""))
            x, y = i % 8 * 150, i // 8 * 145
            draw.text((x+8, y+5), f"{i+1:02}  {r['码位']}", fill="#526361", font=caption)
            glyphfont = next(font for cmap, font in body if ord(c) in cmap)
            draw.text((x+8, y+24), c, font=glyphfont, fill="#152a28")
            for j in range(0, len(sounds), 2):
                draw.text((x+8, y+79+j*9), " / ".join(sounds[j:j+2]), font=caption, fill="#24433d")
    image.save(outdir / "甲骨金文释文_80字审校.png")
    with (outdir / "甲骨金文释文_80字批注.txt").open("w", encoding="utf-8-sig") as f:
        for i, r in enumerate(rows):
            if i % 40 == 0:
                f.write(f"\n{groups[i//40]}释文：40 字\n")
            sounds = dict.fromkeys(a["pinyin"] for a in data.get(f"{ord(r['字']):05X}", []))
            f.write(f"{i+1:02}. {r['字']}【{' / '.join(sounds)}】\n")


if __name__ == "__main__":
    main()
