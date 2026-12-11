from __future__ import annotations

import argparse
import html
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from fontTools.ttLib import TTFont


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
COVERAGE_DIR = DATA_DIR / "coverage"
GENERATED_DIR = DATA_DIR / "generated"
SOURCE_DIR = ROOT / "sources"

ADOBE_FILES = {
    "Adobe-GB1-6": SOURCE_DIR / "AdobeCMap" / "Adobe-GB1-6-cid2code.txt",
    "Adobe-Japan1-7": SOURCE_DIR / "AdobeCMap" / "Adobe-Japan1-7-cid2code.txt",
    "Adobe-KR-9": SOURCE_DIR / "AdobeCMap" / "Adobe-KR-9-cid2code.txt",
    "Adobe-CNS1-7": SOURCE_DIR / "AdobeCMap" / "Adobe-CNS1-7-cid2code.txt",
}

MODERN_PATH = ROOT / "现汉7.txt"
DAZI_PATH = ROOT / "漢語大字典 (2010).txt"
DACI_PATH = ROOT / "汉语大词典.txt"
BASE_FONT_PATH = ROOT / "SourceHanSansCN-Regular.otf"
PLANGOTHIC_PATHS = (
    SOURCE_DIR / "Plangothic" / "PlangothicP1-Regular.ttf",
    SOURCE_DIR / "Plangothic" / "PlangothicP2-Regular.ttf",
)

TAG_RE = re.compile(r"<[^>]+>")
HWG_RE = re.compile(r"<hwg\b[^>]*>(.*?)</hwg>", re.DOTALL)
HW_RE = re.compile(r"<hw\b[^>]*>(.*?)</hw>", re.DOTALL)
PINYIN_RE = re.compile(r"<pinyin\b[^>]*>(.*?)</pinyin>", re.DOTALL)
TOP_RE = re.compile(r"<top\b[^>]*>(.*?)</top>", re.DOTALL)
YIN_RE = re.compile(r"<yin\b[^>]*>(.*?)</yin>", re.DOTALL)
PY_RE = re.compile(r"<py\b[^>]*>(.*?)</py>", re.DOTALL)
HDC_RE = re.compile(r"<hdc\b[^>]*>(.*?)</hdc>")
HM_RE = re.compile(r"<hm\b[^>]*>(.*?)</hm>")
HDC_HW_RE = re.compile(r'<div class="hw">(.*?)</div>')
SIMP_RE = re.compile(r"<simp\b[^>]*>(.*?)</simp>")
PRON_RE = re.compile(r"<pron\b[^>]*>(.*?)</pron>")
ALTERNATE_RE = re.compile(r"<duyin\b[^>]*>(.*?)</duyin>")
PINYIN_LETTERS = str.maketrans("ɑɡ", "ag")
SEPARATORS = set("·.-'’‘/／ \t\r\n,，;；、")
TONE_MARKS = {"\u0304", "\u0301", "\u030c", "\u0300"}


def is_han(character: str) -> bool:
    if len(character) != 1:
        return False
    codepoint = ord(character)
    name = unicodedata.name(character, "")
    return (
        name.startswith("CJK UNIFIED IDEOGRAPH-")
        or name.startswith("CJK COMPATIBILITY IDEOGRAPH-")
        or name.startswith("KANGXI RADICAL ")
        or name.startswith("CJK RADICAL ")
        or codepoint == 0x3007
    )


def clean_markup(value: str) -> str:
    value = re.sub(r"<sup\b[^>]*>.*?</sup>", "", value, flags=re.DOTALL)
    return html.unescape(TAG_RE.sub("", value)).strip()


def pinyin_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFC", html.unescape(value)).lower().translate(PINYIN_LETTERS)
    tokens: list[str] = []
    current: list[str] = []
    for character in normalized:
        name = unicodedata.name(character, "")
        if character.isascii() and character.isalpha() or name.startswith("LATIN "):
            current.append("ü" if character == "v" else character)
        elif unicodedata.combining(character) and current:
            current.append(character)
        elif current:
            tokens.append(unicodedata.normalize("NFC", "".join(current)))
            current.clear()
    if current:
        tokens.append(unicodedata.normalize("NFC", "".join(current)))
    return tokens


