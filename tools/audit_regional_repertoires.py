"""Audit regional character codes and registered Macao variation sequences separately."""

from collections import Counter
import csv
import json
import re
from tempfile import TemporaryDirectory
import unicodedata
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from build_font import DEFAULT_READINGS_PATH, GENERATED_DIR, OUTPUT_FONT_PATH
from prepare_data import SOURCE_DIR, build, is_han

SOURCES = SOURCE_DIR / "RegionalRepertoires"


def entries():
    hk = json.loads((SOURCES / "HKSCS2016.json").read_bytes())
    assert len(hk) == len({r["codepoint"] for r in hk}) == 5032
    edition = {r["H-Source"]: int(r["codepoint"], 16) for r in
               json.loads((SOURCES / "HKSCS2016-2018-snapshot.json").read_bytes())}
    assert len(edition) == 5029
    for row in hk:
        cp = int(row["codepoint"], 16)
        assert chr(cp) == row["char"]
        if row["H-Source"] not in edition:
            continue
        cp = edition[row["H-Source"]]
        kind = ("other" if cp == 0x3007 else "radical" if "RADICAL" in unicodedata.name(chr(cp), "") else
                "han" if is_han(chr(cp)) else "other")
        yield "HKSCS-2016", row["H-Source"], kind, cp, None
    # Print edition, Table 1, p. i-52: the JSON contains single Unicode scalars only.
    for ref, cp, mark in [("H-8862", 0xCA, 0x304), ("H-8864", 0xCA, 0x30C),
                          ("H-88A3", 0xEA, 0x304), ("H-88A5", 0xEA, 0x30C)]:
        yield "HKSCS-2016", ref, "combining", cp, mark
    with ZipFile(SOURCES / "Unihan.zip") as ucd:
        irg = ucd.read("Unihan_IRGSources.txt").decode()
    scalar = {ref: int(cp, 16) for cp, ref in
              re.findall(r"^U\+([0-9A-F]+)\tkIRG_MSource\t(\S+)$", irg, re.M)}
    ivd = (SOURCES / "IVD_Sequences.txt").read_text(encoding="utf-8")
    sequences = {ref.replace("_", "-"): (int(cp, 16), int(vs, 16))
                 for cp, vs, ref in re.findall(r"^([0-9A-F]+) ([0-9A-F]+); MSARG; (\S+)", ivd, re.M)}
    workbook = openpyxl.load_workbook(SOURCES / "IRGN2430R_AppA_MSCS_Repertoire.xlsx",
                                      read_only=True, data_only=True)
    rows = list(workbook.active.values)[1:]
    workbook.close()
    assert len(rows) == 442
    for row in rows:
        ref, pos, status = row[1], row[4], row[5]
        assigned = [int(token.removeprefix("U+"), 16) for token in pos.split()]
        cp, vs = assigned[0], None
        if status.startswith("I"):
            cp, vs = sequences[ref]
            assert assigned == [cp, vs][:len(assigned)]
        elif status == "V1":
            cp = scalar[ref]  # Appendix A shipped temporary PUA mappings.
        yield "MSCS-2020", ref, "ivs" if vs else "other" if status == "H4" else "han", cp, vs


def main():
    rows = list(entries())
    assert sum(name == "HKSCS-2016" for name, *_ in rows) == 5033
    assert sum(name == "HKSCS-2016" and kind == "han" for name, _, kind, *_ in rows) == 4602
    requested = {cp for _, _, _, cp, _ in rows if is_han(chr(cp))}
    with TemporaryDirectory(prefix="regional-pinyin-") as scratch:
        build({"RequestedUnion": requested}, Path(scratch), include_user_readings=False)
        readings = json.loads((Path(scratch) / "character_readings.json").read_bytes())
    defaults = json.loads(DEFAULT_READINGS_PATH.read_bytes())
    with TTFont(OUTPUT_FONT_PATH) as font:
        shaper = hb.Font(hb.Face(OUTPUT_FONT_PATH.read_bytes()))
        cmap = font.getBestCmap()
        uvs = {(cp, vs): glyph or cmap.get(cp)
               for t in font["cmap"].tables if t.format == 14
               for vs, pairs in t.uvsDict.items() for cp, glyph in pairs}
        stats = {}
        with (GENERATED_DIR / "regional_coverage.tsv").open("w", encoding="utf-8-sig", newline="") as f:
            out = csv.writer(f, delimiter="\t")
            out.writerow(("字集", "来源编号", "类别", "字符", "码位", "选择符", "基本码位有字形",
                          "基本码位有拼音", "精确编码有映射", "成品默认音", "三词典候选音"))
            for name, ref, kind, cp, vs in rows:
                key = f"{cp:05X}"
                direct = cp in cmap
                annotated = direct and key in defaults
                exact = bool(uvs.get((cp, vs))) if vs else direct
                if kind == "combining":
                    buf = hb.Buffer()
                    buf.add_str(chr(cp) + chr(vs)); buf.guess_segment_properties()
                    hb.shape(shaper, buf)
                    exact = all(info.codepoint for info in buf.glyph_infos)
                sound = defaults.get(key, {}).get("pinyin")
                evidence = list(dict.fromkeys(r["pinyin"] for r in readings.get(key, [])))
                group = stats.setdefault(f"{name}/{kind}", Counter())
                group.update({"entries": 1, "base_present": direct, "base_annotated": annotated,
                              "exact_mapping": exact, "missing_base_with_reading": bool(evidence) and not annotated})
                out.writerow((name, ref, kind, chr(cp), f"U+{cp:X}", f"U+{vs:X}" if vs else "",
                              int(direct), int(annotated), int(exact), sound or "", " / ".join(evidence)))
    print(json.dumps(stats, indent=2))
    (GENERATED_DIR / "regional_coverage.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
