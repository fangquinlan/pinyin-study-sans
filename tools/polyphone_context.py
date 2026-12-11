"""Learn short, font-usable contexts from the training split of kakaobrain/g2pM's CPP."""

from collections import Counter, defaultdict
import gzip
from pathlib import Path
import re
import unicodedata

import ahocorasick
from lexical_context import lexical_contexts
from polyphone_datasets import training_samples
from prepare_data import MODERN_PATH, HW_RE, PINYIN_RE, clean_markup, parse_modern_dictionary

CPP = Path(__file__).resolve().parents[1] / "sources" / "CPP"
CEDICT = CPP.parent / "CC-CEDICT" / "cedict.txt.gz"
TONES = {"\u0304": "1", "\u0301": "2", "\u030c": "3", "\u0300": "4"}


def numbered(sound):
    tone = "5"
    letters = []
    for ch in unicodedata.normalize("NFD", sound):
        if ch in TONES:
            tone = TONES[ch]
        elif ch == "\u0308":
            letters[-1] = "v"
        else:
            letters.append(ch)
    return unicodedata.normalize("NFC", "".join(letters)) + tone


def samples(split):
    with (CPP / f"{split}.sent").open(encoding="utf-8") as sentences, (
        CPP / f"{split}.lb"
    ).open(encoding="utf-8") as labels:
        for line, label in zip(sentences, labels, strict=True):
            left, char, right = line.rstrip("\r\n").split("▁")
            if len(char) != 1:
                raise ValueError(f"Invalid CPP target {char!r}")
            yield left + char + right, len(left), label.strip().replace("u:", "v")


def conflicting_pairs(rows, defaults):
    """Identify citation readings that usually mislabel an adjacent pair in prose."""
    candidates = {}
    for row in rows:
        word = row["word"]
        if row.get("source") != "hanyu_dacidian" or len(word) != 2:
            continue
        for pos, ch in enumerate(word):
            if ord(ch) not in defaults:
                continue
            sounds = {numbered(v[pos]) for v in row["readings"]}
            fallback = numbered(defaults[ord(ch)]["pinyin"])
            if len(sounds) == 1 and fallback not in sounds:
                candidates[word, pos] = (sounds.pop(), fallback)
    votes = defaultdict(Counter)
    seen = set()
    def observe(text, pos, label):
        if (text, pos) in seen:
            return
        seen.add((text, pos))
        for offset in (0, 1):
            start = pos-offset
            key = (text[start:start+2], offset)
            if start >= 0 and key in candidates:
                votes[key][label] += 1
    for text, pos, label in samples("train"):
        observe(text, pos, label)
    for _, text, pos, label in training_samples():
        observe(text, pos, label)
    return {word for (word, pos), counts in votes.items()
            if counts[candidates[word, pos][1]] >= 3
            and counts[candidates[word, pos][1]] >= 3 * max(1, counts[candidates[word, pos][0]])}


def cedict_phrases(allowed, existing):
    """Keep whole-word readings only when every syllable has local dictionary evidence."""
    words = defaultdict(set)
    with gzip.open(CEDICT, "rt", encoding="utf-8") as source:
        for line in source:
            if line.startswith("#"):
                continue
            entry = re.match(r"(\S+) (\S+) \[([^\]]+)\]", line)
            if not entry:
                raise ValueError(f"Malformed CC-CEDICT entry: {line[:80]}")
            traditional, simplified, pinyin = entry.groups()
            labels = pinyin.lower().replace("u:", "v").split()
            for word in {traditional, simplified}:
                if word in existing or len(word) < 2 or len(word) != len(labels):
                    continue
                sounds = tuple(allowed.get(ch, {}).get(label) for ch, label in zip(word, labels))
                if all(sounds):
                    words[word].add(sounds)
    return [{"word": word, "readings": [list(v) for v in sorted(variants)]}
            for word, variants in sorted(words.items())]


def reconcile_modern_words(rows, char_readings):
    """Require a local modern subword or multiple independently spelt compounds."""
    allowed = {chr(int(cp, 16)): {numbered(r["pinyin"]): r["pinyin"] for r in entries}
               for cp, entries in char_readings.items()}
    modern = {r["word"]: r["readings"] for r in rows if r["source"] == "xiandai7"}
    cedict = {r["word"]: r["readings"] for r in cedict_phrases(allowed, {})}
    support = Counter()
    for w, versions in cedict.items():
        if len(w) < 3 or len(versions) != 1:
            continue
        # Productive names often take multi-character suffixes (e.g. 菩萨).
        for length in range(2, len(w)):
            for sub, offset in ((w[:length], 0), (w[-length:], len(w)-length)):
                support[sub, tuple(versions[0][offset:offset+length])] += 1
    confirmed = {}
    for r in rows:
        w = r["word"]
        if r["source"] != "hanyu_dacidian" or len(cedict.get(w, ())) != 1:
            continue
        sounds = cedict[w][0]
        modern_subword = any(modern.get(w[a:b]) == [sounds[a:b]] and
                              any(v[a:b] != sounds[a:b] for v in r["readings"])
                              for a in range(len(w)) for b in range(a+2, len(w)+1)
                              if b-a < len(w))
        if modern_subword or support[w, tuple(sounds)] >= 2:
            confirmed[w] = sounds
            if sounds not in r["readings"]:
                r["readings"] = [*r["readings"], sounds]
    return confirmed