def untoned_pinyin(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.lower().replace("v", "ü"))
    result: list[str] = []
    for character in normalized:
        if character == "\u0308":
            if result and result[-1] == "u":
                result[-1] = "v"
            continue
        if character == "\u0302" and result and result[-1] == "e":
            result[-1] = "ê"
            continue
        if character in TONE_MARKS:
            continue
        if unicodedata.combining(character):
            continue
        result.append(character)
    return "".join(result)


def split_readings(value: str, inventory: set[str]) -> list[str]:
    value = re.split(r"[（(]", value, maxsplit=1)[0]
    return [
        token
        for token in pinyin_tokens(value)
        if untoned_pinyin(token) in inventory
    ]


def split_pinyin_variants(value: str) -> list[str]:
    primary = re.split(r"[（(]", value, maxsplit=1)[0]
    return [
        variant.strip()
        for variant in re.split(r"\s*又\s*", primary)
        if variant.strip()
    ]


def annotate_pinyin(value: str) -> tuple[list[str], set[int]]:
    normalized = unicodedata.normalize("NFC", html.unescape(value)).lower()
    letters: list[str] = []
    boundaries: set[int] = set()
    for character in normalized:
        name = unicodedata.name(character, "")
        if character.isascii() and character.isalpha() or name.startswith("LATIN "):
            letters.append("ü" if character == "v" else character)
        elif character in SEPARATORS:
            if letters:
                boundaries.add(len(letters))
        elif unicodedata.combining(character):
            if letters:
                letters[-1] += character
    return letters, boundaries


def parse_word_pinyin(
    word: str,
    raw: str,
    syllables_by_initial: dict[str, list[str]],
    char_readings: dict[int, list[dict[str, str]]],
) -> list[str] | None:
    text_units, boundaries = annotate_pinyin(raw)
    if not text_units:
        return None
    untoned_text = "".join(untoned_pinyin(unit) for unit in text_units)
    score_cache: dict[tuple[int, int], tuple[int, list[str]] | None] = {}

    def search(text_index: int, char_index: int) -> tuple[int, list[str]] | None:
        key = (text_index, char_index)
        if key in score_cache:
            return score_cache[key]
        if char_index == len(word):
            result = (0, []) if text_index == len(text_units) else None
            score_cache[key] = result
            return result
        if text_index >= len(text_units):
            score_cache[key] = None
            return None
        best: tuple[int, list[str]] | None = None
        target_cp = ord(word[char_index])
        target_readings = {
            item["pinyin"] for item in char_readings.get(target_cp, [])
        }
        initial = untoned_text[text_index]
        candidates = syllables_by_initial.get(initial, [])
        if word[char_index] in "儿兒" and initial == "r":
            candidates = ["r", *candidates]
        for base in candidates:
            end = text_index + len(base)
            if end > len(text_units):
                continue
            if untoned_text[text_index:end] != base:
                continue
            candidate = "".join(text_units[text_index:end])
            if any(text_index < boundary < end for boundary in boundaries):
                continue
            suffix = search(end, char_index + 1)
            if suffix is None:
                continue
            reading_match = candidate in target_readings
            boundary_match = end in boundaries
            score = suffix[0] + (100 if reading_match else 0) + (3 if boundary_match else 0)
            if best is None or score > best[0]:
                best = (score, [candidate, *suffix[1]])
        score_cache[key] = best
        return best

    parsed = search(0, 0)
    if parsed:
        return parsed[1]
    return None


