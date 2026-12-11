"""Compile readings for missing lexemes and attested, overlapping word boundaries."""

from collections import Counter, defaultdict
from io import TextIOWrapper
from pathlib import Path

import ahocorasick
from g2pM import G2pM
from g2pM.g2pM import BOS_TOKEN, EOS_TOKEN, UNK_TOKEN
import jieba
import numpy as np
from threadpoolctl import threadpool_limits
import zstandard


def predict_words(words, model):
    """Run the published G2pM weights in equal-length batches, retaining confidence."""
    lengths = defaultdict(list)
    for word in sorted(words):
        lengths[len(word)].append(word)
    vocab = model.char2idx
    with threadpool_limits(limits=1, user_api="blas"):
        for group in lengths.values():
            for start in range(0, len(group), 96):
                batch = group[start:start + 96]
                ids = [[vocab[BOS_TOKEN], *(vocab.get(c, vocab[UNK_TOKEN]) for c in word),
                        vocab[EOS_TOKEN]] for word in batch]
                vectors = model.get_embedding(np.array(ids)).transpose(1, 0, 2)
                forward, backward = [], []
                fw = bw = None
                for left, right in zip(vectors, reversed(vectors)):
                    fw = model.fw_lstm_cell(left, fw)
                    bw = model.bw_lstm_cell(right, bw)
                    forward.append(fw[0])
                    backward.append(bw[0])
                hidden = np.concatenate((forward[1:-1], backward[-2:0:-1]), axis=2)
                logits = model.fc_layer(hidden)
                top = logits.argmax(axis=2)
                confidence = 1 / np.exp(logits - logits.max(axis=2, keepdims=True)).sum(axis=2)
                for i, word in enumerate(batch):
                    yield word, [(model.idx2class[k].replace("u:", "v"), p)
                                 for k, p in zip(top[:, i], confidence[:, i])]


def lexical_contexts(rows, inferred_words, allowed, defaults, training_texts, corpus_dir):
    lexicon = {r["word"]: r["readings"] for r in rows}
    base = {chr(cp): data["pinyin"] for cp, data in defaults.items()}
    # Only a fixed dictionary reading can supply the right-hand word of a split.
    fixed = {w: v[0] for w, v in lexicon.items() if len(v) == 1}
    changing_pairs = {w for w, v in fixed.items() if len(w) == 2
                      and any(base.get(c) != p for c, p in zip(w, v))}
    jieba.initialize()
    freq = jieba.dt.FREQ
    model = G2pM()
    candidates = {w for w, f in freq.items() if f >= 3 and 2 <= len(w) <= 7
                  and w not in lexicon and all(c in base for c in w)
                  and any(len(model.cedict.get(c, ())) > 1 for c in w)}

    # Look for overlapping A-B / B-C readings. Compare both tokenizations on
    # the same characters using jieba's unigram probabilities.
    right_words = ahocorasick.Automaton()
    middle = {w[1] for w in changing_pairs}
    for w in fixed:
        if 2 <= len(w) <= 5 and w[0] in middle and freq.get(w, 0) >= 3:
            right_words.add_word(w, w)
    right_words.make_automaton()
    counts = Counter()

    def count(text, overlap=0):
        for end, right in right_words.iter(text):
            start = end - len(right)
            if end >= overlap and start >= 0 and text[start:start + 2] in changing_pairs:
                counts[text[start:end + 1]] += 1

    for text in sorted(training_texts):
        count(text)
    files = sorted(Path(corpus_dir).glob("*.zst"))
    for path in files:
        with path.open("rb") as src, TextIOWrapper(
                zstandard.ZstdDecompressor().stream_reader(src), encoding="utf-8", errors="replace") as stream:
            # Keep enough overlap for a prefix followed by a five-character word.
            tail = ""
            for _ in range(12):
                chunk = stream.read(250_000)
                if not chunk:
                    break
                count(tail + chunk, len(tail))
                tail = (tail + chunk)[-5:]

    split_words = {}
    for w in candidates | {w for w, n in counts.items() if n >= 2}:
        if w in lexicon or w[:2] not in changing_pairs or w[1:] not in fixed:
            continue
        prefix, right = w[0], w[1:]
        if prefix not in base:
            continue
        right_score = freq.get(prefix, 0) * freq.get(right, 0)
        left_score = max(1, freq.get(w[:2], 0)) * max(1, freq.get(w[2:], 0))
        if right_score > 2.5 * left_score:
            split_words[w] = [base[prefix], *fixed[right]]

    additions = []
    splits = inferred = 0
    for w, predictions in predict_words(candidates | split_words.keys(), model):
        if w in split_words:
            sounds = split_words[w]
            # A single polyphonic prefix has no lexical reading of its own here.
            # Require independent model support before using its default.
            if len(model.cedict.get(w[0], ())) > 1 and allowed[w[0]].get(predictions[0][0]) != sounds[0]:
                continue
            if sounds[:2] == fixed[w[:2]] and all(a == base[c] for c, a in zip(w[2:], sounds[2:])):
                continue
            splits += 1
        else:
            if w in inferred_words:
                continue
            # For a missing jieba lexeme, keep dictionary syllables in any
            # established subword. Infer only the remaining polyphonic positions.
            sounds = [base[c] for c in w]
            covered = set()
            for length in range(len(w) - 1, 1, -1):
                for start in range(len(w) - length + 1):
                    positions = range(start, start + length)
                    subword = w[start:start + length]
                    if subword in fixed and not covered.intersection(positions):
                        sounds[start:start + length] = fixed[subword]
                        covered.update(positions)
            changed = False
            for i, (label, probability) in enumerate(predictions):
                if i in covered or probability < .97 or len(model.cedict.get(w[i], ())) < 2:
                    continue
                sound = allowed[w[i]].get(label)
                if sound and sounds[i] != sound:
                    sounds[i] = sound
                    changed = True
            if not changed:
                continue
            inferred += 1
        additions.append({"word": w, "readings": [sounds]})
    return additions, {"attested_boundary_phrases": splits, "model_lexemes": inferred,
                       "sampled_corpus_files": [path.name for path in files]}