def example_predictions(text, allowed, lexicon):
    evidence = defaultdict(lambda: defaultdict(set))
    for match in re.finditer(r"<entry\b[^>]*>(.*?)</entry>", text, re.S):
        entry = match[1]
        head, pinyin = HW_RE.search(entry), PINYIN_RE.search(entry)
        if not head or not pinyin:
            continue
        word = re.split(r"[（(]", clean_markup(head[1]))[0]
        if len(word) == 1 and word in allowed:
            reading = clean_markup(pinyin[1]).strip().lower()
            if reading not in allowed[word].values():
                continue
            sounds = [reading]
        elif word in lexicon and len(lexicon[word]) == 1:
            sounds = lexicon[word][0]
        else:
            continue
        for block in re.findall(r"<ex>(.*?)</ex>", entry, re.S):
            for segment in re.split(r"[｜|，。！？；、]", clean_markup(block)):
                if segment.count("～") != 1:
                    continue
                start = segment.index("～")
                phrase = segment.replace("～", word)
                if not 2 <= len(phrase) <= 8 or any(c not in allowed for c in phrase):
                    continue
                for j, sound in enumerate(sounds, start):
                    evidence[phrase][j].add(sound)
    return {phrase: {j: next(iter(s)) for j, s in positions.items() if len(s) == 1}
            for phrase, positions in evidence.items()}