def parse_modern_dictionary(
    text: str, traditional_forms=None,
) -> tuple[list[tuple[str, list[str]]], dict[int, list[dict[str, str]]], set[str]]:
    entries: list[tuple[str, list[str]]] = []
    readings: dict[int, list[dict[str, str]]] = defaultdict(list)
    syllable_inventory: set[str] = set()

    for block in text.split("</>"):
        for match in HWG_RE.finditer(block):
            body = match.group(1)
            head_match = HW_RE.search(body)
            if not head_match:
                continue
            full_head = clean_markup(head_match.group(1))
            word = re.split(r"[（(]", full_head, maxsplit=1)[0]
            if not word or not all(is_han(character) for character in word):
                continue
            raw_readings = [
                variant
                for item in PINYIN_RE.findall(body)
                for variant in split_pinyin_variants(clean_markup(item))
            ]
            if not raw_readings:
                continue
            entries.append((word, raw_readings))
            if len(word) == 1:
                for raw in raw_readings:
                    for pinyin in pinyin_tokens(re.split(r"[（(]", raw, maxsplit=1)[0]):
                        base = untoned_pinyin(pinyin)
                        if not base:
                            continue
                        syllable_inventory.add(base)
                        forms = [word]
                        variants = re.search(r"[（(](.*?)[）)]", full_head)
                        if variants:
                            forms.extend(c for c in variants[1].split("、") if is_han(c))
                        if traditional_forms is not None:
                            # Superscript symbols mark variant or restricted forms, e.g.
                            # 廚 vs. the old form 㕑. Only an unmarked spelling transfers.
                            raw_variants = re.search(r"[（(](.*?)[）)]", head_match[1])
                            first = raw_variants[1].split("、")[0] if raw_variants else ""
                            traditional_forms[word, pinyin].add(first if is_han(first) else word)
                        for form in forms:
                            readings[ord(form)].append({"pinyin": pinyin, "source": "xiandai7"})

    return entries, readings, syllable_inventory


def equivalent_headwords(definition: str) -> list[str]:
    """Read the dictionary's opening equivalence statement, excluding quotations."""
    first_sentence = html.unescape(TAG_RE.sub("", definition)).strip().partition("。")[0]
    form = r'“.(?:（.）)?”'
    match = re.fullmatch(
        rf'(?:同(?P<same>{form})|(?P<forms>{form}(?:、{form})*)的(?:类推简化字|简化字|俗字|古字|异体字))',
        first_sentence,
    )
    if not match:
        return []
    # Private-use headwords can be intermediates in the dictionary's own links.
    return [c for c in (match["same"] or match["forms"]) if c not in "“”、（）"]


def parse_dazidian(text: str, equivalents, paired_forms=None, error_forms=None) -> tuple[dict[int, list[dict[str, str]]], set[str]]:
    readings: dict[int, list[dict[str, str]]] = defaultdict(list)
    inventory: set[str] = set()
    for block in text.split("</>"):
        top_match = TOP_RE.search(block)
        if not top_match:
            continue
        head_match = HW_RE.search(top_match.group(1))
        if not head_match:
            continue
        head = clean_markup(head_match.group(1))
        word = head.partition("〔")[0]
        if len(word) != 1:
            continue
        pronunciations = YIN_RE.findall(block)
        if not pronunciations:
            definition = re.match(r"\s*<p>(.*?)</p>", block[top_match.end():], re.DOTALL)
            if definition:
                if error_forms is not None:
                    opening = clean_markup(definition[1].partition("<z>")[0]).partition("。")[0].strip()
                    error = re.fullmatch(r"“(.)(?:（(.)）)?”的讹字", opening)
                    if error:
                        error_forms[word] = tuple(c for c in error.groups() if c)
                targets = equivalent_headwords(definition[1].partition("<z>")[0])
                if targets:
                    equivalents[word].extend(targets)
                    if paired_forms is not None and len(targets) == 2 and "（" in clean_markup(definition[1]).partition("。")[0]:
                        paired_forms[word] = targets
        for yin in pronunciations:
            forms = {word}
            for variant in re.findall(r"〔(.*?)〕", head):
                groups = set(re.findall(r"[㈠-㈩]", variant))
                if not groups or clean_markup(yin)[:1] in groups:
                    forms.update(c for c in variant if is_han(c))
            for raw in PY_RE.findall(yin):
                for pinyin in pinyin_tokens(clean_markup(raw)):
                    base = untoned_pinyin(pinyin)
                    if not base:
                        continue
                    inventory.add(base)
                    for form in forms:
                        readings[ord(form)].append(
                            {"pinyin": pinyin, "source": "hanyu_dazidian"}
                        )
    return readings, inventory


