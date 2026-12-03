"""Модуль поиска акростихов в тексте."""

from dataclasses import dataclass, field
from pathlib import Path
import re

from .stats import score_candidate

# Поддерживаются русские и латинские буквы.
LETTER = r"A-Za-zА-Яа-яЁё"

PATTERNS = {
    "word": rf"\b([{LETTER}])",
    "paragraph": rf"(?:^|(?<=\n))[^{LETTER}\n]*([{LETTER}])",
    "sentence": rf"(?:^|(?<=\n)|(?<=[.!?]))[^{LETTER}\n]*([{LETTER}])",
}

# Пути к встроенным данным пакета
DATA_DIR = Path(__file__).resolve().parent / "data"
DICTS_DIR = DATA_DIR / "dicts"
TEXTS_DIR = DATA_DIR / "texts"

# Кэш встроенных словарей в рантайме
_BUILTIN_DICTS = {}


@dataclass(frozen=True)
class PreparedDictionary:
    """Слова и кэш префиксов для повторного использования при поиске."""

    words: frozenset
    max_word_length: int
    prefix_cache: dict = field(default_factory=dict)


def prepare_dictionary(words):
    """Подготавливает словарь для поиска."""
    prepared_words = frozenset(
        word.strip().lower() for word in words if word.strip()
    )

    return PreparedDictionary(
        words=prepared_words,
        max_word_length=max(
            (len(word) for word in prepared_words),
            default=0,
        ),
    )


def resolve_dictionary(dict_input=None):
    """Приводит входные данные к объекту PreparedDictionary."""
    if isinstance(dict_input, PreparedDictionary) or (
        hasattr(dict_input, "words") and hasattr(dict_input, "max_word_length")
    ):
        return dict_input

    if dict_input is None or dict_input == "ru":
        if "ru" not in _BUILTIN_DICTS:
            _BUILTIN_DICTS["ru"] = _load_dict_file(DICTS_DIR / "words_ru.txt")
        return _BUILTIN_DICTS["ru"]

    if dict_input == "en":
        if "en" not in _BUILTIN_DICTS:
            _BUILTIN_DICTS["en"] = _load_dict_file(DICTS_DIR / "words_en.txt")
        return _BUILTIN_DICTS["en"]

    if isinstance(dict_input, (str, Path)):
        file_path = Path(dict_input)
        if file_path.is_file():
            return _load_dict_file(file_path)
        raise FileNotFoundError(f"Файл словаря не найден: {dict_input}")

    if isinstance(dict_input, (list, tuple, set, frozenset)):
        return prepare_dictionary(dict_input)

    raise ValueError(f"Не удалось распознать словарь: {dict_input}")


def _load_dict_file(path):
    """Загружает файл словаря в PreparedDictionary."""
    if not path.is_file():
        raise FileNotFoundError(f"Файл словаря не найден: {path}")

    with path.open(encoding="utf-8-sig") as f:
        return prepare_dictionary(f)


def get_sample_text(lang="ru"):
    """Возвращает текст встроенного примера ('ru' или 'en')."""
    sample_path = TEXTS_DIR / f"sample_{lang}.txt"
    if not sample_path.is_file():
        raise FileNotFoundError(f"Файл примера не найден: {sample_path}")

    return sample_path.read_text(encoding="utf-8-sig")


def get_prefixes(dictionary, length):
    """Возвращает префиксы заданной длины из кэша или создаёт их."""
    if length < 1:
        raise ValueError("Длина префикса должна быть не меньше 1")

    if length not in dictionary.prefix_cache:
        dictionary.prefix_cache[length] = frozenset(
            word[:length] for word in dictionary.words if len(word) >= length
        )

    return dictionary.prefix_cache[length]


def extract_sequence(text, level="sentence"):
    """Извлекает первые буквы единиц текста и их позиции."""
    if level not in PATTERNS:
        raise ValueError(
            f"Неизвестный уровень: {level}. "
            f"Допустимые уровни: {', '.join(PATTERNS)}"
        )

    letters = []
    positions = []

    for match in re.finditer(PATTERNS[level], text):
        letters.append(match.group(1).lower())
        positions.append(match.start(1))

    return letters, positions


def _validate_search_parameters(
    levels=None,
    min_len=5,
    max_len=None,
    vicinity_size=20,
    words_count=1,
    max_gap=0,
    word_count=None,
    word_start_at_sentence=False,
    word_within_sentence=False,
    sentence_start_at_line=False,
    sentence_within_line=False,
):
    """Проверяет корректность аргументов поиска."""
    if word_count is not None:
        words_count = word_count

    if min_len < 1:
        raise ValueError("min_len должен быть не меньше 1")

    if max_len is not None and max_len < min_len:
        raise ValueError("max_len не может быть меньше min_len")

    if vicinity_size < 0:
        raise ValueError("vicinity_size не может быть отрицательным")

    if words_count < 1:
        raise ValueError("words_count должен быть не меньше 1")

    if max_gap < 0:
        raise ValueError("max_gap не может быть отрицательным")

    if levels:
        for level in levels:
            if level not in PATTERNS:
                raise ValueError(
                    f"Неизвестный уровень: {level}. "
                    f"Допустимые уровни: {', '.join(PATTERNS)}"
                )