def learn_contexts(rows, defaults, char_readings, isolated_words=(), *, corpus_dir):
    allowed = {
        chr(int(cp, 16)): {numbered(r["pinyin"]): r["pinyin"] for r in entries}
        for cp, entries in char_readings.items()
    }
    lexicon = {}
    matcher = ahocorasick.Automaton()
    for row in rows:
        word = row["word"]
        if len(word) < 2 or any(ch not in allowed for ch in word):
            continue
        matcher.add_word(word, len(word))
        lexicon[word] = row["readings"]
        for variant in row["readings"]:
            for ch, sound in zip(word, variant, strict=True):
                allowed[ch].setdefault(numbered(sound), sound)
    extra = cedict_phrases(allowed, lexicon.keys() | set(isolated_words))
    for row in extra:
        word = row["word"]
        matcher.add_word(word, len(word))
        lexicon[word] = row["readings"]
    matcher.make_automaton()

    unmatched = defaultdict(list)
    neighbours = defaultdict(Counter)
    contexts = defaultdict(Counter)
    seen = set()
    for text, pos, label in samples("train"):
        ch = text[pos]
        if (text, pos) in seen or ch not in allowed:
            continue
        seen.add((text, pos))
        if not any(end - size < pos <= end for end, size in matcher.iter(text)):
            pairs = tuple((side, text[j]) for side, j in ((-1, pos - 1), (1, pos + 1))
                          if 0 <= j < len(text) and text[j] in allowed)
            unmatched[ch].append((label, pairs))
            neighbours[ch, label].update(pairs)
        for start in range(max(0, pos - 3), pos + 1):
            for end in range(max(start + 2, pos + 1), min(len(text), start + 4) + 1):
                word = text[start:end]
                if all(c in allowed for c in word):
                    contexts[word, pos - start][label] += 1

    changed_defaults = 0
    for ch, observations in unmatched.items():
        # A repeatedly sampled name (e.g. 朝鲜) is evidence for the pair.
        # Give it one vote, rather than dozens, when estimating the bare character.
        totals = Counter(label for label, _ in observations)
        counts = Counter()
        seen_pairs = set()
        for label, pairs in observations:
            local = neighbours[ch, label]
            dominant = max(pairs, key=local.get, default=None)
            if dominant and local[dominant] >= max(3, .2 * totals[label]):
                if (label, dominant) in seen_pairs:
                    continue
                seen_pairs.add((label, dominant))
            counts[label] += 1
        label, count = counts.most_common(1)[0]
        reading = allowed[ch].get(label)
        choice = defaults[ord(ch)]
        if reading and reading != choice["pinyin"] and count >= 12 and count / counts.total() >= .72:
            defaults[ord(ch)] = {
                "pinyin": reading, "reason": "cpp_unmatched_context_majority",
                "training_counts": dict(counts), "previous_choice": choice,
            }
            changed_defaults += 1

    predictions = defaultdict(dict)
    for (word, offset), counts in contexts.items():
        label, count = counts.most_common(1)[0]
        reading = allowed[word[offset]].get(label)
        if reading and count >= (3 if len(word) == 2 else 2) and count / counts.total() >= .95:
            predictions[word][offset] = reading

    # These corpora deliberately oversample certain characters and readings.
    # Learn only local contexts from them, keeping the existing bare-character priors.
    external = defaultdict(Counter)
    training_counts = Counter()
    for source, text, pos, label in training_samples():
        if label not in allowed.get(text[pos], {}) or (text, pos) in seen:
            continue
        training_counts[source] += 1
        for start in range(max(0, pos - 3), pos + 1):
            for end in range(max(pos + 1, start + 2), min(len(text), start + 4) + 1):
                word = text[start:end]
                if all(c in allowed for c in word):
                    external[word, pos-start][label] += 1
    external_supported = set()
    for (word, offset), votes in external.items():
        label, count = votes.most_common(1)[0]
        existing = predictions.get(word, {}).get(offset)
        sound = allowed[word[offset]][label]
        if (count >= (8 if len(word) == 2 else 4) and count / votes.total() >= .97
                and existing in (None, sound)):
            predictions[word][offset] = sound
            if len(word) >= 3 and count >= 6 and len(votes) == 1:
                external_supported.add((word, offset, sound))
    del external
    modern = MODERN_PATH.read_text(encoding="utf-8")
    examples = example_predictions(modern, allowed, lexicon)
    for word, positions in examples.items():
        predictions[word].update(positions)
    added = []
    replacements = {}
    for word, predicted in sorted(predictions.items(), key=lambda item: (len(item[0]), item[0])):
        if word in isolated_words:
            continue
        if word in lexicon:
            variants = lexicon[word]
            matching = [v for v in variants if all(v[i] == sound for i, sound in predicted.items())]
            if matching and len(matching) < len(variants):
                replacements[word] = matching
            continue

        # Keep the readings of embedded dictionary words, even when a training
        # fragment also happens to span a neighbouring word boundary.
        sounds = [defaults[ord(c)]["pinyin"] for c in word]
        protected = set()
        for end, size in sorted(matcher.iter(word), key=lambda m: -m[1]):
            start = end + 1 - size
            variants = lexicon[word[start:end + 1]]
            for j, choices in enumerate(zip(*variants)):
                pos = start + j
                if pos not in protected and len(set(choices)) == 1:
                    protected.add(pos)
                    sounds[pos] = choices[0]
        # Repeated whole-sentence evidence can distinguish a true boundary
        # from an accidental word inside a longer sequence.
        train_supported = {i for i, sound in predicted.items() if len(word) >= 3
                           and (votes := contexts.get((word, i)))
                           and votes[numbered(sound)] >= 3 and len(votes) == 1}
        train_supported.update(i for i, sound in predicted.items() if (word, i, sound) in external_supported)
        if not any((i not in protected or i in train_supported) and sounds[i] != sound
                   for i, sound in predicted.items()):
            continue
        for i, sound in predicted.items():
            if i not in protected or i in train_supported:
                sounds[i] = sound
        added.append({"word": word, "readings": [sounds]})
    # Use the same reading-specific traditional spellings as the dictionary build.
    forms = defaultdict(set)
    parse_modern_dictionary(modern, forms)
    revised = [
        {"word": row["word"], "readings": replacements[row["word"]]}
        if row["word"] in replacements else row for row in rows + extra
    ]
    lexical, lexical_report = lexical_contexts(
        revised, {r["word"] for r in added}, allowed, defaults, {text for text, _ in seen}, corpus_dir)
    # A learned context labels one position. Prefer the reconstructed complete
    # phrase when corpus segmentation also identifies the adjacent lexical word.
    lexical_words = {r["word"] for r in lexical}
    added = [r for r in added if r["word"] not in lexical_words]
    added.extend(lexical)
    transferred = defaultdict(list)
    for word, variants in list(replacements.items()) + [(r["word"], r["readings"]) for r in added]:
        for variant in variants:
            options = [forms.get((c, p), {c}) for c, p in zip(word, variant, strict=True)]
            if not all(len(group) == 1 for group in options):
                continue
            spelling = "".join(next(iter(group)) for group in options)
            if spelling != word and all(p in allowed.get(c, {}).values() for c, p in zip(spelling, variant)):
                if variant not in transferred[spelling]:
                    transferred[spelling].append(variant)
    added_words = {row["word"] for row in added}
    traditional_changes = 0
    for word, variants in transferred.items():
        if word in lexicon:
            if word in replacements:
                continue
            matching = [v for v in lexicon[word] if v in variants]
            if matching and len(matching) < len(lexicon[word]):
                replacements[word] = matching
                traditional_changes += 1
        elif word not in added_words:
            added.append({"word": word, "readings": variants})
            traditional_changes += 1
    revised = [
        {"word": row["word"], "readings": replacements[row["word"]]}
        if row["word"] in replacements else row for row in rows + extra
    ]
    return [row for row in revised + added if row["word"] not in isolated_words], {
        "training_split": "CPP/train", "unique_training_targets": len(seen),
        "fallback_defaults_changed": changed_defaults, "ambiguities_resolved": len(replacements),
        "new_contexts": len(added), "traditional_contexts_transferred": traditional_changes,
        "supplemental_dictionary_phrases": len(extra),
        "modern_dictionary_examples_examined": len(examples),
        "additional_supervised_targets": dict(training_counts),
        **lexical_report,
    }