def add_redirect_readings(readings, redirects):
    """A direct headword can restrict a variant to one sense of its redirect target."""
    direct = set(readings)
    for char in redirects:
        if ord(char) in direct:
            continue
        pending = list(redirects[char])
        seen = {char}
        while pending:
            target = pending.pop(0)
            if target in seen:
                continue
            seen.add(target)
            if ord(target) in direct:
                for item in readings[ord(target)]:
                    readings.setdefault(ord(char), []).append({**item, "via": target})
            else:
                pending.extend(redirects.get(target, ()))


def collect_redirects(text):
    redirects = defaultdict(list)
    for char, target in re.findall(r"^(.)\n@@@LINK=(.)$", text, re.MULTILINE):
        redirects[char].append(target)
    return redirects


def parse_dacidian(path, inventory, equivalents):
    readings = defaultdict(list)
    redirects = defaultdict(list)
    words = defaultdict(list)
    skipped_words = 0
    index = build_syllable_index(inventory)
    def valid_reading(token):
        # Toned dialect readings and multisyllabic unit symbols are also explicit
        # Chinese readings. Untoned foreign romanizations are not Mandarin pinyin.
        return (untoned_pinyin(token) in inventory
                or bool(TONE_MARKS.intersection(unicodedata.normalize("NFD", token))))

    with path.open(encoding="utf-8-sig") as source:
        key = ""
        for line in source:
            if "<" not in line:
                value = line.strip()
                if value.startswith("@@@LINK="):
                    target = value.removeprefix("@@@LINK=")
                    if len(key) == len(target) == 1:
                        redirects[key].append(target)
                else:
                    key = value
                continue
            for entry in HDC_RE.findall(line):
                header = HM_RE.search(entry)
                if not header:
                    continue
                hw = HDC_HW_RE.search(header[1])
                if not hw:
                    continue
                word = clean_markup(hw[1])
                if len(word) == 1:
                    definition = re.search(r"<mean>(.*?)</mean>", entry[header.end():])
                    if definition:
                        targets = equivalent_headwords(definition[1])
                        if targets:
                            equivalents[word].extend(targets)
                forms = [word]
                for simp in SIMP_RE.findall(header[1]):
                    forms.extend(clean_markup(simp).split("|"))
                forms = list(dict.fromkeys(f for f in forms if len(f) == len(word)))
                for pron in PRON_RE.findall(header[1]):
                    primary = unicodedata.normalize("NFKC", clean_markup(ALTERNATE_RE.sub("", pron)))
                    alternates = [unicodedata.normalize("NFKC", clean_markup(v)) for v in ALTERNATE_RE.findall(pron)]
                    if len(word) == 1:
                        for value in (primary, *alternates):
                            for token in pinyin_tokens(value):
                                if not valid_reading(token):
                                    continue
                                if (not TONE_MARKS.intersection(unicodedata.normalize("NFD", token))
                                        and re.search(r"韩文|韩用汉字|韩国用字|日本和字|义未详", entry[header.end():header.end()+180])):
                                    continue
                                for form in forms:
                                    readings[ord(form)].append({"pinyin": token, "source": "hanyu_dacidian"})
                        continue
                    if not word or not all(is_han(c) for c in word):
                        continue
                    # Some alternate readings use an em dash for an unchanged syllable.
                    primary_tokens = pinyin_tokens(primary)
                    for value in (part for v in (primary, *alternates) for part in v.split("/")):
                        tokens = pinyin_tokens(value)
                        if "—" in value and len(primary_tokens) == len(word):
                            slots = re.findall(r"[^\W\d_]+|—", re.sub(r"[（()）今读]", "", value))
                            if len(slots) == len(word):
                                tokens = [primary_tokens[i] if s == "—" else s.translate(PINYIN_LETTERS) for i, s in enumerate(slots)]
                        if len(tokens) != len(word) or any(untoned_pinyin(t) not in inventory and t != "r" for t in tokens):
                            tokens = parse_word_pinyin(word, value.translate(PINYIN_LETTERS), index, {}) if "?" not in value else None
                        if not tokens:
                            skipped_words += 1
                            continue
                        for form in forms:
                            if all(is_han(c) for c in form) and tokens not in words[form]:
                                words[form].append(tokens)
    add_redirect_readings(readings, redirects)
    return readings, words, skipped_words, redirects


