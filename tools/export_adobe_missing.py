"""List every missing encoded ideograph, separating independently encoded radicals."""

import csv
import unicodedata
from collections import Counter

from fontTools.ttLib import TTFont

from build_font import OUTPUT_DIR, OUTPUT_FONT_PATH
from prepare_data import ADOBE_FILES, read_cid2code


def main():
    with TTFont(OUTPUT_FONT_PATH) as font:
        cmap = {cp for cp, name in font.getBestCmap().items() if font.getGlyphID(name)}
        version = font["name"].getDebugName(5)
    text = [version, "按 Adobe cid2code 的 UTF32 列统计独立 Unicode 码位，兼容汉字计入；部首另列。"]
    counts = Counter()
    with (OUTPUT_DIR / "Adobe-Japan1-7_Adobe-KR-9_缺字明细.tsv").open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f, delimiter="\t")
        out.writerow(("字集", "类别", "码位", "字符", "Unicode 名称"))
        for name in ("Adobe-Japan1-7", "Adobe-KR-9"):
            missing = sorted(read_cid2code(ADOBE_FILES[name]) - cmap)
            for radical in (False, True):
                group = "独立部首" if radical else "汉字"
                chars = [chr(cp) for cp in missing if ("RADICAL" in unicodedata.name(chr(cp), "")) == radical]
                counts[name, group] = len(chars)
                text.extend(("", f"{name}：缺{group} {len(chars)} 个"))
                text.extend(" ".join(chars[i:i+16]) for i in range(0, len(chars), 16))
                out.writerows((name, group, f"U+{ord(c):04X}", c, unicodedata.name(c)) for c in chars)
    (OUTPUT_DIR / "Adobe-Japan1-7_Adobe-KR-9_缺字.txt").write_text("\n".join(text) + "\n", encoding="utf-8-sig")
    print(counts)


if __name__ == "__main__":
    main()
