# 港澳字符集核查数据

- **香港 2016 年刊本**：[Hong Kong Supplementary Character Set – 2016](https://www.ccli.gov.hk/doc/e_hkscs_2016.pdf)，第 I 部分类统计及表 1。刊本分为 4,602 个汉字及 431 个符号，四个带组合调号的拉丁字母按四项计。
- **香港政府逐码资料**：[数字政策办公室开放数据目录](https://data.gov.hk/en-data/dataset/hk-dpo-dpo_hp-hong-kong-supplementary-character-set-related-information)。本地 `HKSCS2016.json` 来自 DATA.GOV.HK 历史存档，资源 `https://www.digitalpolicy.gov.hk/open_data/ccli/HKSCS2016.json`，快照 `20251201-1036`。文件以 Unicode 单码位为行；核查程序按 2016 刊本复原范围及 H-8FA8 映射，另计四个组合序列。
- **香港汉字形体交叉核查**：[IRGN2438](https://www.unicode.org/irg/docs/n2438-HSourceIDS.pdf)，表 3 序号 3242 作 U+2F9B2。表 3 为有表意描述序列的字，不作为全部汉字的分母。
- **香港刊本码位交叉核查**：[2018 年 4 月 24 日保存的逐码 JSON](https://github.com/chaklim/hkscs_unicode_converter/blob/6d8ae5e16/hkscs/hkscs2016.json) 有 5,029 个独立码位。按来源编号与政府 2025 年存档对应，差异只有三项后续增字及 H-8FA8 的码位变更；四个组合序列另取刊本。
- **澳门 2020 字表**：[IRGN2430R 正文](https://www.unicode.org/irg/docs/n2430r-MSCS.pdf)及[修订版附录](https://www.unicode.org/irg/docs/n2430r-Appendixes.zip)中的附录 A。汉字、符号、异体字序列逐行保留来源编号。
- **澳门编码查证**：[Unicode 17.0 Unihan](https://www.unicode.org/Public/17.0.0/ucd/Unihan.zip) 的 `kIRG_MSource`，用于将附录 A 中五个临时私用码映射到正式码位；[2020-11-06 IVD](https://www.unicode.org/ivd/data/2020-11-06/IVD_Sequences.txt) 的 MSARG 登记记录，用于逐项还原 79 个变体序列。
