<img src="assets/banner.gif" width="1120" alt="拼音黑体 Pinyin Study Sans。行业的行读 háng，行走的行读 xíng。同一个字的注音随词语切换。">

# 拼音黑体 · Pinyin Study Sans

拼音黑体把带声调的拼音放在汉字上方。像平常一样输入「银行」「行走」「重庆」「重来」，字体通过 OpenType `calt` 规则切换读音。底层文本仍是原样的 Unicode 字符，可以搜索、复制和索引。

**[下载拼音黑体 1.013](https://github.com/fangquinlan/pinyin-study-sans/releases/download/v1.013/PinyinStudySans-1.013.zip)** · [下载读音 TSV](https://github.com/fangquinlan/pinyin-study-sans/releases/download/v1.013/PinyinStudySans-open-readings.zip) · [静态字样](assets/PinyinStudySans-preview.png) · [English](README.en.md)

## 字体

1.013 为 **29,524 个汉字**标注普通话拼音，覆盖简繁体、补充平面上的生僻字和释文字。数字与注音字母也有标注。本版补入 [42 个甲骨文、金文释文字](data/inscription-readings-42.tsv)，包括 `𰉏 zhàn`、`𤔲 sī`、`𤕌 shēn`。字体含 69,770 条词内替换规则，运行时由排版引擎处理。

解压 Release 中的字体包，安装 `PinyinStudySans-Regular.ttf`，在应用中选择 **Pinyin Study Sans**。多音字随词切换需要应用启用 OpenType `calt`（上下文替代）。只显示默认音时，查看应用的 OpenType 设置。上标拼音属于字形轮廓，适合阅读和展示。需要逐字编辑注音时，可用 HTML `<ruby>` 等文本标注方式。

## 给自己的字体加拼音

需要 Python 3.11 或更新版本。下面以仓库里的思源黑体为例，换成自己的底字文件即可。输出字体请使用新的家族名。

```sh
git clone https://github.com/fangquinlan/pinyin-study-sans.git
cd pinyin-study-sans
python -m pip install -r requirements.txt
python tools/convert_font.py build SourceHanSansCN-Regular.otf output/MyPinyin.ttf --family "My Pinyin" --symbols
```

支持带 Unicode 汉字映射的轮廓字体，包括 TTF、OTF 和集合中的单个字面（`--face 0`）。可变字体输出一个静态实例，可用 `--axis wght=500` 指定轴值。汉字缺少公开读音时保留原字形。`--symbols` 额外处理输入字体已有的数字和注音字母。

公开转换器从 Unicode Unihan、CC-CEDICT 和本项目审定音读取数据。它按输入字体实际覆盖生成字形，因此覆盖范围和多音字选择会与 1.013 成品有所不同。样例、纠音 TSV 格式、构建机制与原版复建见[构建指南](docs/build.md)。

```sh
python tools/convert_font.py export-data output/readings
python tools/verify_release.py
```

## 许可

拼音黑体以及所用的底字与注音字体采用 **SIL Open Font License 1.1**。项目代码采用 **MIT**。读音数据保留 Unicode 和 CC-CEDICT 的上游许可，导出的混合数据采用 **CC BY-SA 4.0**，并保留 Unicode 版权声明。详见[数据来源与许可](docs/data.md)和[字体版权](licenses/FONT-NOTICES.md)。
