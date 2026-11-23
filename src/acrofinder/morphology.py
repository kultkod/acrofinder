"""Морфологический анализ найденных акростихов на русском языке.

Модуль анализирует кандидатов независимо от процесса поиска.

При выборе разбора отдаётся предпочтение именительному падежу (nomn),
если такой разбор существует (в первую очередь среди словарных слов).
Если разбора с именительным падежом нет, используется первый
разбор pymorphy3 — наиболее предпочтительный по оценке анализатора.

Результаты анализа слов кэшируются. Публичные функции возвращают
независимые словари: изменение результата вызывающей стороной не
изменяет содержимое кэша.

Пример:

    from acrofinder.morphology import analyze_candidates

    candidates = [
        {"word": "кот", "words": ("кот",)},
        {"word": "КОТ СПИТ", "words": ("кот", "спит")},
    ]

    analyses = analyze_candidates(candidates)

    for candidate, analysis in zip(candidates, analyses):
        print(candidate["word"], analysis)
"""

from functools import lru_cache
import re

import pymorphy3


# Анализатор работает только с русскими словами.
# Ё допускается отдельно, поскольку она не входит в диапазон А-Я.
_RUSSIAN_WORD_RE = re.compile(r"^[а-яё]+$", re.IGNORECASE)


# Преобразование тегов OpenCorpora в стабильные значения модуля.
#
# Например, VERB и INFN — разные теги pymorphy3, но для интерфейса
# оба относятся к части речи "verb". Различие сохраняется в verb_form.
_PARTS_OF_SPEECH = {
    "NOUN": "noun",
    "ADJF": "adjective",
    "ADJS": "adjective",
    "COMP": "adjective",
    "VERB": "verb",
    "INFN": "verb",
    "PRTF": "participle",
    "PRTS": "participle",
    "GRND": "gerund",
    "NUMR": "numeral",
    "ADVB": "adverb",
    "NPRO": "pronoun",
    "PRED": "predicative",
    "PREP": "preposition",
    "CONJ": "conjunction",
    "PRCL": "particle",
    "INTJ": "interjection",
}


_CASES = {
    "nomn": "nominative",
    "gent": "genitive",
    "datv": "dative",
    "accs": "accusative",
    "ablt": "instrumental",
    "loct": "prepositional",
    # Дополнительные падежные формы OpenCorpora сохраняем отдельно,
    # чтобы не терять информацию при преобразовании.
    "gen1": "genitive_first",
    "gen2": "genitive_second",
    "acc2": "accusative_second",
    "loc1": "locative_first",
    "loc2": "locative_second",
    "voct": "vocative",
}


def _get_analyzer():
    """Возвращает общий экземпляр русского морфологического анализатора."""
    return _create_analyzer()


@lru_cache(maxsize=1)
def _create_analyzer():
    """Создаёт анализатор при первом обращении к модулю."""
    return pymorphy3.MorphAnalyzer(lang="ru")


def _normalize_word(word):
    """Проверяет и нормализует слово для анализа и использования в кэше."""
    if not isinstance(word, str):
        raise TypeError("Слово для морфологического анализа должно быть строкой")

    normalized = word.strip().lower()

    if not normalized:
        raise ValueError("Слово для морфологического анализа не должно быть пустым")

    return normalized


def _verb_form(pos_tag):
    """Возвращает форму глагола для тегов OpenCorpora."""
    if pos_tag == "INFN":
        return "infinitive"

    if pos_tag == "VERB":
        return "finite"

    return None


@lru_cache(maxsize=100_000)
def _analyze_word_cached(normalized_word):
    """Анализирует нормализованное слово и кэширует неизменяемый результат.

    Кортеж возвращается во внутреннем формате. Публичная функция
    преобразует его в новый словарь при каждом вызове.
    """
    if not _RUSSIAN_WORD_RE.fullmatch(normalized_word):
        return (
            "unsupported",
            None,   # normal_form
            None,   # part_of_speech
            None,   # case
            None,   # verb_form
            False,  # is_name
            None,   # is_known
            None,   # raw_tag
            None,   # score
        )

    analyzer = _get_analyzer()
    parses = analyzer.parse(normalized_word)

    if not parses:
        return (
            "no_parse",
            None,
            None,
            None,
            None,
            False,
            None,
            None,
            None,
        )

    # Выбор разбора:
    # Если есть разбор с именительным падежом (nomn), предпочитаем его.
    # Чтобы не брать случайные догадки эвристического анализатора (guesser),
    # при наличии словарных вариантов ищем именительный падеж среди них.
    has_known = any(p.is_known for p in parses)
    search_pool = [p for p in parses if p.is_known] if has_known else parses

    nomn_parse = next((p for p in search_pool if p.tag.case == "nomn"), None)

    # Если именительного падежа нет — берём первый предпочтительный разбор
    parse = nomn_parse if nomn_parse is not None else parses[0]
    tag = parse.tag

    pos_tag = tag.POS
    case_tag = tag.case

    return (
        "ok",
        parse.normal_form,
        _PARTS_OF_SPEECH.get(pos_tag),
        _CASES.get(case_tag, case_tag),
        _verb_form(pos_tag),
        "Name" in tag,
        bool(parse.is_known),
        str(tag),
        float(parse.score),
    )


