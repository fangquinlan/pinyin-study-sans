# Pinyin Study Sans

![Animated type specimen showing contextual readings of 行, 重, 长 and 乐](assets/banner.gif)

Pinyin Study Sans places tone-marked Mandarin pinyin above Han characters. OpenType contextual alternates choose readings such as **háng** in 银行 and **xíng** in 行走, while the underlying Unicode text stays searchable and copyable. Version 1.013 annotates **29,524 Han characters**, including [42 reviewed characters in oracle-bone and bronze inscription transcriptions](data/inscription-readings-42.tsv).

[Download the font](https://github.com/fangquinlan/pinyin-study-sans/releases/tag/v1.013) · [Full specimen](assets/PinyinStudySans-preview.png) · [简体中文](README.md)

Install `PinyinStudySans-Regular.ttf` and select **Pinyin Study Sans**. Contextual readings use the OpenType `calt` feature. The pinyin is part of the glyph outline, so it does not introduce selectable pronunciation text.

## Annotate your own font

Use Python 3.11 or later. The command below uses the bundled Source Han Sans as an example. Supply your own CJK outline font and a distinct output family name to use a different design.

```sh
python -m pip install -r requirements.txt
python tools/convert_font.py build SourceHanSansCN-Regular.otf output/MyPinyin.ttf --family "My Pinyin"
python tools/convert_font.py export-data output/readings
```

The converter supports static TrueType and CFF outlines, individual TTC/OTC faces via `--face`, and static instances of variable fonts via `--axis TAG=VALUE`. It preserves unannotated Han characters in the input and uses open pronunciation sources, so its coverage and contextual decisions differ from the original 1.013 build. [Build guide](docs/build.md) · [Data and licenses](docs/data.md)

The font is licensed under the SIL Open Font License 1.1. Project code is MIT-licensed. Third-party data and source fonts retain their own notices. [Font notices](licenses/FONT-NOTICES.md)
