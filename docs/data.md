# 数据来源与授权

[下载已导出的读音数据](https://github.com/fangquinlan/pinyin-study-sans/releases/download/v1.013/PinyinStudySans-open-readings.zip)，或运行 `python tools/convert_font.py export-data output/readings` 重建 UTF-8 TSV。`characters.tsv` 有 44,411 条单字记录，每行含 Unicode 码点、汉字和默认音。`words.tsv` 有 183,616 条词音记录，每行含词语及用空格隔开的逐字拼音。一个词可以占多行以保存不同读法。

默认音优先采用项目审定音，其次采用 Unihan `kMandarin` 的第一个读音。Unihan 缺项时可用 CC-CEDICT 中只有一个读音的单字条目补足。词音从 CC-CEDICT 同时选取繁体和简体写法，保留逐字可对齐的读音，移除释义字段。输出采用 Unicode NFC。

| 数据 | 来源与许可 |
| --- | --- |
| `sources/RegionalRepertoires/Unihan.zip` | [Unicode 17.0 Unihan](https://www.unicode.org/Public/17.0.0/ucd/Unihan.zip)，使用 `kMandarin`，保留 [Unicode License v3](../licenses/Unicode-3.0.txt) |
| `sources/CC-CEDICT/cedict.txt.gz` | [MDBG 发布的 CC-CEDICT](https://www.mdbg.net/chinese/dictionary?page=cc-cedict)，署名 CC-CEDICT contributors，适用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `data/inscription-readings-42.tsv`、项目指定的拼音和参照 | 本项目审定数据，采用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `sources/AdobeCMap/` | [Adobe CMap Resources](https://github.com/adobe-type-tools/cmap-resources) 中的 CID 对照，采用[上游 BSD 许可](../sources/AdobeCMap/LICENSE.md) |
| `data/coverage/` | 构建和审定用码点清单，来源包括 Adobe 字集、《通用规范汉字表》、古籍字表、GB 18030 和澳门补充字符集。港澳来源说明见[区域字集记录](../sources/RegionalRepertoires/SOURCES.md) |
| `sources/CPP/` | [Kakao Brain CPP](https://github.com/kakaobrain/g2pM/tree/170526efad0a3ef9b55a9ad4579f73218f9be06c/data)，Apache 2.0 |
| `sources/g2pL/` | [g2pL](https://github.com/whzikaros/g2pL/tree/2d8b8ce8a28e4b204811558ab66a056159540abd)，Apache 2.0 |

公开转换器导出的混合 TSV 适用 **CC BY-SA 4.0**，再分发时保留 MDBG / CC-CEDICT 贡献者署名、Unicode 版权与许可声明，以及项目审定数据来源。Release 数据包已随附这些文件。

原版研究脚本另使用 [PolyBench](https://github.com/Chunhui-Lu/PolyBench/tree/90110d9a0c2f7a8a90bdd0c8d881218de10342be) 和 [CVTE-poly](https://github.com/NewZsh/polyphone/tree/9fd7524e6a07e94107f681a8ba735f21df79be61) 做语句去重或外部评估，按上游路径自行取得。原版私有输入及由其批量提取的词条表由本地流水线生成。