def analyze_word(word):
    """Анализирует одно слово.

    При наличии разбора в именительном падеже выбирается он. В остальных
    случаях используется первый предпочтительный разбор pymorphy3.
    Для слов, которые не состоят целиком из русских букв, возвращается
    status="unsupported": русский анализатор к ним не применяется.

    Аргументы:
        word:
            Слово для анализа.

    Возвращает:
        dict со следующими полями:

        text:
            Нормализованное слово.

        status:
            "ok" — разбор получен;
            "unsupported" — слово не состоит целиком из русских букв;
            "no_parse" — анализатор не вернул разбор.

        normal_form:
            Начальная форма слова или None.

        part_of_speech:
            Нормализованное обозначение части речи или None.

        case:
            Нормализованное обозначение падежа или None.

        verb_form:
            "infinitive", "finite" или None.

        is_name:
            True, если выбранный разбор содержит тег личного имени Name.
            Фамилии и отчества не включаются автоматически: для них в
            OpenCorpora используются отдельные теги.

        is_known:
            True, если разбор известен анализатору;
            False, если он получен предположительно;
            None, если анализ не выполнен.

        raw_tag:
            Исходный тег pymorphy3 в виде строки.

        score:
            Оценка выбранного разбора, возвращённая pymorphy3.
            Это не вероятность намеренного акростиха.
    """
    normalized_word = _normalize_word(word)

    (
        status,
        normal_form,
        part_of_speech,
        case,
        verb_form,
        is_name,
        is_known,
        raw_tag,
        score,
    ) = _analyze_word_cached(normalized_word)

    return {
        "text": normalized_word,
        "status": status,
        "normal_form": normal_form,
        "part_of_speech": part_of_speech,
        "case": case,
        "verb_form": verb_form,
        "is_name": is_name,
        "is_known": is_known,
        "raw_tag": raw_tag,
        "score": score,
    }


def _candidate_words(candidate):
    """Извлекает отдельные слова из кандидата.

    Основной формат ядра хранит слова в поле "words". Для совместимости
    с одиночными кандидатами без этого поля используется поле "word".

    Строка с пробелами без поля "words" не разбирается автоматически:
    в отображаемой фразе могут находиться пропуски вида "[жэд]".
    """
    if not isinstance(candidate, dict):
        raise TypeError("Кандидат должен быть словарём")

    words = candidate.get("words")

    if words:
        if isinstance(words, str):
            raise TypeError(
                'Поле candidate["words"] должно быть последовательностью слов, '
                "а не строкой"
            )

        return tuple(words)

    word = candidate.get("word")

    if not isinstance(word, str) or not word.strip():
        raise ValueError(
            'У кандидата должно быть непустое поле "word" или поле "words"'
        )

    if re.search(r"\s|[\[\]]", word.strip()):
        raise ValueError(
            'Для анализа фразы необходимо поле candidate["words"] '
            "с отдельными словами"
        )

    return (word,)


def analyze_candidate(candidate):
    """Анализирует все слова одного кандидата.

    Исходный кандидат не изменяется.

    Возвращает:
        dict:

        {
            "words": [
                {
                    "text": "кот",
                    "status": "ok",
                    "normal_form": "кот",
                    "part_of_speech": "noun",
                    "case": "nominative",
                    "verb_form": None,
                    "is_name": False,
                    "is_known": True,
                    "raw_tag": "...",
                    "score": 1.0,
                },
                ...
            ]
        }

    Для фразы каждый элемент списка соответствует одному слову,
    без пропущенных между словами букв.
    """
    return {
        "words": [
            analyze_word(word)
            for word in _candidate_words(candidate)
        ]
    }


def analyze_candidates(candidates):
    """Анализирует последовательность кандидатов.

    Исходные кандидаты не изменяются.

    Порядок результатов соответствует порядку входных кандидатов.
    Повторные слова не анализируются заново благодаря кэшу analyze_word.

    Аргументы:
        candidates:
            Итерируемая последовательность словарей кандидатов.

    Возвращает:
        list[dict]: морфологический анализ каждого кандидата.
    """
    return [
        analyze_candidate(candidate)
        for candidate in candidates
    ]


def clear_morphology_cache():
    """Очищает кэш разборов слов.

    Сам экземпляр анализатора при этом сохраняется.
    """
    _analyze_word_cached.cache_clear()


def morphology_cache_info():
    """Возвращает статистику кэша разборов слов."""
    return _analyze_word_cached.cache_info()