def build_syllable_index(inventory: set[str]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for syllable in inventory:
        if syllable:
            index[syllable[0]].append(syllable)
    for syllables in index.values():
        syllables.sort(key=lambda value: (-len(value), value))
    return dict(index)


def deduplicate_readings(
    readings: dict[int, list[dict[str, str]]]
) -> dict[int, list[dict[str, str]]]:
    result: dict[int, list[dict[str, str]]] = {}
    for codepoint, items in readings.items():
        seen: set[str] = set()
        unique = []
        for item in items:
            pinyin = unicodedata.normalize("NFC", item["pinyin"].lower())
            key = (pinyin, item["source"])
            if key in seen:
                continue
            seen.add(key)
            unique.append({**item, "pinyin": pinyin})
        result[codepoint] = unique
    return result


def read_cid2code(path: Path) -> set[int]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = next(
        line.split("\t") for line in lines if line and not line.startswith("#")
    )
    unicode_columns = [index for index, name in enumerate(header) if name.endswith("UTF32")]
    result: set[int] = set()
    for line in lines:
        if not line or line.startswith(("#", "CID\t")):
            continue
        fields = line.split("\t")
        for column in unicode_columns:
            for value in fields[column].split(","):
                if value != "*":
                    codepoint = int(value.removesuffix("v"), 16)
                    if codepoint <= 0x10FFFF and is_han(chr(codepoint)):
                        result.add(codepoint)
    return result


def read_character_list(path: Path) -> set[int]:
    result: set[int] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        codepoint_text = line.split("\t", 1)[0].removeprefix("U+")
        codepoint = int(codepoint_text, 16)
        if is_han(chr(codepoint)):
            result.add(codepoint)
    return result


def font_cmap(path: Path) -> set[int]:
    font = TTFont(path, lazy=True)
    return set().union(
        *(table.cmap.keys() for table in font["cmap"].tables if table.isUnicode())
    )


def load_standard_files() -> tuple[set[int], set[int]]:
    ancient_path = COVERAGE_DIR / "ancient_hanzi.tsv"
    general_path = COVERAGE_DIR / "general_standard_hanzi.tsv"
    if not ancient_path.is_file() or not general_path.is_file():
        raise FileNotFoundError(
            "Create data/coverage/ancient_hanzi.tsv and "
            "general_standard_hanzi.tsv with the export-standards command."
        )
    return read_character_list(ancient_path), read_character_list(general_path)


def export_standards(workbook_path: Path) -> None:
    from openpyxl import load_workbook

    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    sheet_names = {
        "ancient_hanzi.tsv": "古籍印刷通用字规范字形表",
        "general_standard_hanzi.tsv": "通用规范汉字表",
    }
    COVERAGE_DIR.mkdir(parents=True, exist_ok=True)
    for filename, sheet_name in sheet_names.items():
        worksheet = workbook[sheet_name]
        rows: list[str] = []
        for row in worksheet.iter_rows(values_only=True):
            if len(row) < 3 or not row[1] or not row[2]:
                continue
            codepoint = int(str(row[1]).replace("U+", ""), 16)
            character = str(row[2]).strip()
            if len(character) == 1 and is_han(character):
                rows.append(f"U+{codepoint:05X}\t{character}")
        (COVERAGE_DIR / filename).write_text(
            "\n".join(rows) + "\n", encoding="utf-8"
        )
        print(f"{filename}: {len(rows)} rows, {len(set(rows))} unique")


def selected_regional_characters():
    selected = {}
    for line in (COVERAGE_DIR / "japan_korea_selections.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            name = line.strip("[]")
            repertoire = read_cid2code(ADOBE_FILES[name])
            continue
        for token in line.split():
            match = re.fullmatch(r"(.)(?:【([^】]+)】)?", token)
            if not match or ord(match[1]) not in repertoire:
                raise ValueError(f"{name}: invalid selection {token}")
            cp, note = ord(match[1]), match[2]
            if note and selected.get(cp) not in (None, note):
                raise ValueError(f"Conflicting pronunciations for {token}")
            selected[cp] = note or selected.get(cp)
    return selected


def collect_coverage() -> dict[str, set[int]]:
    ancient, general = load_standard_files()
    coverage = {
        name: read_cid2code(path)
        for name, path in ADOBE_FILES.items()
    }
    # Section 9.2: the two four-byte ranges extend through U+4DB5 and U+9FEF.
    base_block = set(range(0x3400, 0x4DB6)) | set(range(0x4E00, 0x9FF0))
    double_byte = read_character_list(COVERAGE_DIR / "gb18030_double_byte_extras.tsv")
    coverage["GB18030-L2"] = base_block | double_byte | general
    coverage["AncientBookTable"] = ancient
    coverage["GeneralStandardTable"] = general
    coverage["MSCS-2020-additions"] = read_character_list(COVERAGE_DIR / "mscs_2020_additions.tsv")
    coverage["AdditionalReadings"] = read_character_list(COVERAGE_DIR / "additional_readings.tsv")
    coverage["RequestedUnion"] = set().union(
        *(values for name, values in coverage.items() if name != "RequestedUnion")
    )
    return coverage


def build(coverage=None, generated_dir=GENERATED_DIR, *, include_user_readings=True) -> None:
    generated_dir.mkdir(parents=True, exist_ok=True)
    coverage = collect_coverage() if coverage is None else coverage
    modern_text = MODERN_PATH.read_text(encoding="utf-8")
    dazi_text = DAZI_PATH.read_text(encoding="utf-8")
    traditional_forms = defaultdict(set)
    modern_entries, readings, inventory = parse_modern_dictionary(modern_text, traditional_forms)
    equivalents = defaultdict(list)
    paired_forms = {}
    error_forms = {}
    dazi_readings, dazi_inventory = parse_dazidian(dazi_text, equivalents, paired_forms, error_forms)
    inventory.update(dazi_inventory)
    modern_redirects = collect_redirects(modern_text)
    dazi_redirects = collect_redirects(dazi_text)
    add_redirect_readings(readings, modern_redirects)
    add_redirect_readings(dazi_readings, dazi_redirects)
    daci_readings, daci_words, daci_unaligned, daci_redirects = parse_dacidian(DACI_PATH, inventory, equivalents)
    for source_readings in (dazi_readings, daci_readings):
        for codepoint, items in source_readings.items():
            readings[codepoint].extend(items)
    # A redirect can point to a headword absent from one local dictionary but
    # explicitly pronounced in another. Resolve it against the combined records.
    redirects = defaultdict(list)
    for source_redirects in (modern_redirects, dazi_redirects, daci_redirects):
        for char, targets in source_redirects.items():
            redirects[char].extend(targets)
    add_redirect_readings(readings, redirects)
    readings = deduplicate_readings(readings)
    syllables_by_initial = build_syllable_index(inventory)

    word_readings: dict[str, list[list[str]]] = defaultdict(list)
    unaligned_word_rows = 0
    for word, raw_readings in modern_entries:
        for raw in raw_readings:
            parsed = parse_word_pinyin(word, raw, syllables_by_initial, readings)
            if parsed is None:
                unaligned_word_rows += 1
                continue
            if parsed not in word_readings[word]:
                word_readings[word].append(parsed)

    # Transfer a modern word pronunciation only when each syllable identifies
    # one traditional spelling across the dictionary's senses for that character.
    traditional_words = defaultdict(list)
    for word, variants in word_readings.items():
        if len(word) < 2:
            continue
        for variant in variants:
            options = [traditional_forms.get((c, p), {c}) for c, p in zip(word, variant)]
            if all(len(forms) == 1 for forms in options):
                spelling = "".join(next(iter(forms)) for forms in options)
                if spelling != word and variant not in traditional_words[spelling]:
                    traditional_words[spelling].append(variant)

    # Modern headwords take precedence when the two dictionaries differ over a word.
    # For characters attested only in compounds, use an explicitly aligned syllable.
    direct_heads = set(readings)
    modern_words = set(word_readings) | set(traditional_words)
    for word, variants in traditional_words.items():
        word_readings.setdefault(word, variants)
    for word, variants in daci_words.items():
        word_readings.setdefault(word, variants)
        for i, char in enumerate(word):
            cp = ord(char)
            if cp not in direct_heads:
                for reading in dict.fromkeys(row[i] for row in variants):
                    if reading != "r":
                        readings.setdefault(cp, []).append({"pinyin": reading, "source": "hanyu_dacidian", "word": word})
    for word, _ in modern_entries:
        if len(word) < 2:
            continue
        for cp, i in ((ord(c), i) for i, c in enumerate(word)):
            if cp not in direct_heads:
                for row in word_readings.get(word, ()):
                    if row[i] != "r":
                        readings.setdefault(cp, []).append({"pinyin": row[i], "source": "xiandai7", "word": word})
    # A sense restricted to a named compound can inherit only that syllable.
    for match in re.finditer(r'<top><hw>(.)</hw></top><p>同“([^“”<>]+)”的“<a [^>]+>(.)</a>”。', dazi_text):
        char, word, target = match.groups()
        if ord(char) in readings or word.count(target) != 1:
            continue
        position = word.index(target)
        sounds = {v[position] for v in word_readings.get(word, ())}
        if len(sounds) == 1:
            readings[ord(char)] = [{"pinyin": sounds.pop(), "source": "hanyu_dazidian",
                                    "via": target, "word": word}]
    # Prefer a headword's own pronunciation, including explicit word readings.
    # Only then follow dictionary equivalences across the combined sources.
    for char, targets in equivalents.items():
        redirects[char].extend(targets)
    for char in redirects:
        redirects[char] = list(dict.fromkeys(redirects[char]))
    before_equivalences = set(readings)
    add_redirect_readings(readings, redirects)
    for char, (first, second) in paired_forms.items():
        if ord(char) in before_equivalences:
            continue
        first_sounds = {r["pinyin"] for r in readings.get(ord(first), ())}
        shared = [r for r in readings.get(ord(second), ()) if r["pinyin"] in first_sounds]
        if shared:
            readings[ord(char)] = [{**r, "via": second} for r in shared]
    # Use a dictionary's explicit correction only after ordinary readings and
    # equivalences have been exhausted. Redirects may point to corrected forms.
    while True:
        added = False
        for char, targets in error_forms.items():
            if readings.get(ord(char)):
                continue
            available = [(target, readings[ord(target)]) for target in targets if readings.get(ord(target))]
            if not available:
                continue
            target, candidates = available[-1]
            if len(available) == 2:
                sounds = {r["pinyin"] for r in available[0][1]}
                candidates = [r for r in candidates if r["pinyin"] in sounds]
            if candidates:
                readings[ord(char)] = [{**r, "via": target, "error_for": target} for r in candidates]
                added = True
        if not added:
            break
        add_redirect_readings(readings, redirects)
    readings = deduplicate_readings(readings)
    requested = coverage["RequestedUnion"]
    for cp in requested - readings.keys():
        char = chr(cp)
        if not unicodedata.name(char, "").startswith("CJK COMPATIBILITY IDEOGRAPH-"):
            continue
        canonical = unicodedata.normalize("NFC", char)
        if canonical != char and ord(canonical) in readings:
            readings[cp] = [{**item, "canonical": canonical} for item in readings[ord(canonical)]]
    regional = selected_regional_characters() if include_user_readings else {}
    if include_user_readings:
        for line in (COVERAGE_DIR / "additional_readings.tsv").read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#"):
                code, char, sound = line.split("\t")
                if ord(char) != int(code.removeprefix("U+"), 16):
                    raise ValueError(f"Character/codepoint mismatch: {line}")
                regional[ord(char)] = sound
    for cp, note in regional.items():
        if cp not in requested or not note:
            continue
        if note.startswith("同"):
            target = note[1:]
            readings[cp] = [{**r, "regional_reference": target} for r in readings[ord(target)]]
        else:
            readings[cp] = [{"pinyin": unicodedata.normalize("NFC", note.translate(PINYIN_LETTERS)),
                             "source": "user_supplied"}]
    sourced = requested & set(readings)
    base_map = font_cmap(BASE_FONT_PATH)
    supplement_map = set().union(*(font_cmap(path) for path in PLANGOTHIC_PATHS))
    font_missing = sourced - base_map - supplement_map

    with (generated_dir / "character_readings.json").open(
        "w", encoding="utf-8", newline="\n"
    ) as output:
        json.dump(
            {
                f"{codepoint:05X}": items
                for codepoint, items in sorted(readings.items())
                if codepoint in sourced
            },
            output,
            ensure_ascii=False,
            indent=2,
        )
        output.write("\n")

    with (generated_dir / "word_readings.jsonl").open(
        "w", encoding="utf-8", newline="\n"
    ) as output:
        for word, variants in sorted(word_readings.items()):
            output.write(
                json.dumps({"word": word, "readings": variants,
                            "source": "xiandai7" if word in modern_words else "hanyu_dacidian"}, ensure_ascii=False)
                + "\n"
            )

    report = {
        "coverage_counts": {name: len(chars) for name, chars in coverage.items()},
        "requested_hanzi": len(requested),
        "with_pronunciation": len(sourced),
        "without_pronunciation": len(requested - set(readings)),
        "source_font_cmap_hanzi": len(base_map & requested),
        "supplement_hanzi_needed": len(sourced - base_map),
        "supplement_hanzi_missing": len(font_missing),
        "modern_dictionary_headwords": len(modern_entries),
        "characters_by_dictionary_in_target": {
            source: sum(any(item["source"] == source for item in readings[cp]) for cp in sourced)
            for source in ("xiandai7", "hanyu_dazidian", "hanyu_dacidian")
        },
        "dacidian_word_headwords": len(daci_words),
        "dacidian_unaligned_word_pronunciations": daci_unaligned,
        "parsed_word_readings": sum(len(items) for items in word_readings.values()),
        "unaligned_word_readings": unaligned_word_rows,
        "characters_with_readings": len(sourced),
    }
    (generated_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if font_missing:
        missing_text = "".join(chr(codepoint) for codepoint in sorted(font_missing))
        (generated_dir / "missing_source_glyphs.txt").write_text(
            missing_text + "\n", encoding="utf-8"
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    export_parser = subparsers.add_parser("export-standards")
    export_parser.add_argument("workbook", type=Path)
    subparsers.add_parser("build")
    args = parser.parse_args()

    if args.command == "export-standards":
        export_standards(args.workbook)
    elif args.command == "build":
        build()


if __name__ == "__main__":
    main()
