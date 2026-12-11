from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import TextIO

import ahocorasick
import zstandard


ROOT = Path(__file__).resolve().parents[1]
GENERATED_DIR = ROOT / "data" / "generated"


def load_word_rows() -> list[dict[str, object]]:
    path = GENERATED_DIR / "word_readings.jsonl"
    rows = []
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            word = row["word"]
            readings = row["readings"]
            if len(word) < 2 or not readings:
                continue
            if any(len(reading) != len(word) for reading in readings):
                continue
            rows.append(row)
    return rows


def load_polyphonic_characters() -> set[int]:
    path = GENERATED_DIR / "character_readings.json"
    readings = json.loads(path.read_text(encoding="utf-8"))
    return {
        int(codepoint, 16)
        for codepoint, items in readings.items()
        if len({item["pinyin"] for item in items}) > 1
    }


def build_automaton(
    rows: list[dict[str, object]], polyphonic_characters: set[int]
) -> tuple[ahocorasick.Automaton, int]:
    automaton = ahocorasick.Automaton()
    maximum_word_length = 0
    for row in rows:
        word = row["word"]
        if not any(ord(character) in polyphonic_characters for character in word):
            continue
        automaton.add_word(word, word)
        maximum_word_length = max(maximum_word_length, len(word))
    automaton.make_automaton()
    return automaton, maximum_word_length


def scan_stream(
    source: TextIO,
    automaton: ahocorasick.Automaton,
    overlap_length: int,
    word_frequencies: Counter[str],
) -> int:
    tail = ""
    character_count = 0
    while chunk := source.read(1 << 20):
        combined = tail + chunk
        prefix_length = len(tail)
        word_frequencies.update(word for end, word in automaton.iter(combined) if end >= prefix_length)
        character_count += len(chunk)
        tail = combined[-overlap_length:] if overlap_length else ""
    return character_count


def count_corpus(corpus_dir: Path, output_path: Path) -> None:
    rows = load_word_rows()
    polyphonic_characters = load_polyphonic_characters()
    # Include alternations explicitly marked in compounds, e.g. a neutral tone.
    attested = defaultdict(set)
    for row in rows:
        for variant in row["readings"]:
            for char, reading in zip(row["word"], variant):
                attested[ord(char)].add(reading)
    polyphonic_characters.update(cp for cp, sounds in attested.items() if len(sounds) > 1)
    automaton, maximum_word_length = build_automaton(rows, polyphonic_characters)
    try:
        from corpus_matcher import CorpusMatcher
    except ImportError:
        matcher = None
    else:
        matcher = CorpusMatcher(automaton.keys())
    overlap_length = max(0, maximum_word_length - 1)
    word_frequencies: Counter[str] = Counter()
    reading_frequencies: dict[int, Counter[str]] = defaultdict(Counter)
    corpus_files = sorted(corpus_dir.glob("*.zst"))
    if not corpus_files:
        raise FileNotFoundError(f"No .zst corpora found in {corpus_dir}")

    for path in corpus_files:
        print(f"Scanning {path.name}", flush=True)
        with path.open("rb") as compressed:
            reader = zstandard.ZstdDecompressor().stream_reader(compressed)
            import io

            with io.TextIOWrapper(reader, encoding="utf-8", errors="ignore") as text:
                if matcher:
                    character_count = matcher.scan(text, word_frequencies)
                else:
                    character_count = scan_stream(text, automaton, overlap_length, word_frequencies)
        print(
            f"  {character_count:,} decoded characters, "
            f"{sum(word_frequencies.values()):,} matched words",
            flush=True,
        )

    for row in rows:
        count = word_frequencies.get(row["word"], 0)
        if not count:
            continue
        for index, char in enumerate(row["word"]):
            sounds = {variant[index] for variant in row["readings"]}
            if ord(char) in polyphonic_characters and len(sounds) == 1:
                reading_frequencies[ord(char)][sounds.pop()] += count

    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "corpus_files": [path.name for path in corpus_files],
        "polyphonic_characters": len(polyphonic_characters),
        "candidate_words": len(automaton),
        "matched_words": len(word_frequencies),
        "word_frequencies": dict(sorted(word_frequencies.items())),
        "character_reading_frequencies": {
            f"{codepoint:05X}": dict(sorted(counts.items()))
            for codepoint, counts in sorted(reading_frequencies.items())
        },
    }
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "candidate_words": payload["candidate_words"],
                "matched_words": payload["matched_words"],
                "polyphonic_characters": payload["polyphonic_characters"],
                "output": str(output_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        required=True,
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=GENERATED_DIR / "corpus_frequencies.json",
    )
    args = parser.parse_args()
    count_corpus(args.corpus_dir, args.output)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(1)
