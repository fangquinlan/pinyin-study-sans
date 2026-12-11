# 构建与验证

## 转换自带字体

```sh
python -m pip install -r requirements.txt
python tools/convert_font.py build MyInputFont.ttf output/MyPinyin.ttf --family "My Pinyin"
```

把 `MyInputFont.ttf` 换成有 Unicode 汉字映射的字体文件。集合字体用 `--face` 选取字面，下标从 0 开始。可变字体默认取各轴默认值。用 `--axis wght=600 --axis wdth=95` 可指定一个静态实例，轴名和值取决于输入。输出固定为 TrueType 轮廓。输入字体的许可须允许修改。输出保留原字体声明和注音轮廓版权，在分发时随附底字所要求的版权和许可文件。

读音可用 `--overrides my-readings.tsv` 覆盖。文件为 UTF-8，字段之间用制表符，句内拼音之间用空格。单字行设置默认音，多字行指定这个词的唯一读法。

```tsv
word	pinyin
行	xíng
银行	yín háng
行走	xíng zǒu
```

### 字形和语境

1. 读取 Unihan `kMandarin` 单字默认音和 CC-CEDICT 词音，按 Unicode 码点与输入字体的 `cmap` 相交。遇到无读音的字，保留输入字形。
2. HarfBuzz 对规范化的带调拼音排版，再从 Axis Study Text 实例提取其轮廓。按底字字宽居中、缩放，按底字轮廓顶端留出间隔。读音相同的字共享注音组件。
3. 默认读音通过 `cmap` 映射到复合字形。若同一词的各记录在某一位置都同意另一读音，则为该位置生成备选字形与 GSUB 上下文替换。长词优先，邻字的读音替换可互相衔接。
4. 调整行高、保存 TrueType，再载入检查写入的注音映射。超大字库若超过 65,535 个 TrueType 字形，可先按目标字集用 `fonttools subset` 裁剪底字。

[数据字段、来源与授权](data.md)中列出了默认读音的优先级。`python tools/convert_font.py export-data output/readings` 可直接导出单字、词语 TSV。

## 原版 1.013 的构建流水线

本项目保留原版解析、字表核查、上下文训练、字体构建和回归检查的 Python 源码。Release 随附的是原始 1.013 字体。精确复建所需的三部词典文本及原工作语料通过本机提供，公开转换器自带独立的开放数据。

| 原版输入 | 路径和格式 |
| --- | --- |
| 《现代汉语词典》第 7 版 | 根目录 `现汉7.txt`，UTF-8 XML 片段，含 `entry`、`hw`、`pinyin`、`ex` 等标签 |
| 《漢語大字典》2010 版 | 根目录 `漢語大字典 (2010).txt`，UTF-8 标记文本，包含字头与读音 |
| 《汉语大词典》 | 根目录 `汉语大词典.txt`，UTF-8 标记文本，包含词头、拼音及转参照标记 |
| 语料 | `--corpus-dir` 指定目录，接受逐文件 UTF-8 文本的 `.zst` 流 |
| 多音字训练与评估 | `sources/CPP/` 和 `sources/g2pL/` 保留上游许可。将 [PolyBench 的 Dataset](https://github.com/Chunhui-Lu/PolyBench/tree/90110d9a0c2f7a8a90bdd0c8d881218de10342be/Dataset) 文件置于 `sources/PolyBench/`，用于去除和评估集相撞的训练句。CVTE 评估的上游见[数据来源](data.md) |

```sh
python -m pip install -r requirements-research.txt
python tools/prepare_data.py build
python tools/count_corpus.py --corpus-dir /path/to/corpus
python tools/build_font.py --corpus-dir /path/to/corpus
python tools/check_reading_contexts.py
python tools/preview_font.py
```

复建会写入 `data/generated/`，并更新 `output/PinyinStudySans-Regular.ttf`，可在独立检出目录中运行。原版依次对齐字词条目、选择单字默认音、学习局部多音字规则、核查语境，再组装思源黑体、遍黑体缺字轮廓与 Axis Study Text 注音。现成字体可用 `python -m fontTools.ttx -t GSUB -t cmap output/PinyinStudySans-Regular.ttf` 检视已编入的 OpenType 规则与字表。

## 核验发布字体与头图

```sh
python tools/verify_release.py
python tools/render_banner.py
```

前者检查发布字形轮廓，覆盖 32 条多音字语境、42 个审定字、95 个数字及注音字母。后者通过 HarfBuzz 和 FreeType 重绘 README 动图及静态首帧。
