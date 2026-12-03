"""Acrofinder — инструмент для поиска акростихов и скрытых шифров в текстах."""

from .io import save_csv
from .scan_directory import scan_directory
from .scanner import find_acrostics, get_sample_text
from .stats import calculate_surprisal  


__version__ = "0.2.0"

__all__ = [
    "find_acrostics",
    "scan_directory",
    "save_csv",
    "get_sample_text",
    "calculate_surprisal",
]



RESULT_FIELDS = (
    "word",
    "surprisal_score",  # <-- ДОБАВИТЬ СЮДА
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