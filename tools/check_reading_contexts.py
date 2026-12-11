"""Compare saved fonts on everyday phrases and on contrasting senses."""

import argparse
from pathlib import Path

from build_font import CHARACTER_READINGS_PATH, DEFAULT_READINGS_PATH, OUTPUT_FONT_PATH, load_json


CASES = """
磁流体[发]电 fa1
女式短[发] fa4
男式短[发] fa4
半自动卷[发]器 fa4
她留着[卷]发 juan3
使出浑身[解]数 xie4
物质的[分]子性质 fen1
沸石[分]子筛 fen1
不法[分]子 fen4
因为西[藏]的湖泊 zang4
《地[藏]经》 zang4
把书[藏]起来 cang2
总能做到[处]变不惊 chu3
物流[行]业 hang2
公开发[行]股票 xing2
纠纷总算[了]结了 liao3
从不[和]稀泥 huo4
宣布了[乐]队的解散 yue4
上海的里[弄] long4
值得一提[的]是 de5
听到[了] le5
连续[的]切分 de5
容易[中]暑 zhong4
这是[的]确的事 di2
三[只]小猫 zhi1
五[只]兔子 zhi1
3[只]兔子 zhi1
每[只]鸟 zhi1
那[只]狗 zhi1
这[只]小猫 zhi1
这[只]能说明 zhi3
这[只]是一种可能 zhi3
"""


def main():
    from evaluate_polyphones import FontReader

    parser = argparse.ArgumentParser()
    parser.add_argument("--font", type=Path, default=OUTPUT_FONT_PATH)
    parser.add_argument("--defaults", type=Path, default=DEFAULT_READINGS_PATH)
    args = parser.parse_args()
    cases = []
    for line in CASES.strip().splitlines():
        marked, gold = line.split()
        cases.append((marked.replace("[", "").replace("]", ""), marked.index("["), gold))
    reader = FontReader(args.font, {int(k, 16): v for k, v in load_json(args.defaults).items()})
    actual = reader.decode(cases, load_json(CHARACTER_READINGS_PATH))
    for (text, _, gold), predicted in zip(cases, actual, strict=True):
        print(text, predicted, gold, "OK" if predicted == gold else "FAIL")
    print(f"{sum(a == gold for (_, _, gold), a in zip(cases, actual))}/{len(cases)}")
    if any(a != gold for (_, _, gold), a in zip(cases, actual)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