def find_candidates_in_sequence(
    letters,
    dictionary,
    min_len=5,
    max_len=None,
    words_count=1,
    max_gap=0,
    word_count=None,
    valid_starts=None,
    unit_ids=None,
):
    """Ищет слова или цепочки слов в последовательности букв с учётом границ."""
    if word_count is not None:
        words_count = word_count

    letters = [letter.lower() for letter in letters]

    search_limit = dictionary.max_word_length
    if max_len is not None:
        search_limit = min(search_limit, max_len)

    if len(letters) < min_len * words_count or search_limit < min_len:
        return []

    prefixes = get_prefixes(dictionary, min_len)

    def find_words_at(pos):
        """Находит все словарные слова, начинающиеся с позиции pos."""
        if pos + min_len > len(letters):
            return
        prefix = "".join(letters[pos:pos + min_len])
        if prefix not in prefixes:
            return

        current = prefix
        end = pos + min_len
        while True:
            if current in dictionary.words:
                yield current, pos, end

            if len(current) >= search_limit or end >= len(letters):
                break

            current += letters[end]
            end += 1

    candidates = []

    def dfs(current_words, current_spans, current_gaps, next_pos, target_unit_id):
        if len(current_words) == words_count:
            candidates.append((
                list(current_words),
                list(current_spans),
                list(current_gaps),
            ))
            return

        remaining = words_count - len(current_words)
        for gap_len in range(max_gap + 1):
            start = next_pos + gap_len
            if start + remaining * min_len > len(letters):
                break

            # Если включено удержание внутри границы, разрыв gap не может перейти границу
            if unit_ids is not None and unit_ids[start] != target_unit_id:
                break

            gap_str = "".join(letters[next_pos:start])
            for word, w_start, w_end in find_words_at(start):
                # Слово не должно вылезать за пределы целевой структурной единицы
                if unit_ids is not None and unit_ids[w_end - 1] != target_unit_id:
                    continue

                dfs(
                    current_words + [word],
                    current_spans + [(w_start, w_end)],
                    current_gaps + [gap_str],
                    w_end,
                    target_unit_id,
                )

    for start_pos in range(len(letters) - words_count * min_len + 1):
        # Ограничение начальной позиции (начало предложения / строки)
        if valid_starts is not None and start_pos not in valid_starts:
            continue

        target_unit_id = unit_ids[start_pos] if unit_ids is not None else None

        for word, w_start, w_end in find_words_at(start_pos):
            # Проверка для первого слова цепочки
            if unit_ids is not None and unit_ids[w_end - 1] != target_unit_id:
                continue

            dfs([word], [(w_start, w_end)], [], w_end, target_unit_id)

    return candidates


def _find_sentence_left_bound(text, pos, sentences_back=1):
    """Ищет начало предложения на sentences_back предложений левее pos."""
    i = pos - 1
    delimiters_seen = 0
    in_delimiter = False

    while i >= 0:
        if text[i] in ".!?\n":
            if not in_delimiter:
                delimiters_seen += 1
                in_delimiter = True
                if delimiters_seen > sentences_back:
                    return i + 1
        else:
            in_delimiter = False
        i -= 1

    return 0


def _find_sentence_right_bound(text, pos, sentences_forward=1):
    """Ищет конец предложения на sentences_forward предложений правее pos."""
    i = pos
    delimiters_seen = 0
    in_delimiter = False

    while i < len(text):
        if text[i] in ".!?\n":
            if not in_delimiter:
                delimiters_seen += 1
                in_delimiter = True
        else:
            if in_delimiter and delimiters_seen > sentences_forward:
                return i
            in_delimiter = False
        i += 1

    return len(text)


def _is_spaced_span(text, positions, span_start, span_end):
    """Проверяет, набрано ли слово в тексте просто вразрядку (т а к о е)."""
    total = span_end - span_start
    if total <= 0:
        return False

    single_letter_tokens = 0
    for i in range(span_start, span_end):
        pos = positions[i]
        match = re.match(rf"[{LETTER}]+", text[pos:])
        if match and len(match.group(0)) == 1:
            single_letter_tokens += 1

    return single_letter_tokens == total


def _format_chain_phrase(words, gaps):
    """Форматирует фразу с указанием возможных пропущенных букв."""
    parts = []
    for i, word in enumerate(words):
        if i > 0 and gaps[i - 1]:
            parts.append(f"[{gaps[i - 1]}]")
        parts.append(word.upper())
    return " ".join(parts)


