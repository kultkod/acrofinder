"""Сохранение результатов поиска."""

import csv
import json
from pathlib import Path


RESULT_FIELDS = (
    "word",
    "phrase",
    "parts",
    "gaps",
    "level",
    "start_pos",
    "context",
    "left_vicinity",
    "right_vicinity",
    "source_file",
)


def save_csv(results, filepath):
    """Сохраняет результаты поиска в CSV.

    Поля parts и gaps сериализуются в JSON, чтобы их можно было
    однозначно восстановить при чтении файла.

    Автоматически создаёт недостающие родительские директории.

    Аргументы:
        results:
            Итерируемая последовательность словарей результатов.

        filepath:
            Путь к создаваемому CSV-файлу.

    Возвращает:
        Path: путь к сохранённому файлу.
    """
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)

    with filepath.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=RESULT_FIELDS,
            extrasaction="ignore",
        )
        writer.writeheader()

        for result in results:
            row = dict(result)

            for field_name in ("parts", "gaps"):
                if field_name in row and row[field_name] is not None:
                    row[field_name] = json.dumps(
                        row[field_name],
                        ensure_ascii=False,
                    )

            writer.writerow(row)

    return filepath