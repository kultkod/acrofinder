"""Поиск акростихов в текстовых файлах директории."""

from pathlib import Path

from tqdm.auto import tqdm

from .scanner import (
    _validate_search_parameters,
    find_acrostics,
    resolve_dictionary,
)


def scan_directory(
    directory,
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
    """Ищет акростихи во всех TXT-файлах директории."""
    if word_count is not None:
        words_count = word_count

    directory = Path(directory)

    if not directory.exists():
        raise FileNotFoundError(f"Директория не найдена: {directory}")

    if not directory.is_dir():
        raise NotADirectoryError(f"Это не директория: {directory}")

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

    prepared_dictionary = resolve_dictionary(dictionary)
    levels = tuple(levels)

    files = sorted(
        path for path in directory.glob("*.txt") if path.is_file()
    )

    results = []

    for text_path in tqdm(files, desc="Обработка файлов", unit="файл"):
        try:
            try:
                text = text_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                text = text_path.read_text(encoding="cp1251")

            candidates = find_acrostics(
                text,
                dictionary=prepared_dictionary,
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

            for candidate in candidates:
                candidate["source_file"] = text_path.name

            results.extend(candidates)

        except Exception as exc:
            raise RuntimeError(
                f"Ошибка при обработке файла: {text_path.name}"
            ) from exc

    return results