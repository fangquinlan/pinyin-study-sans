"""Pinned benchmark inputs and sentence-level partitions for Mandarin G2P."""

import hashlib
from pathlib import Path
import re
import unicodedata

SOURCES = Path(__file__).resolve().parents[1] / "sources"
REVISIONS = {
    "PolyBench": "Chunhui-Lu/PolyBench@90110d9a0c2f7a8a90bdd0c8d881218de10342be",
    "g2pL": "whzikaros/g2pL@2d8b8ce8a28e4b204811558ab66a056159540abd",
    "CVTE-poly": "NewZsh/polyphone@9fd7524e6a07e94107f681a8ba735f21df79be61",
}


def sentence_key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def bucket(key):
    return int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "big") % 100


def marked_samples(name, split, buckets=None, stats=None):
    folder = SOURCES / name
    with (folder / f"{split}.sent").open(encoding="utf-8-sig") as lines, (
            folder / f"{split}.lb").open(encoding="utf-8-sig") as labels:
        for line, gold in zip(lines, labels, strict=True):
            parts = line.rstrip("\r\n").split("▁")
            text = "".join(parts)
            if buckets is not None and bucket(sentence_key(text)) not in buckets:
                continue
            readings = gold.lower().replace("u:", "v").split()
            if (len(parts) != 2 * len(readings) + 1 or not readings
                    or any(len(c) != 1 for c in parts[1::2])):
                if stats is not None:
                    stats["malformed_lines"] += 1
                continue
            pos = 0
            for i, sound in enumerate(readings):
                pos += len(parts[2*i])
                yield text, pos, sound
                pos += 1


def polybench(name):
    from polyphone_context import numbered
    col = {"Main": 4, "DictWords": 3, "ALLinONE": 1}[name]
    with (SOURCES / "PolyBench" / f"{name}.txt").open(encoding="utf-8-sig") as lines:
        next(lines)
        for line in lines:
            field = line.rstrip("\n").split("\t")[col]
            text = re.sub(r"\{[^{}]+\}", "", field)
            removed = 0
            for match in re.finditer(r"\{([^{}]+)\}", field):
                pos = match.start() - removed - 1
                sound = match[1].lower().replace("ɑ", "a").replace("ɡ", "g")
                yield text, pos, numbered(sound)
                removed += len(match[0])


def evaluation_sets(stats):
    for name in ("Main", "DictWords", "ALLinONE"):
        yield "PolyBench-" + name, polybench(name)
    yield "g2pL-test", marked_samples("g2pL", "test")
    yield "CVTE-poly-holdout", marked_samples("CVTE-poly", "train", range(5), stats)


def training_samples():
    # Keep all newly used supervised sentences disjoint from the benchmarks,
    # even when their punctuation differs. PolyBench is exclusively for evaluation.
    excluded = {sentence_key(t) for name in ("Main", "DictWords", "ALLinONE")
                for t, _, _ in polybench(name)}
    for name in ("CPP", "g2pL"):
        for split in ("dev", "test"):
            excluded.update(sentence_key(t) for t, _, _ in marked_samples(name, split))
    seen = set()
    for text, pos, gold in marked_samples("g2pL", "train"):
        key = sentence_key(text)
        if key in excluded or bucket(key) < 5:
            continue
        identity = text, pos, gold
        if identity not in seen:
            seen.add(identity)
            yield "g2pL", text, pos, gold