def add_context_to_candidates(
    candidates, letters, positions, text, level, vicinity_size=20
):
    """Создаёт словари кандидатов с расширенным контекстом и окрестностями."""
    if len(letters) != len(positions):
        raise ValueError("Число букв и число позиций должны совпадать")

    if vicinity_size < 0:
        raise ValueError("vicinity_size не может быть отрицательным")

    results = []

    for words, spans, gaps in candidates:
        first_span = spans[0]
        last_span = spans[-1]

        first_letter_pos = positions[first_span[0]]
        last_letter_pos = (
            positions[last_span[1]]
            if last_span[1] < len(positions)
            else len(text)
        )

        # Отсекаем ложные срабатывания на разрядку пробелами/дефисами
        if level == "word":
            if any(_is_spaced_span(text, positions, s[0], s[1]) for s in spans):
                continue

        if level == "word":
            c_start = _find_sentence_left_bound(text, first_letter_pos, sentences_back=1)
            c_end = _find_sentence_right_bound(text, last_letter_pos, sentences_forward=1)
        elif level == "sentence":
            i = first_letter_pos - 1
            while i >= 0 and text[i] not in ".!?\n":
                i -= 1
            c_start = i + 1
            c_end = last_letter_pos
        elif level == "paragraph":
            i = first_letter_pos - 1
            while i >= 0 and text[i] != "\n":
                i -= 1
            c_start = i + 1
            c_end = last_letter_pos
        else:
            c_start = first_letter_pos
            c_end = last_letter_pos

        context = text[c_start:c_end].strip()
        left_vicinity = "".join(letters[max(0, first_span[0] - vicinity_size):first_span[0]])
        right_vicinity = "".join(letters[last_span[1]:last_span[1] + vicinity_size])

        phrase = _format_chain_phrase(words, gaps) if len(words) > 1 else None
        display_word = phrase if phrase is not None else words[0]

        cand_dict = {
            "word": display_word,
            "level": level,
            "start_pos": first_letter_pos,
            "context": context,
            "left_vicinity": left_vicinity,
            "right_vicinity": right_vicinity,
            "phrase": phrase,
            "source_file": None,
            "words": tuple(words),
            "spans": tuple(spans),
            "gaps": tuple(gaps),
        }
        
        # Рассчитываем информативность (surprisal_score)
        score_candidate(cand_dict)

        results.append(cand_dict)

    return results



def find_acrostics(
    text,
    dictionary=None,
    levels=("sentence",),
    min_len=5,
    max_len=None,
    vicinity_size=20,
    words_count=1,
    max_gap=0,
    word_count=None,
    word_start_at_sentence=False,
    word_within_sentence=False,
    sentence_start_at_line=False,
    sentence_within_line=False,
):
    """Ищет возможные акростихи в тексте на заданных уровнях."""
    if word_count is not None:
        words_count = word_count

    _validate_search_parameters(
        levels=levels,
        min_len=min_len,
        max_len=max_len,
        vicinity_size=vicinity_size,
        words_count=words_count,
        max_gap=max_gap,
        word_start_at_sentence=word_start_at_sentence,
        word_within_sentence=word_within_sentence,
        sentence_start_at_line=sentence_start_at_line,
        sentence_within_line=sentence_within_line,
    )

    prepared_dict = resolve_dictionary(dictionary)
    results = []

    for level in levels:
        letters, positions = extract_sequence(text, level)

        valid_starts = None
        unit_ids = None

        if level == "word" and (word_start_at_sentence or word_within_sentence):
            sent_ids = []
            is_sent_starts = []
            curr_sent_id = 0
            for idx, pos in enumerate(positions):
                if idx == 0:
                    is_start = True
                else:
                    prev_pos = positions[idx - 1]
                    between_text = text[prev_pos:pos]
                    if any(c in ".!?\n" for c in between_text):
                        curr_sent_id += 1
                        is_start = True
                    else:
                        is_start = False
                sent_ids.append(curr_sent_id)
                is_sent_starts.append(is_start)

            if word_start_at_sentence:
                valid_starts = frozenset(i for i, flag in enumerate(is_sent_starts) if flag)
            if word_within_sentence:
                unit_ids = sent_ids

        elif level == "sentence" and (sentence_start_at_line or sentence_within_line):
            line_ids = []
            is_line_starts = []
            curr_line_id = 0
            for idx, pos in enumerate(positions):
                if idx == 0:
                    is_start = True
                else:
                    prev_pos = positions[idx - 1]
                    between_text = text[prev_pos:pos]
                    if "\n" in between_text:
                        curr_line_id += 1
                        is_start = True
                    else:
                        is_start = False
                line_ids.append(curr_line_id)
                is_line_starts.append(is_start)

            if sentence_start_at_line:
                valid_starts = frozenset(i for i, flag in enumerate(is_line_starts) if flag)
            if sentence_within_line:
                unit_ids = line_ids

        raw_candidates = find_candidates_in_sequence(
            letters,
            prepared_dict,
            min_len=min_len,
            max_len=max_len,
            words_count=words_count,
            max_gap=max_gap,
            valid_starts=valid_starts,
            unit_ids=unit_ids,
        )

        candidates = add_context_to_candidates(
            raw_candidates,
            letters,
            positions,
            text,
            level,
            vicinity_size=vicinity_size,
        )

        results.extend(candidates)

    return results