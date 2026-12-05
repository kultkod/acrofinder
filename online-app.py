"""Онлайн-демонстрация Acrofinder для поиска акростихов и скрытых шифров."""

import base64
import csv
import html
from html.parser import HTMLParser
import io
import ipaddress
from pathlib import Path
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import streamlit as st
import streamlit.components.v1 as components

# Гарантируем первоочередной импорт из локальной папки src/
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from acrofinder import (
    find_acrostics,
)
from acrofinder.morphology import (
    analyze_candidates,
)
from acrofinder.scanner import (
    DICTS_DIR,
    TEXTS_DIR,
    extract_sequence,
    prepare_dictionary,
    resolve_dictionary,
)
from acrofinder.stats import (
    calculate_surprisal,
)


# Синхронизация client_id из localStorage
components.html(
    """
    <script>
    (function() {
        try {
            const p = window.parent;
            let cid = p.localStorage.getItem('acro_client_id');
            if (!cid) {
                cid = 'c_' + Math.random().toString(36).substring(2, 11) + Date.now().toString(36);
                p.localStorage.setItem('acro_client_id', cid);
            }
            const url = new URL(p.location.href);
            if (url.searchParams.get('cid') !== cid) {
                url.searchParams.set('cid', cid);
                p.history.replaceState({}, '', url.href);
                // Если Streamlit еще не знает наш cid, передаем через перезагрузку с параметром
                p.location.replace(url.href);
            }
        } catch(e) {}
    })();
    </script>
    """,
    height=0,
    width=0,
)

# -----------------------------------------------------------------------------
# 1. КОНФИГУРАЦИЯ СТРАНИЦЫ И СТИЛИ
# -----------------------------------------------------------------------------
st.set_page_config(
    page_title="Acrofinder Online Demo",
    page_icon="🔎",
    layout="centered",
)

st.markdown(
    """
    <style>
        div[data-testid="stAppViewBlockContainer"] {
            max-width: 1040px !important;
            padding-top: 1.5rem !important;
            padding-bottom: 4rem !important;
            margin: 0 auto !important;
        }
        .stButton button {
            border-radius: 6px;
        }
        mark {
            border-radius: 3px;
        }
        h1 a, h2 a, h3 a, h4 a, h5 a, h6 a {
            display: none !important;
        }
        div[data-testid="stCheckbox"] label {
            white-space: normal !important;
            overflow: visible !important;
            text-overflow: unset !important;
        }
        div[data-testid="stCheckbox"] label p {
            white-space: normal !important;
            overflow: visible !important;
            text-overflow: unset !important;
            line-height: 1.4 !important;
        }
        [data-testid="stTooltipHoverTarget"], [data-testid="stTooltipIcon"] {
            cursor: pointer !important;
            touch-action: manipulation !important;
            -webkit-tap-highlight-color: rgba(0,0,0,0.1);
        }
        /* 1. Скрытие морфологии и дискеты CSV на мобильных экранах */
        @media (max-width: 768px) {
            .acro-csv-desktop {
                display: none !important;
            }
            div[data-testid="stElementContainer"]:has(#acro-morph-marker) + div[data-testid="stExpander"],
            div[data-testid="stElementContainer"]:has(#acro-morph-marker) {
                display: none !important;
            }
        }

        /* Компактная панель навигации по находкам */
        .st-key-acro_nav [data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            gap: 4px !important;
        }

        /* Переопределяем мобильное растягивание колонок Streamlit */
        .st-key-acro_nav [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 0 !important;
            width: 0 !important;
            min-width: 0 !important;
        }

        /* Кнопка занимает только ширину своей колонки */
        .st-key-acro_nav [data-testid="stButton"],
        .st-key-acro_nav [data-testid="stButton"] button {
            width: 100% !important;
            min-width: 0 !important;
        }

        .st-key-acro_nav [data-testid="stButton"] button {
            padding-left: 2px !important;
            padding-right: 2px !important;
        }

        @media (max-width: 768px) {
            .st-key-acro_morph {
                display: none !important;
            }
        }

        /* Социальная панель: единый ряд строго по центру */
        .st-key-acro_social {
            margin-top: 2px !important;
            margin-bottom: 14px !important;
        }

        .st-key-acro_social [data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            justify-content: flex-start !important;
            align-items: center !important;
            gap: 12px !important;
        }

        .st-key-acro_social [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 0 0 auto !important;
            width: max-content !important;
            min-width: 0 !important;
            display: flex !important;
            align-items: center !important;
        }

        /* Убираем скрытые отступы Streamlit у контейнеров внутри колонок */
        .st-key-acro_social [data-testid="stElementContainer"],
        .st-key-acro_social [data-testid="stMarkdownContainer"],
        .st-key-acro_social [data-testid="stMarkdownContainer"] p {
            margin: 0 !important;
            padding: 0 !important;
            display: flex !important;
            align-items: center !important;
            line-height: 1 !important;
        }

        /* Кнопки и текст счетчиков: абсолютно одинаковая высота и выравнивание */
        .st-key-acro_social button,
        .st-key-acro_social .acro-social-stats {
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            height: 32px !important;
            min-height: 32px !important;
            margin: 0 !important;
            box-sizing: border-box !important;
            font-size: 14px !important;
            line-height: 1 !important;
            color: inherit !important;
            white-space: nowrap !important;
        }

        /* Оформление кнопок (без рамок и фона) */
        .st-key-acro_social button {
            width: auto !important;
            min-width: 0 !important;
            padding: 0 6px !important;
            border: none !important;
            background: transparent !important;
            box-shadow: none !important;
            cursor: pointer !important;
            border-radius: 4px !important;
            opacity: 0.85 !important;
            transition: opacity 0.15s ease, background 0.15s ease !important;
        }

        .st-key-acro_social button:hover,
        .st-key-acro_social button:focus {
            opacity: 1 !important;
            background: rgba(128, 128, 128, 0.15) !important;
            border: none !important;
            outline: none !important;
            box-shadow: none !important;
        }

        /* Текстовые счетчики: зазор между просмотрами и поисками */
        .acro-social-stats {
            gap: 12px !important;
            opacity: 0.85 !important;
            user-select: none !important;
        }

        .acro-social-stats span {
            display: inline-flex !important;
            align-items: center !important;
            gap: 4px !important;
        }

        @media (max-width: 768px) {
            .st-key-acro_social [data-testid="stHorizontalBlock"] {
                gap: 8px !important;
            }
            .acro-social-stats {
                gap: 8px !important;
            }
        }

    </style>
    """,
    unsafe_allow_html=True,
)

# -----------------------------------------------------------------------------
# 2. КОНСТАНТЫ И ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# -----------------------------------------------------------------------------
LEVEL_NAMES = {
    "word": "Word",
    "sentence": "Sentence",
    "paragraph": "Paragraph",
}

STATUS_NEW = "Не оценён"
STATUS_FAVORITE = "Избранное"
STATUS_HIDDEN = "Скрыт"

VICINITY_SIZE = 20

# Ограничения на объём данных в онлайн-демо
MAX_FILE_SIZE_MB = 1.5
MAX_FILE_SIZE_BYTES = int(MAX_FILE_SIZE_MB * 1024 * 1024)
MAX_TEXT_AREA_CHARS = 700_000  # До 700 тыс. знаков прямого ввода
MAX_CORPUS_FILES = 5          # До 5 файлов в корпусе
MAX_URL_COUNT = 10
MAX_CUSTOM_WORDS = 100        # До 100 пользовательских слов

AUTHOR_EMAIL = "evgeniy.dunenkov@gmail.com"
AUTHOR_TG_USER = "chbchk"  

POS_DISPLAY_MAP = {
    "noun": "сущ.",
    "adjective": "прил.",
    "verb": "глагол",
    "participle": "прич.",
    "gerund": "дееприч.",
    "numeral": "числ.",
    "adverb": "нареч.",
    "pronoun": "местоим.",
    "predicative": "предикатив",
    "preposition": "предлог",
    "conjunction": "союз",
    "particle": "частица",
    "interjection": "межд.",
}

CASE_DISPLAY_MAP = {
    "nominative": "им.",
    "genitive": "род.",
    "genitive_first": "род.",
    "genitive_second": "род.",
    "dative": "дат.",
    "accusative": "вин.",
    "accusative_second": "вин.",
    "instrumental": "твор.",
    "prepositional": "предл.",
    "locative_first": "предл.",
    "locative_second": "предл.",
    "vocative": "зват.",
}

VERB_FORM_DISPLAY_MAP = {
    "infinitive": "инфинитив",
    "finite": "личная форма",
}

CSV_FIELDS = [
    "word",
    "surprisal_score",
    "level",
    "start_pos",
    "context",
    "left_vicinity",
    "right_vicinity",
    "phrase",
    "source_file",
    "status",
]


class TextExtractingParser(HTMLParser):
    """Парсер HTML, извлекающий читаемый текст с сохранением переносов строк."""

    IGNORE_TAGS = {"script", "style", "noscript", "header", "footer", "nav", "svg"}
    BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "hr"}

    def __init__(self):
        super().__init__()
        self.ignore_depth = 0
        self.pieces = []

    def handle_starttag(self, tag, attrs):
        tag_lower = tag.lower()
        if tag_lower in self.IGNORE_TAGS:
            self.ignore_depth += 1
        elif tag_lower in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        if tag_lower in self.IGNORE_TAGS:
            self.ignore_depth = max(0, self.ignore_depth - 1)
        elif tag_lower in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_data(self, data):
        if self.ignore_depth == 0:
            self.pieces.append(data)

    def get_text(self) -> str:
        raw_text = "".join(self.pieces)
        lines = [line.strip() for line in raw_text.splitlines()]
        cleaned = []
        consecutive_empty = 0
        for line in lines:
            if line:
                cleaned.append(line)
                consecutive_empty = 0
            else:
                if consecutive_empty < 2:
                    cleaned.append("")
                consecutive_empty += 1
        return "\n".join(cleaned).strip()


def validate_public_url(url: str):
    """Проверяет URL на отсутствие SSRF-атак на локальные и приватные подсети."""
    parsed = urllib.parse.urlparse(url)
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Некорректный адрес ссылки.")
    try:
        ip_list = socket.getaddrinfo(hostname, None)
        for item in ip_list:
            ip_str = item[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
                raise ValueError("Доступ к локальным и приватным адресам заблокирован в целях безопасности.")
    except socket.gaierror:
        raise ValueError(f"Не удалось разрешить адрес сервера: {hostname}")


def fetch_text_from_url(url: str, timeout: int = 10, max_bytes: int = MAX_FILE_SIZE_BYTES) -> str:
    """Загружает страницу по URL и извлекает очищенный текст с защитой от SSRF."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    validate_public_url(url)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36 Acrofinder/1.0"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru,en;q=0.9",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                raise ValueError(
                    f"Размер страницы ({int(content_length) / (1024 * 1024):.1f} МБ) превышает лимит {MAX_FILE_SIZE_MB} МБ."
                )
            content_type = response.headers.get_content_charset()
            raw_bytes = response.read(max_bytes + 1)
            if len(raw_bytes) > max_bytes:
                raise ValueError(f"Размер скачанного содержимого превысил допустимый лимит {MAX_FILE_SIZE_MB} МБ.")
    except urllib.error.HTTPError as http_err:
        raise RuntimeError(f"Сервер вернул ошибку {http_err.code} ({http_err.reason}). Возможно, доступ ограничен.") from http_err
    except urllib.error.URLError as url_err:
        raise RuntimeError(f"Не удалось связаться с сервером: {url_err.reason}") from url_err

    encodings_to_try = [content_type, "utf-8", "cp1251", "koi8-r"]
    encodings_to_try = [enc for enc in encodings_to_try if enc]
    html_content = None
    for enc in encodings_to_try:
        try:
            html_content = raw_bytes.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue

    if html_content is None:
        html_content = raw_bytes.decode("utf-8", errors="replace")

    parser = TextExtractingParser()
    parser.feed(html_content)
    return parser.get_text()


def decode_text(raw_bytes: bytes) -> str:
    """Декодирует текст в UTF-8 или CP1251."""
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1251", errors="replace")


def load_preset_file(filename: str) -> str:
    """Загружает встроенный файл из папки texts с контролем максимальной длины."""
    target_path = TEXTS_DIR / filename
    if target_path.is_file():
        txt = decode_text(target_path.read_bytes())
        # Если пресет превышает лимит ввода (например, полный Достоевский), аккуратно обрезаем
        if len(txt) > MAX_TEXT_AREA_CHARS:
            txt = txt[:MAX_TEXT_AREA_CHARS].rsplit("\n", 1)[0]
        return txt
    return ""


def insert_selected_preset():
    """Вставляет выбранный готовый пример в поле ввода."""
    preset_files = {
        "Известные акростихи": "sample_ru.txt",
        "Преступление и наказание (сокращ.)": "dostoevsky.txt",
    }
    selected = st.session_state.get("selected_preset")
    filename = preset_files.get(selected)
    if filename:
        st.session_state.pasted_text = load_preset_file(filename)


def clear_text_input():
    """Очищает поле ввода и снимает выбор готового примера."""
    st.session_state.pasted_text = ""
    st.session_state.selected_preset = None


def genitive_letters(count: int) -> str:
    """Возвращает число со словом 'буква' в родительном падеже."""
    count = int(count)
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} буквы"
    return f"{count} букв"


def nominative_letters(count: int) -> str:
    """Возвращает число со словом 'буква' в именительном падеже."""
    count = int(count)
    if 11 <= count % 100 <= 19:
        return f"{count} букв"
    remainder = count % 10
    if remainder == 1:
        return f"{count} буква"
    if 2 <= remainder <= 4:
        return f"{count} буквы"
    return f"{count} букв"


def nominative_words(count: int) -> str:
    """Возвращает число со словом 'слово'."""
    count = int(count)
    if 11 <= count % 100 <= 19:
        return f"{count} слов"
    remainder = count % 10
    if remainder == 1:
        return f"{count} слово"
    if 2 <= remainder <= 4:
        return f"{count} слова"
    return f"{count} слов"


def parse_custom_words(value: str):
    """Разбирает слова, введённые через запятую, пробел или перевод строки."""
    return [
        word.strip().lower()
        for word in re.split(r"[,;\s]+", value)
        if word.strip()
    ]


def make_csv_bytes(rows):
    """Создаёт CSV в памяти с BOM для корректного открытия в Excel."""
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def load_stop_prefixes():
    """Загружает стоп-префиксы ядра шума с безопасным откатом к базовому списку."""
    search_paths = [
        DICTS_DIR / "stop_prefixes_ru.txt",
        Path(__file__).resolve().parent / "src" / "acrofinder" / "data" / "dicts" / "stop_prefixes_ru.txt",
        Path(__file__).resolve().parent / "stop_prefixes_ru.txt",
        Path("stop_prefixes_ru.txt"),
    ]
    for p in search_paths:
        if p.is_file():
            try:
                with p.open(encoding="utf-8-sig") as f:
                    words = frozenset(line.strip().lower() for line in f if line.strip())
                    if words:
                        return words
            except Exception:
                continue
    return frozenset([
        "поспи", "поппи", "ааааа", "понос", "сисси", "основ", "ивонн",
        "свист", "попки", "спирс", "сосок", "скунс", "копов", "сонни", "поиск"
    ])


def is_noise_candidate(candidate, stop_prefixes):
    """Проверяет кандидата на вхождение в ядро шума."""
    if not stop_prefixes:
        return False
    words_to_check = list(candidate.get("words") or [])
    if candidate.get("word"):
        words_to_check.append(candidate["word"])
    for w in words_to_check:
        clean = re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w)).lower()
        if len(clean) >= 5 and clean[:5] in stop_prefixes:
            return True
    return False


@st.cache_data
def cached_extract_sequence(text, level):
    """Кэширует извлечение позиций букв."""
    return extract_sequence(text, level)


def highlight_candidate(text, candidate):
    """Подсвечивает буквы кандидата (или цепочки) по точным координатам в тексте."""
    letters, positions = cached_extract_sequence(text, candidate["level"])
    spans = candidate.get("spans")
    highlighted_positions = set()
    if spans:
        for s_start, s_end in spans:
            for idx in range(s_start, min(s_end, len(positions))):
                highlighted_positions.add(positions[idx])
        first_pos = positions[spans[0][0]]
        last_letter_idx = spans[-1][1] - 1
        last_pos = positions[last_letter_idx] if last_letter_idx < len(positions) else positions[-1]
        end_index = spans[-1][1]
    else:
        try:
            start_index = positions.index(candidate["start_pos"])
        except ValueError:
            return None
        end_index = start_index + len(candidate["word"])
        if end_index > len(positions):
            return None
        highlighted_positions = set(positions[start_index:end_index])
        first_pos = positions[start_index]
        last_pos = positions[end_index - 1]

    level = candidate["level"]
    if level == "word":
        context_start = max(0, first_pos - 120)
        context_end = min(len(text), last_pos + 120)
    elif level == "sentence":
        context_start = first_pos
        while context_start > 0 and text[context_start - 1] not in ".!?\n":
            context_start -= 1
        context_end = positions[end_index] if end_index < len(positions) else len(text)
    else:  # paragraph
        context_start = text.rfind("\n", 0, first_pos) + 1
        context_end = positions[end_index] if end_index < len(positions) else len(text)

    parts = []
    for index in range(context_start, context_end):
        char = html.escape(text[index])
        if index in highlighted_positions:
            parts.append(
                f"<mark style='background-color:#ffe066; color:#000; "
                f"padding:1px 3px; font-weight:bold;'>"
                f"{char}</mark>"
            )
        else:
            parts.append(char)
    return "".join(parts).replace("\n", "<br>")


def toggle_candidate_status(candidate, target_status):
    """Переключает статус кандидата."""
    if candidate["status"] == target_status:
        candidate["status"] = STATUS_NEW
    else:
        candidate["status"] = target_status


def get_candidate_letter_count(candidate):
    """Возвращает суммарное число букв во всех словах кандидата."""
    words = candidate.get("words")
    if words:
        return sum(len(w) for w in words)
    clean_w = re.sub(r"\[.*?\]", "", candidate["word"])
    return len(re.sub(r"[^A-Za-zА-Яа-яЁё]", "", clean_w))


def format_morph_compact(w_info: dict) -> str:
    """Форматирует морфологический разбор одного слова в лаконичную строку."""
    if not w_info or w_info.get("status") != "ok":
        return ""
    if w_info.get("is_name"):
        pos_str = "имя собств."
    else:
        p = w_info.get("part_of_speech")
        pos_str = POS_DISPLAY_MAP.get(p, p or "")
    case = w_info.get("case")
    vf = w_info.get("verb_form")
    details = []
    if case:
        details.append(f"{CASE_DISPLAY_MAP.get(case, case)} пад.")
    if vf:
        details.append(VERB_FORM_DISPLAY_MAP.get(vf, vf))
    if details:
        return f"{pos_str} ({', '.join(details)})"
    return pos_str


def nav_to_candidate(row_idx):
    """Callback-функция для безопасного переключения выбранного кандидата до отрисовки таблицы."""
    st.session_state["results_table"] = {
        "selection": {"rows": [row_idx], "columns": []}
    }

def build_share_text(cand: dict, level_label: str) -> str:
    """Формирует текстовое сообщение о находке для отправки в Telegram или по почте."""
    score = cand.get("surprisal_score")
    score_str = f"{score:.1f} бит" if score is not None else "—"
    src = cand.get("source_file") or "Вставленный текст"
    if src not in ("Ручной ввод", "Вставленный текст"):
        src = Path(src).name
    
    ctx = cand.get("context", "").strip()
    if len(ctx) > 350:
        ctx = ctx[:350].rsplit(" ", 1)[0] + "…"
        
    return (
        f"🔎 Находка в Acrofinder: {cand['word'].upper()}\n"
        f"• Уровень: {level_label}\n"
        f"• Неслучайность: {score_str}\n"
        f"• Источник: {src}\n"
        f"• Лента букв: …{cand.get('left_vicinity', '')} [{cand['word'].upper()}] {cand.get('right_vicinity', '')}…\n\n"
        f"Контекст:\n«{ctx}»\n\n"
        f"Комментарий:\n"
    )


# -----------------------------------------------------------------------------
# ИНТЕГРАЦИЯ С GOOGLE ФОРМОЙ (КОЛЛЕКЦИЯ НАХОДОК)
# -----------------------------------------------------------------------------
GOOGLE_FORM_SUBMIT_URL = (
    "https://docs.google.com/forms/d/e/1FAIpQLSejwcRN1FZuZOT45Vim2o6sKg9CGyIrQ6asmF0LiJawMGHA9Q/formResponse"
)

def submit_to_google_form(cand: dict, level_label: str, author_contact: str, source_info: str, comment: str) -> bool:
    """Тихая отправка подтверждённой находки в Google Форму без перезагрузки страницы."""
    vicinity = f"…{cand.get('left_vicinity', '')} [{cand['word'].upper()}] {cand.get('right_vicinity', '')}…"
    payload = {
        "entry.1130206339": str(cand["word"]).upper(),
        "entry.2058275177": str(level_label),
        "entry.1917160619": str(source_info),
        "entry.1761306837": str(vicinity),
        "entry.939937585": str(cand.get("context", "")),
        "entry.52458112": str(author_contact),
        "entry.1640902352": str(comment),
    }
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        GOOGLE_FORM_SUBMIT_URL,
        data=data,
        headers={"User-Agent": "Acrofinder/1.0 (Streamlit; Python)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status in (200, 302, 303)
    except Exception:
        return False

import json

def get_safe_secret(key: str, default=None):
    """Безопасно извлекает секрет, не вызывая StreamlitSecretNotFoundError при локальном запуске."""
    try:
        return st.secrets.get(key, default)
    except Exception:
        return default

def redis_cmd(command: str, *args):
    """Выполняет команду Redis через защищенный REST API Upstash."""
    url = get_safe_secret("UPSTASH_REDIS_REST_URL")
    token = get_safe_secret("UPSTASH_REDIS_REST_TOKEN")
    if not url or not token:
        return None
    endpoint = f"{url.rstrip('/')}/{command}/" + "/".join(urllib.parse.quote(str(a)) for a in args)
    req = urllib.request.Request(endpoint, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode())
            return data.get("result")
    except Exception:
        return None

def fetch_project_stats(client_id: str):
    """Считывает статистику и проверяет статус лайка для конкретного браузера."""
    views = redis_cmd("GET", "acro_views") or 0
    searches = redis_cmd("GET", "acro_searches") or 0
    likes_count = redis_cmd("SCARD", "acro_likes_users") or 0
    has_liked = False
    if client_id and get_safe_secret("UPSTASH_REDIS_REST_URL"):
        has_liked = bool(redis_cmd("SISMEMBER", "acro_likes_users", client_id))
    return {
        "views": int(views),
        "searches": int(searches),
        "likes": int(likes_count),
        "has_liked": has_liked,
    }

def toggle_browser_like(client_id: str, is_liked: bool):
    """Ставит или снимает лайк от текущего браузера в множестве Redis."""
    if not client_id:
        return
    if is_liked:
        redis_cmd("SREM", "acro_likes_users", client_id)
    else:
        redis_cmd("SADD", "acro_likes_users", client_id)

def record_stat(metric: str):
    """Фоновый инкремент просмотров, поисков и шейров."""
    redis_cmd("INCR", f"acro_{metric}")

# -----------------------------------------------------------------------------
# 3. СОСТОЯНИЕ СЕССИИ (SESSION STATE)
# -----------------------------------------------------------------------------
if "search_results" not in st.session_state:
    st.session_state.search_results = None
if "search_morphology" not in st.session_state:
    st.session_state.search_morphology = None
if "search_texts" not in st.session_state:
    st.session_state.search_texts = {}
if "search_meta" not in st.session_state:
    st.session_state.search_meta = {}
if "pasted_text" not in st.session_state:
    st.session_state.pasted_text = ""
if "url_input" not in st.session_state:
    st.session_state.url_input = ""
if "fetched_urls_input" not in st.session_state:
    st.session_state.fetched_urls_input = ""
if "fetched_items" not in st.session_state:
    st.session_state.fetched_items = []
if "submit_author_contact" not in st.session_state:
    st.session_state.submit_author_contact = ""
if "submitted_cand_uids" not in st.session_state:
    st.session_state.submitted_cand_uids = set()

# Извлекаем client_id из параметров
current_client_id = st.query_params.get("cid", "")

# Загружаем метрики при старте сессии
if "app_stats" not in st.session_state:
    st.session_state.app_stats = fetch_project_stats(current_client_id)

# Учет просмотра: ровно 1 раз за сессию пользователя
if "view_recorded" not in st.session_state:
    st.session_state.view_recorded = True
    record_stat("views")
    st.session_state.app_stats["views"] += 1

# -----------------------------------------------------------------------------
# 4. ШАПКА И ИНФОРМАЦИОННЫЙ БЛОК
# -----------------------------------------------------------------------------
st.title("🔎 Acrofinder")

stats = st.session_state.app_stats
is_liked = stats.get("has_liked", False)
likes_cnt = stats.get("likes", 0)

with st.container(key="acro_social"):
    c_like, c_stats, c_share = st.columns([1, 1, 1], gap="small")    
    with c_like:
        like_icon = "❤️" if is_liked else "🩶"
        like_btn_label = f"{like_icon} {likes_cnt}"
        like_tooltip = "Убрать отметку «Нравится»" if is_liked else "Поставить лайк проекту"
        
        if st.button(like_btn_label, help=like_tooltip, key="btn_project_like"):
            if current_client_id:
                toggle_browser_like(current_client_id, is_liked)
            st.session_state.app_stats["has_liked"] = not is_liked
            st.session_state.app_stats["likes"] += (-1 if is_liked else 1)
            if not is_liked:
                st.toast("Так неожиданно и приятно...", icon="❤️")
            st.rerun()

    with c_share:
        with st.popover("🔗 Share"):
            st.markdown("<div style='font-size:13px; font-weight:600; margin-bottom:8px;'>Рассказать о проекте:</div>", unsafe_allow_html=True)
            app_url = "https://acrofinder.streamlit.app"
            share_msg = urllib.parse.quote("Acrofinder — поиск скрытых акростихов и шифров в текстах 🔎\n")
            tg_url = f"https://t.me/share/url?url={app_url}&text={share_msg}"

            st.markdown(
                f"""
                <a href="{tg_url}" target="_blank" style="text-decoration: none;">
                    <div style="background: #229ED9; color: white; text-align: center; padding: 7px 10px; 
                                border-radius: 6px; font-size: 13px; font-weight: 500; margin-bottom: 8px;">
                        ✈️ Отправить в Telegram
                    </div>
                </a>
                """,
                unsafe_allow_html=True,
            )

            if st.button("📋 Скопировать ссылку", use_container_width=True, key="btn_copy_share"):
                record_stat("shares")
                components.html(
                    f"""
                    <script>
                    navigator.clipboard.writeText("{app_url}");
                    </script>
                    """,
                    height=0,
                    width=0,
                )
                st.toast("Ссылка на проект скопирована!", icon="📋")

    with c_stats:
        v_str = f"{stats['views']:,}".replace(",", " ")
        s_str = f"{stats['searches']:,}".replace(",", " ")

        st.markdown(
            f"""
            <div class="acro-social-stats">
                <span title="Просмотры страницы">👁 {v_str}</span>
                <span title="Выполнено поисков">🔎 {s_str}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

st.markdown("<div style='margin-bottom: 6px;'></div>", unsafe_allow_html=True)

with st.container(border=True):
    st.markdown("<b>Acrofinder</b> ищет возможные скрытые слова по первым буквам слов, предложений или строк.", unsafe_allow_html=True)

    # Ссылки открыты сразу под описанием
    st.markdown(
        """
        <div style="margin-top: 6px; margin-bottom: 10px; font-size: 14px;">
        <a href="https://github.com/kultkod/acrofinder" target="_blank" rel="noopener noreferrer" style="text-decoration:none; margin-right: 18px;">🫳 Репозиторий на GitHub</a>
        <a href="https://sysblok.ru/philology/chto-takoe-akrostih-i-kak-najti-zashifrovannye-poslanija-v-tekste/" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">✌️ Статья на «Системном Блоке»</a>
        <a href="https://kultkod.xyz/" target="_blank" rel="noopener noreferrer" style="text-decoration:none; margin-left: 18px;">🤌 Мой сайт</a> / <a href="https://t.me/chwzh" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">мой канал</a>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("Как пользоваться утилитой", expanded=False):
        st.markdown(
            """
            <b>Как пользоваться утилитой</b>
            <ul style="margin-top: 4px; margin-bottom: 8px;">
            <li>Загрузите текст удобным способом</li>
            <li>Настройте параметры поиска (для начала можно использовать стандартные параметры)</li>
            <li>Когда поиск завершится, вы увидите таблицу найденных акростихов</li>
            <li>Выделите строку в таблице, чтобы увидеть детальную информацию о находке</li>
            <li>Случайные совпадения можно скрыть, а понравившиеся находки добавить в избранное</li>
            </ul>
            <b>Что такое уровни поиска</b>
            <ul style="margin-top: 4px; margin-bottom: 8px;">
            <li><b>Word</b> — поиск по первым буквам <i>каждого слова в предложении</i></li>
            <li><b>Sentence</b> — поиск по первым буквам <i>первых слов предложений</i></li>
            <li><b>Paragraph</b> — поиск по первым буквам <i>первых слов в абзацах</i> (для стихов — в строках).</li>
            </ul>
            <div style="margin-top: 8px; font-size: 13px; color: #666;">
            Это онлайн-демонстрация с лимитами для защиты сервера. Полная версия без ограничений объёма текста доступна локально (скрипт <code>app.py</code> в репозитории).
            </div>
            """,
            unsafe_allow_html=True,
        )

# -----------------------------------------------------------------------------
# ВСПОМОГАТЕЛЬНЫЕ CALLBACK-ФУНКЦИИ ДЛЯ ВСТАВКИ ПРИМЕРОВ
# -----------------------------------------------------------------------------
def apply_text_preset():
    st.session_state["pasted_text"] = load_preset_file("sample_ru.txt")

def apply_url_preset():
    st.session_state["url_input"] = "https://habr.com/ru/articles/655959/"

# -----------------------------------------------------------------------------
# 5. БЛОК 1: ПОИСК (ИСТОЧНИК ТЕКСТА)
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown("#### Поиск")
    input_type = st.radio(
        "Способ ввода:",
        options=["Вставить текст", "По ссылке (URL)", "Загрузить файл"],
        horizontal=True,
        label_visibility="collapsed",
    )

    text_to_process = None
    source_display_name = ""

    if input_type == "Вставить текст":
        pasted = st.text_area(
            "Вставьте текст для анализа:",
            key="pasted_text",
            placeholder="Вставьте сюда стихотворение или отрывок прозы...",
            height=160,
            max_chars=MAX_TEXT_AREA_CHARS,
            label_visibility="collapsed",
        )
        st.button(
            "📋 Нет текста? Вставить готовый пример",
            key="btn_preset_text",
            on_click=apply_text_preset,
        )
        if pasted.strip():
            text_to_process = pasted.strip()
            source_display_name = "Вставленный текст"

    elif input_type == "По ссылке (URL)":
        url_val = st.text_input(
            "Адрес веб-страницы:",
            key="url_input",
            placeholder="https://...",
            label_visibility="collapsed",
        )
        st.caption(f"Текст будет загружен и очищен автоматически при нажатии «Начать поиск» (лимит до {MAX_FILE_SIZE_MB:.1f} МБ).")
        st.button(
            "🔗 Нет ссылки? Вставить готовый пример",
            key="btn_preset_url",
            on_click=apply_url_preset,
        )
        if url_val.strip():
            source_display_name = url_val.strip()

    elif input_type == "Загрузить файл":
        uploaded_file = st.file_uploader(
            f"Выберите TXT-файл (до {MAX_FILE_SIZE_MB:.1f} МБ):",
            type=["txt"],
            label_visibility="collapsed",
        )
        if uploaded_file:
            if uploaded_file.size > MAX_FILE_SIZE_BYTES:
                st.error(f"Размер файла ({uploaded_file.size / (1024 * 1024):.2f} МБ) превышает лимит {MAX_FILE_SIZE_MB:.1f} МБ.")
            else:
                raw_bytes = uploaded_file.getvalue()
                text_to_process = decode_text(raw_bytes)
                source_display_name = uploaded_file.name
                st.caption(f"Выбран файл: `{uploaded_file.name}` ({len(text_to_process):,} знаков)")

    # -------------------------------------------------------------------------
    # 6. ПАРАМЕТРЫ ПОИСКА И СВОДКА
    # -------------------------------------------------------------------------
    # Формируем динамическую строчку перед спойлером
    cur_min_len = st.session_state.get("cfg_min_len", 5)
    cur_lang = "русский словарь" if st.session_state.get("cfg_lang", "ru") == "ru" else "английский словарь"
    cur_lvls = []
    if st.session_state.get("cfg_lvl_word", True):
        cur_lvls.append("Word")
    if st.session_state.get("cfg_lvl_sent", True):
        cur_lvls.append("Sentence")
    if st.session_state.get("cfg_lvl_para", True):
        cur_lvls.append("Paragraph")
    lvls_str = f"уровни: {', '.join(cur_lvls)}" if cur_lvls else "уровни не выбраны"

    summary_items = [f"слова от {genitive_letters(int(cur_min_len))}", cur_lang, lvls_str]
    if st.session_state.get("cfg_phrases", False):
        summary_items.append("цепочки слов")
    if st.session_state.get("cfg_custom_words", "").strip():
        summary_items.append("свой словарь")

    st.markdown(
        f"<div style='font-size: 13.5px; color: #444; margin-top: 14px; margin-bottom: 6px;'>"
        f"<b>Поиск:</b> {' · '.join(summary_items)}"
        f"</div>",
        unsafe_allow_html=True,
    )

    with st.expander("⚙️ Параметры поиска", expanded=False):
        # Раздел 1: Основные настройки (2 колонки)
        st.markdown("<div style='font-weight: 700; font-size: 18px; margin-bottom: 6px;'>Основные настройки</div>", unsafe_allow_html=True)
        m_col1, m_col2 = st.columns([1.2, 1.2], gap="medium")
        with m_col1:
            st.markdown("Уровни поиска:")
            lvl_word = st.checkbox(
                "Word",
                value=True,
                key="cfg_lvl_word",
                help="Поиск по первым буквам слов.\n\nПример:\n[Т]рактор [р]аздавил [у]снувшего [п]ьяницу → ТРУП.",
            )
            lvl_sent = st.checkbox(
                "Sentence",
                value=True,
                key="cfg_lvl_sent",
                help="Поиск по первым буквам предложений.\n\nПример:\n[Х]орошая работа! [Е]ще, впрочем, не дочитал до конца. [Р]ад, что делали именно вы. [Н]адеюсь, вам понравилось. [Я] вот был приятно удивлён. → ХЕРНЯ.",
            )
            lvl_para = st.checkbox(
                "Paragraph",
                value=True,
                key="cfg_lvl_para",
                help="Поиск по первым буквам непустых строк (в стихах) или абзацев.\n\nПример:\n[Т]оржество!\n[Л]итавры грохочут\n[Е]динение в радости!\n[Н]арод ликует → ТЛЕН.",
            )
        with m_col2:
            min_len_val = st.number_input(
                "Минимальная длина слова",
                min_value=4,
                max_value=35,
                value=5,
                step=1,
                key="cfg_min_len",
            )
            st.markdown("<div style='margin-top: 4px;'></div>", unsafe_allow_html=True)
            allow_phrases = st.checkbox(
                "Искать также акростихи из нескольких слов",
                value=False,
                key="cfg_phrases",
                help=(
                    "Ищем последовательности первых букв, складывающиеся в 2 и более слов.\n\n"
                    "Пример:\n"
                    "[Т]рактор [р]аздавил [у]снувшего [п]ьяницу. [Т]ракторист [е]л [л]уковые [о]ладьи. → ТРУП ТЕЛО"
                ),
            )

        st.divider()

        # Раздел 2: Привязка к структуре текста (2 колонки)
        w_start_sent = False
        w_within_sent = False
        s_start_line = False
        s_within_line = False
        if lvl_word or lvl_sent:
            st.markdown("<div style='font-weight: 700; font-size: 18px; margin-bottom: 6px;'>📐 Привязка к структуре текста</div>", unsafe_allow_html=True)
            if lvl_word and lvl_sent:
                st_col1, st_col2 = st.columns(2, gap="medium")
            else:
                st_col1 = st.container()
                st_col2 = st_col1

            if lvl_word:
                with st_col1:
                    st.caption("**Для уровня Word:**")
                    w_start_sent = st.checkbox(
                        "Начинать только с первого слова предложения",
                        value=False,
                        key="cfg_w_start",
                        help=(
                            "Первая буква акростиха обязательно должна совпадать с первым словом предложения.\n\n"
                            "✅ Примется:\n«[М]ама [и]щет [р]омашки» → МИР\n\n"
                            "❌ Отсеется:\n«Она сказала: [м]ама [и]щет [р]омашки» (находка начинается с 3-го слова предложения)."
                        ),
                    )
                    w_within_sent = st.checkbox(
                        "Не пересекать границу предложения",
                        value=False,
                        key="cfg_w_within",
                        help=(
                            "Все слова акростиха или цепочки должны закончиться строго до знака конца предложения (точки, !, ? или переноса строки).\n\n"
                            "✅ Примется:\n«[М]ама [и]щет [р]омашки.» → МИР (все буквы внутри одного предложения)\n\n"
                            "❌ Отсеется:\n«[М]ама [и]дёт. [Р]омашки цветут.» (акростих разорван точкой на два предложения)."
                        ),
                    )

            if lvl_sent:
                with st_col2:
                    st.caption("**Для уровня Sentence:**")
                    s_start_line = st.checkbox(
                        "Начинать только с первого предложения строки",
                        value=False,
                        key="cfg_s_start",
                        help=(
                            "Первое предложение акростиха обязательно должно стоять в самом начале своей строки (после \\n).\n\n"
                            "✅ Примется:\nС начала строки: «[М]ама спит. [И]ван читает...»\n\n"
                            "❌ Отсеется:\n«Солнце встало. [М]ама спит...» (находка начинается со 2-го предложения в строке)."
                        ),
                    )
                    s_within_line = st.checkbox(
                        "Не пересекать границу строки",
                        value=False,
                        key="cfg_s_within",
                        help=(
                            "Все предложения акростиха должны располагаться в пределах одной строки (без переносов строк \\n между ними).\n\n"
                            "✅ Примется:\n«[М]ама спит. [И]ван читает. [Р]ассвет близко.» (все предложения на одной строке)\n\n"
                            "❌ Отсеется:\n«[М]ама спит. [И]ван читает.\\n[Р]ассвет близко.» (акростих перешёл через перенос строки)."
                        ),
                    )

            st.divider()

        # Раздел 3: Словарь поиска
        st.markdown("<div style='font-weight: 700; font-size: 18px; margin-bottom: 6px;'>📚 Словарь поиска</div>", unsafe_allow_html=True)
        d_col1, d_col2 = st.columns([1.0, 1.4], gap="medium")
        with d_col1:
            language = st.selectbox(
                "Язык словаря",
                options=["ru", "en"],
                format_func=lambda x: "Русский" if x == "ru" else "English",
                key="cfg_lang",
            )
        with d_col2:
            custom_words_raw = st.text_input(
                "Добавить пользовательские слова (до 100):",
                placeholder="введите слова через запятую",
                key="cfg_custom_words",
            )
        custom_mode = st.radio(
            "Режим использования пользовательских слов:",
            options=["Добавить к выбранному словарю", "Искать только эти слова"],
            horizontal=True,
            key="cfg_custom_mode",
        )

    chosen_levels = []
    if lvl_word:
        chosen_levels.append("word")
    if lvl_sent:
        chosen_levels.append("sentence")
    if lvl_para:
        chosen_levels.append("paragraph")

    st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)
    st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)
    btn_start = st.button("Начать поиск", type="primary", use_container_width=True)

    # Сигнатура текущих полей ввода (для автоочистки уведомления при любом изменении)
    cur_inputs_sig = (
        input_type,
        st.session_state.get("pasted_text", "") if input_type == "Вставить текст" else st.session_state.get("url_input", ""),
        uploaded_file.name if (input_type == "Загрузить файл" and uploaded_file) else "",
        cur_min_len,
        cur_lang,
        tuple(sorted(cur_lvls)),
        allow_phrases,
        custom_words_raw.strip(),
        custom_mode,
        w_start_sent,
        w_within_sent,
        s_start_line,
        s_within_line,
    )

    # Показываем сообщение о завершении только если поля не трогали после поиска
    if st.session_state.get("last_completed_search_sig") == cur_inputs_sig:
        st.markdown(
            "<div style='margin-top: 10px; padding: 9px 12px; border-radius: 6px; "
            "background-color: rgba(46, 125, 50, 0.09); border: 1px solid rgba(46, 125, 50, 0.25); "
            "color: #2e7d32; font-size: 13px; text-align: center; font-weight: 500;'>"
            "✅ Поиск выполнен. Таблица находок выведена ниже под блоком управления таблицей."
            "</div>",
            unsafe_allow_html=True,
        )

# -----------------------------------------------------------------------------
# 7. ЛОГИКА СКАНИРОВАНИЯ
# -----------------------------------------------------------------------------
if btn_start:
    try:
        record_stat("searches")
        st.session_state.app_stats["searches"] += 1

        if not chosen_levels:
            raise ValueError("Выберите хотя бы один уровень поиска (Word, Sentence или Paragraph).")
        if input_type == "По ссылке (URL)":
            raw_url = st.session_state.get("url_input", "").strip()
            if not raw_url:
                raise ValueError("Укажите адрес веб-страницы (URL).")
            with st.spinner(f"Загружаем страницу {raw_url[:45]}..."):
                text_to_process = fetch_text_from_url(raw_url, max_bytes=MAX_FILE_SIZE_BYTES)
            if not text_to_process:
                raise ValueError("На указанной странице не найдено печатного текста.")
            source_display_name = raw_url
        if not text_to_process:
            raise ValueError("Нет текста для анализа! Вставьте текст, укажите ссылку или выберите пример.")

        custom_words = parse_custom_words(custom_words_raw)
        if custom_mode == "Искать только эти слова" and not custom_words:
            raise ValueError(
                "Добавьте хотя бы одно пользовательское слово "
                "или выберите режим добавления к встроенному словарю."
            )
        if len(custom_words) > MAX_CUSTOM_WORDS:
            raise ValueError(f"Превышен лимит пользовательских слов: максимум {MAX_CUSTOM_WORDS}.")

        # Валидация языка для введённых слов
        if custom_words:
            if language == "ru":
                non_ru = [w for w in custom_words if re.search(r"[^а-яё\-]", w, re.IGNORECASE)]
                if non_ru:
                    raise ValueError(
                        f"Выбран русский словарь, но в пользовательских словах обнаружены нерусские символы: "
                        f"{', '.join(f'«{w}»' for w in non_ru)}."
                    )
            elif language == "en":
                non_en = [w for w in custom_words if re.search(r"[^a-z\-]", w, re.IGNORECASE)]
                if non_en:
                    raise ValueError(
                        f"Выбран английский словарь, но в пользовательских словах обнаружены неанглийские символы: "
                        f"{', '.join(f'«{w}»' for w in non_en)}."
                    )

        with st.spinner("Подготавливаем словарь..."):
            if custom_mode == "Искать только эти слова" and custom_words:
                active_dict = prepare_dictionary(custom_words)
                dict_desc = "Пользовательские слова"
            elif custom_words:
                base_dict = resolve_dictionary(language)
                active_dict = prepare_dictionary(base_dict.words | frozenset(custom_words))
                dict_desc = f"Встроенный {language.upper()} + пользовательские слова"
            else:
                active_dict = resolve_dictionary(language)
                dict_desc = f"Встроенный {language.upper()}"

        target_word_counts = [1, 2, 3] if allow_phrases else [1]
        phrase_mode_desc = "Искать также из нескольких слов" if allow_phrases else "Искать только из 1 слова"
        all_candidates = []
        with st.spinner("Ищем акростихи..."):
            for target_wc in target_word_counts:
                cands = find_acrostics(
                    text=text_to_process,
                    dictionary=active_dict,
                    levels=chosen_levels,
                    min_len=int(min_len_val),
                    max_len=None,
                    vicinity_size=VICINITY_SIZE,
                    words_count=target_wc,
                    max_gap=0,
                    word_start_at_sentence=w_start_sent,
                    word_within_sentence=w_within_sent,
                    sentence_start_at_line=s_start_line,
                    sentence_within_line=s_within_line,
                )
                for c in cands:
                    c["source_file"] = source_display_name
                    c["status"] = STATUS_NEW
                all_candidates.extend(cands)

        can_run_morph = (language == "ru")
        if can_run_morph and all_candidates:
            with st.spinner("Проводим морфологический анализ..."):
                morph_analyses = analyze_candidates(all_candidates)
        else:
            morph_analyses = [{"words": []} for _ in all_candidates]

        if "results_table" in st.session_state:
            del st.session_state["results_table"]

        st.session_state.search_results = all_candidates
        st.session_state.search_morphology = morph_analyses
        st.session_state.search_texts = {source_display_name: text_to_process}
        st.session_state.search_meta = {
            "mode": "Один текст",
            "total_texts": 1,
            "source_name": source_display_name,
            "language": language,
            "dict_desc": dict_desc,
            "levels": list(chosen_levels),
            "min_len": int(min_len_val),
            "max_len": None,
            "phrase_mode": phrase_mode_desc,
            "word_start_at_sentence": w_start_sent,
            "word_within_sentence": w_within_sent,
            "sentence_start_at_line": s_start_line,
            "sentence_within_line": s_within_line,
        }
        # Запоминаем сигнатуру успешно выполненного поиска
        st.session_state["last_completed_search_sig"] = cur_inputs_sig
        st.rerun()

    except Exception as exc:
        st.error(f"Ошибка: {exc}")

# -----------------------------------------------------------------------------
# ДИАЛОГОВОЕ ОКНО: ОТПРАВКА НАХОДКИ В МУЗЕЙ (st.dialog)
# -----------------------------------------------------------------------------
@st.dialog("Отправить находку в Музей акростихов", width="large")
def open_museum_dialog(cand: dict, level_label: str):
    source = cand.get("source_file") or ""

    # Проверяем подборку известных акростихов.
    searched_text = st.session_state.search_texts.get(source, "")
    sample_text = load_preset_file("sample_ru.txt")

    is_text_example = (
        source == "Вставленный текст"
        and bool(sample_text)
        and searched_text.strip() == sample_text.strip()
    )

    # Проверяем страницу, которая подставляется кнопкой готового примера.
    example_url = (
        "https://habr.com/ru/articles/655959/"
    )
    is_url_example = source.rstrip("/") == example_url.rstrip("/")

    if is_text_example or is_url_example:
        st.info("Про эти находки мы уже знаем, спасибо :)")
        return
    
    cand_uid = f"{cand['word']}_{cand['start_pos']}_{cand['level']}_{cand.get('source_file','')}"

    if cand_uid in st.session_state.submitted_cand_uids:
        st.success("Спасибо! Эта находка уже отправлена в Музей акростихов.")
        return

    src_raw = cand.get("source_file") or ""
    is_url_source = src_raw.startswith(("http://", "https://"))
    default_src = src_raw if is_url_source else ""

    col_form, col_preview = st.columns([1.4, 1.2], gap="large")

    with col_form:
        req_mark = "" if is_url_source else " <span style='color:#e53935;'>*</span>"
        st.markdown(
            f"<div style='font-size: 13px; font-weight: 600; margin-bottom: 1px;'>Источник текста{req_mark}</div>"
            f"<div style='font-size: 11.5px; color: #666; margin-bottom: 3px; line-height: 1.3;'>"
            f"Автор, название или ссылка, чтобы проверить находку"
            f"</div>",
            unsafe_allow_html=True,
        )
        user_source = st.text_input(
            "Источник текста",
            value=default_src,
            label_visibility="collapsed",
            key=f"dlg_src_{cand_uid}",
        )

        st.markdown(
            "<div style='font-size: 13px; font-weight: 600; margin-top: 8px; margin-bottom: 1px;'>Автор находки</div>"
            "<div style='font-size: 11.5px; color: #666; margin-bottom: 3px; line-height: 1.3;'>"
            "Имя для подписи находки (можно оставить пустым)"
            "</div>",
            unsafe_allow_html=True,
        )
        user_author = st.text_input(
            "Автор находки",
            value=st.session_state.submit_author_contact,
            label_visibility="collapsed",
            key=f"dlg_auth_{cand_uid}",
        )

        st.markdown(
            "<div style='font-size: 13px; font-weight: 600; margin-top: 8px; margin-bottom: 1px;'>Комментарий к находке</div>"
            "<div style='font-size: 11.5px; color: #666; margin-bottom: 3px; line-height: 1.3;'>"
            "Можете указать свой контакт — оповестим о добавлении в музей"
            "</div>",
            unsafe_allow_html=True,
        )
        user_comment = st.text_input(
            "Комментарий к находке",
            label_visibility="collapsed",
            key=f"dlg_comm_{cand_uid}",
        )

        st.markdown("<div style='margin-top: 12px;'></div>", unsafe_allow_html=True)
        btn_submit = st.button(
            "Отправить в музей",
            type="primary",
            use_container_width=True,
            key=f"dlg_btn_sub_{cand_uid}",
        )

    with col_preview:
        with st.container(border=True):
            st.markdown(
                "<div style='font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; opacity: 0.6; margin-bottom: 8px;'>"
                "Карточка отправки"
                "</div>",
                unsafe_allow_html=True,
            )
            p_src = user_source.strip() if user_source.strip() else ("—" if not is_url_source else src_raw)
            p_auth = user_author.strip() if user_author.strip() else "Анонимно"
            p_comm = user_comment.strip() if user_comment.strip() else "—"

            st.markdown(
                f"""
                <div style="font-size: 13px; line-height: 1.55;">
                    <b>Находка:</b> <span style="color:#2e7d32; font-weight:bold;">{cand['word'].upper()}</span> ({level_label})<br>
                    <b>Источник:</b> {html.escape(p_src)}<br>
                    <b>Автор находки:</b> {html.escape(p_auth)}<br>
                    <b>Комментарий:</b> {html.escape(p_comm)}
                </div>
                """,
                unsafe_allow_html=True,
            )
            vicinity_preview = f"…{cand.get('left_vicinity', '')[-8:]} [{cand['word'].upper()}] {cand.get('right_vicinity', '')[:8]}…"
            st.markdown(
                f"<div style='font-family: monospace; font-size: 12px; background: rgba(128,128,128,0.1); padding: 5px 8px; border-radius: 4px; margin-top: 10px; color: #555; word-break: break-all;'>"
                f"{html.escape(vicinity_preview)}"
                f"</div>",
                unsafe_allow_html=True,
            )

    if btn_submit:
        src_clean = user_source.strip()
        if not is_url_source and not src_clean:
            st.error("Пожалуйста, укажите автора, произведение или ссылку на текст.")
        else:
            if user_author.strip():
                st.session_state.submit_author_contact = user_author.strip()

            file_name = Path(src_raw).name if src_raw and src_raw not in ("Ручной ввод", "Вставленный текст") else ""
            if is_url_source:
                final_source_to_send = src_clean or src_raw
            elif file_name and src_clean:
                final_source_to_send = f"{src_clean} / {file_name}"
            else:
                final_source_to_send = src_clean or file_name or "Вставленный текст"

            with st.spinner("Передаём находку в Музей..."):
                ok = submit_to_google_form(
                    cand=cand,
                    level_label=level_label,
                    author_contact=user_author.strip(),
                    source_info=final_source_to_send,
                    comment=user_comment.strip(),
                )
            if ok:
                st.session_state.submitted_cand_uids.add(cand_uid)
                st.session_state["toast_sent_success"] = True
                st.rerun()
            else:
                st.error("Не удалось отправить данные. Попробуйте повторить чуть позже.")

# -----------------------------------------------------------------------------
# 8. ТАБЛИЦА НАХОДОК И ФИЛЬТРАЦИЯ
# -----------------------------------------------------------------------------
raw_results = st.session_state.search_results
raw_morphology = st.session_state.search_morphology

if raw_results is not None and raw_morphology is not None:
    st.markdown("---")
    meta = st.session_state.search_meta
    is_ru_supported = (meta.get("language") == "ru")
    stop_prefixes = load_stop_prefixes() if is_ru_supported else frozenset()

    # Фильтры над таблицей
    with st.container(border=True):
        st.markdown("##### Управление таблицей")
        
        # 1. Сортировка и поиск слова (всегда на виду)
        t_col1, t_col2 = st.columns([2.0, 1.4], gap="medium")
        with t_col1:
            sort_options = (
                ["По степени неслучайности (сначала редкие)", "По длине слова (сначала длинные)"]
                if is_ru_supported else ["По длине слова (сначала длинные)"]
            )
            sort_mode = st.selectbox(
                "Сортировка:",
                options=sort_options,
                help=(
                    "Сортировка по степени неслучайности оценивает математическую вероятность "
                    "случайного появления букв по законам языка. Чем выше оценка (в битах), "
                    "тем менее вероятно случайное выпадение сочетания букв."
                ),
            )
        with t_col2:
            f_word = st.text_input("Искать слово:", placeholder="Слово или часть...")

        # 2. Фильтры находок (свёрнуты)
        with st.expander("⚙️ Фильтры находок", expanded=False):
            f_col1, f_col2 = st.columns(2, gap="medium")
            with f_col1:
                st.markdown("**Показывать находки на уровне:**")
                tbl_show_para = st.checkbox("Paragraph", value=True, key="tbl_para")
                tbl_show_sent = st.checkbox("Sentence", value=True, key="tbl_sent")
                tbl_show_word = st.checkbox("Word", value=True, key="tbl_word")
                table_active_levels = set()
                if tbl_show_word:
                    table_active_levels.add("word")
                if tbl_show_sent:
                    table_active_levels.add("sentence")
                if tbl_show_para:
                    table_active_levels.add("paragraph")

            with f_col2:
                st.markdown("**Показывать находки со статусом:**")
                st_show_new = st.checkbox("Без статуса", value=True, key="st_show_new")
                st_show_fav = st.checkbox("⭐ Избранное", value=True, key="st_show_fav")
                st_show_hid = st.checkbox("🚫 Скрытое", value=False, key="st_show_hid")
                st_hide_noise = False
                if is_ru_supported:
                    st_hide_noise = st.checkbox(
                        "Скрыть стоп-слова",
                        value=False,
                        key="st_hide_noise",
                        help='Скрыть высокочастотные слова, которые чаще всего являются случайным совпадениями ("вопрос", "поспи", "понос" и др.)',
                    )
                show_only_chains = False
                if meta.get("phrase_mode") != "Искать только из 1 слова":
                    show_only_chains = st.checkbox("🔗 Только фразы (>1 слова)", value=False, key="tbl_only_chains")

        # 3. Морфологические фильтры
        if is_ru_supported:
            with st.container(key="acro_morph"):
                with st.expander("🔤 Морфологические фильтры", expanded=False):
                    pos_noun_val = st.session_state.get("chk_pos_noun", True)
                    pos_name_val = st.session_state.get("chk_pos_name", True)
                    pos_adj_val = st.session_state.get("chk_pos_adj", True)
                    pos_pron_val = st.session_state.get("chk_pos_pron", True)
                    pos_verb_val = st.session_state.get("chk_pos_verb", True)
                    has_cases = any([pos_noun_val, pos_name_val, pos_adj_val, pos_pron_val])
                    has_verbs = pos_verb_val
                    num_cols = 1 + (1 if has_cases else 0) + (1 if has_verbs else 0)
                    adv_cols = st.columns(num_cols)
                    with adv_cols[0]:
                        st.markdown("**Части речи:**")
                        chk_pos_noun = st.checkbox("Существительное", value=True, key="chk_pos_noun")
                        chk_pos_name = st.checkbox("Имя собственное", value=True, key="chk_pos_name")
                        chk_pos_adj = st.checkbox("Прилагательное", value=True, key="chk_pos_adj")
                        chk_pos_verb = st.checkbox("Глагол", value=True, key="chk_pos_verb")
                        chk_pos_adv = st.checkbox("Наречие", value=True, key="chk_pos_adv")
                        chk_pos_pron = st.checkbox("Местоимение", value=True, key="chk_pos_pron")
                        chk_pos_other = st.checkbox("Другие части речи", value=True, key="chk_pos_other")
                    col_idx = 1
                    chk_case_nomn = chk_case_gent = chk_case_datv = True
                    chk_case_accs = chk_case_ablt = chk_case_loct = True
                    if has_cases:
                        with adv_cols[col_idx]:
                            st.markdown("**Падежи:**")
                            chk_case_nomn = st.checkbox("Именительный", value=True, key="chk_case_nomn")
                            chk_case_gent = st.checkbox("Родительный", value=True, key="chk_case_gent")
                            chk_case_datv = st.checkbox("Дательный", value=True, key="chk_case_datv")
                            chk_case_accs = st.checkbox("Винительный", value=True, key="chk_case_accs")
                            chk_case_ablt = st.checkbox("Творительный", value=True, key="chk_case_ablt")
                            chk_case_loct = st.checkbox("Предложный", value=True, key="chk_case_loct")
                        col_idx += 1
                    chk_vf_infn = chk_vf_finite = True
                    if has_verbs:
                        with adv_cols[col_idx]:
                            st.markdown("**Формы глагола:**")
                            chk_vf_infn = st.checkbox("Инфинитив", value=True, key="chk_vf_infn")
                            chk_vf_finite = st.checkbox("Личная форма", value=True, key="chk_vf_finite")

            def case_matches(case_code):
                if case_code == "nominative":
                    return chk_case_nomn
                if case_code in ("genitive", "genitive_first", "genitive_second"):
                    return chk_case_gent
                if case_code == "dative":
                    return chk_case_datv
                if case_code in ("accusative", "accusative_second"):
                    return chk_case_accs
                if case_code == "instrumental":
                    return chk_case_ablt
                if case_code in ("prepositional", "locative_first", "locative_second", "vocative"):
                    return chk_case_loct
                return True

            def verb_form_matches(vf_code):
                if vf_code == "infinitive":
                    return chk_vf_infn
                if vf_code == "finite":
                    return chk_vf_finite
                return True

            def word_matches_morph_filters(w):
                status = w.get("status")
                if status != "ok":
                    return chk_pos_other
                is_name = w.get("is_name", False)
                pos = w.get("part_of_speech")
                case = w.get("case")
                vf = w.get("verb_form")
                if is_name:
                    if not chk_pos_name:
                        return False
                    if has_cases and case:
                        return case_matches(case)
                    return True
                if pos == "noun":
                    if not chk_pos_noun:
                        return False
                    if has_cases and case:
                        return case_matches(case)
                    return True
                if pos == "adjective":
                    if not chk_pos_adj:
                        return False
                    if has_cases and case:
                        return case_matches(case)
                    return True
                if pos == "pronoun":
                    if not chk_pos_pron:
                        return False
                    if has_cases and case:
                        return case_matches(case)
                    return True
                if pos == "verb":
                    if not chk_pos_verb:
                        return False
                    if has_verbs and vf:
                        return verb_form_matches(vf)
                    return True
                if pos == "adverb":
                    return chk_pos_adv
                return chk_pos_other

    # Применение фильтров
    filtered = []
    for idx, (c, m) in enumerate(zip(raw_results, raw_morphology)):
        if f_word and f_word.lower() not in c["word"].lower():
            continue
        if c["level"] not in table_active_levels:
            continue
        cand_status = c["status"]
        if cand_status == STATUS_NEW and not st_show_new:
            continue
        if cand_status == STATUS_FAVORITE and not st_show_fav:
            continue
        if cand_status == STATUS_HIDDEN and not st_show_hid:
            continue
        if st_hide_noise and is_noise_candidate(c, stop_prefixes):
            continue
        is_chain = bool(c.get("words") and len(c["words"]) > 1)
        if show_only_chains and not is_chain:
            continue
        if is_ru_supported:
            m_words = m.get("words", [])
            if m_words and not any(word_matches_morph_filters(w) for w in m_words):
                continue
        filtered.append((idx, c, m))

    if sort_mode == "По степени неслучайности (сначала редкие)":
        filtered.sort(key=lambda x: x[1].get("surprisal_score", 0.0), reverse=True)
    elif sort_mode == "По длине слова (сначала длинные)":
        filtered.sort(key=lambda x: get_candidate_letter_count(x[1]), reverse=True)

    # Заголовок таблицы и дискетка CSV inline (на мобильных дискетка скрыта через .acro-csv-desktop)
    visible_rows = [c for _, c, _ in filtered]
    b64_csv = base64.b64encode(make_csv_bytes(visible_rows)).decode()
    csv_href = f"data:text/csv;base64,{b64_csv}"
    
    findings_count = f"{len(filtered):,}".replace(",", " ")

    header_html = (
        f'<div style="display: flex; align-items: center; gap: 10px; margin-top: 14px; margin-bottom: 2px;">'
        f'<h4 style="margin: 0; padding: 0;">Таблица находок ({findings_count})</h4>'
        f'<a href="{csv_href}" download="acrofinder_findings.csv" class="acro-csv-desktop" '
        f'title="Скачать таблицу в CSV" style="text-decoration: none; font-size: 20px; line-height: 1; cursor: pointer;">💾</a>'
        f'</div>'
    )

    st.markdown(header_html, unsafe_allow_html=True)
    st.caption("Для выделенной находки под таблицей показывается подробная карточка.")

    # Автовыбор 1-й строки по умолчанию
    table_state = st.session_state.get("results_table", {})
    selected_rows = table_state.get("selection", {}).get("rows", [])
    if (not selected_rows or selected_rows[0] >= len(filtered)) and filtered:
        selected_rows = [0]
        st.session_state["results_table"] = {"selection": {"rows": [0], "columns": []}}

    current_sel_idx = selected_rows[0] if (selected_rows and selected_rows[0] < len(filtered)) else None
    target_cand = None
    target_morph = None
    if current_sel_idx is not None:
        target_orig_id = filtered[current_sel_idx][0]
        target_cand = raw_results[target_orig_id]
        target_morph = raw_morphology[target_orig_id]

    # Отрисовка таблицы
    if not filtered:
        st.info("Нет кандидатов, соответствующих выбранным критериям.")
    else:
        table_rows = []
        for orig_idx, c, _ in filtered:
            mark = "⭐" if c["status"] == STATUS_FAVORITE else ("🚫" if c["status"] == STATUS_HIDDEN else "")
            left_s = c["left_vicinity"][-6:] if len(c["left_vicinity"]) > 6 else c["left_vicinity"]
            right_s = c["right_vicinity"][:6]
            ctx_clean = " ".join(c["context"].split())
            if len(ctx_clean) > 85:
                ctx_clean = ctx_clean[:85] + "…"
            src_val = c.get("source_file") or ""
            if src_val.startswith(("http://", "https://")):
                src_display = src_val
            elif src_val in ("Ручной ввод", "Вставленный текст"):
                src_display = "Вставленный текст"
            else:
                src_display = Path(src_val).name if src_val else "Вставленный текст"
            row_item = {
                "_orig_id": orig_idx,
                "Метка": mark,
                "Слово / Фраза": c["word"].upper(),
                "Уровень": LEVEL_NAMES[c["level"]],
                "Контекст": ctx_clean,
                "Лента": f"…{left_s} [{c['word'].upper()}] {right_s}…",
                "Источник": src_display,
            }
            table_rows.append(row_item)

        st.dataframe(
            table_rows,
            use_container_width=True,
            hide_index=True,
            selection_mode="single-row",
            on_select="rerun",
            key="results_table",
            column_config={
                "_orig_id": None,
                "Метка": st.column_config.TextColumn("", width=40),
                "Слово / Фраза": st.column_config.TextColumn("Слово / Фраза", width="medium"),
                "Уровень": st.column_config.TextColumn("Уровень", width="small"),
                "Контекст": st.column_config.TextColumn("Контекст", width="large"),
                "Лента": st.column_config.TextColumn("Лента", width="medium"),
                "Источник": st.column_config.TextColumn("Источник", width="small"),
            },
        )

    # -------------------------------------------------------------------------
    # 9. НАВИГАЦИЯ И ДЕТАЛЬНАЯ КАРТОЧКА НАХОДКИ
    # -------------------------------------------------------------------------
    if target_cand is not None and current_sel_idx is not None and target_morph is not None:
        cand = target_cand
        morph = target_morph
        level_label = LEVEL_NAMES.get(cand["level"], cand["level"].capitalize())
        total_items = len(filtered)
        cand_uid = f"{cand['word']}_{cand['start_pos']}_{cand['level']}_{cand.get('source_file','')}"

        st.divider()

        # 1. Заголовок навигации
        st.markdown(
            f"<div style='text-align: center; font-size: 14px; color: #555; margin-bottom: 6px;'>"
            f"Находка <b>{current_sel_idx + 1}</b> из <b>{total_items}</b>"
            f"</div>",
            unsafe_allow_html=True,
        )

        # 2. Компактная панель навигации и действий
        has_prev = current_sel_idx > 0
        has_next = current_sel_idx < total_items - 1

        with st.container(key="acro_nav"):
            nav_c1, nav_c2, nav_c3, nav_c4, nav_c5 = st.columns(
                5,
                gap="small",
            )

            with nav_c1:
                st.button(
                    "←",
                    disabled=not has_prev,
                    help="Предыдущая находка",
                    use_container_width=True,
                    key="btn_prev_cand",
                    on_click=nav_to_candidate,
                    args=(current_sel_idx - 1,),
                )

            with nav_c2:
                if st.button(
                    "📢",
                    key="card_btn_loud",
                    help="Предложить находку в Музей акростихов",
                    use_container_width=True,
                ):
                    open_museum_dialog(cand, level_label)

            with nav_c3:
                fav_help = (
                    "Убрать из избранного"
                    if cand["status"] == STATUS_FAVORITE
                    else "В избранное"
                )
                if st.button(
                    "⭐",
                    key="card_btn_star",
                    help=fav_help,
                    use_container_width=True,
                ):
                    toggle_candidate_status(cand, STATUS_FAVORITE)
                    st.rerun()

            with nav_c4:
                hide_icon = (
                    "↩️" if cand["status"] == STATUS_HIDDEN else "🚫"
                )
                hide_help = (
                    "Показать (убрать из скрытых)"
                    if cand["status"] == STATUS_HIDDEN
                    else "Скрыть"
                )
                if st.button(
                    hide_icon,
                    key="card_btn_trash",
                    help=hide_help,
                    use_container_width=True,
                ):
                    toggle_candidate_status(cand, STATUS_HIDDEN)
                    st.rerun()

            with nav_c5:
                st.button(
                    "→",
                    disabled=not has_next,
                    help="Следующая находка",
                    use_container_width=True,
                    key="btn_next_cand",
                    on_click=nav_to_candidate,
                    args=(current_sel_idx + 1,),
                )

        # Горячие клавиши: стрелки влево и вправо
        components.html(
            """
            <script>
            (function() {
                try {
                    const pDoc = window.parent.document;
                    if (window.parent._acro_helpers_installed) return;
                    window.parent._acro_helpers_installed = true;

                    pDoc.addEventListener('keydown', function(e) {
                        const active = pDoc.activeElement;
                        const tag = active ? active.tagName.toUpperCase() : '';

                        if (
                            tag === 'INPUT' ||
                            tag === 'TEXTAREA' ||
                            (active && active.isContentEditable)
                        ) return;

                        let selector = null;
                        if (e.key === 'ArrowLeft') {
                            selector = '.st-key-btn_prev_cand button';
                        } else if (e.key === 'ArrowRight') {
                            selector = '.st-key-btn_next_cand button';
                        }

                        if (selector) {
                            const btn = pDoc.querySelector(selector);
                            if (btn && !btn.disabled) {
                                e.preventDefault();
                                btn.click();
                            }
                        }
                    });
                } catch (err) {}
            })();
            </script>
            """,
            height=0,
            width=0,
        )

        # Детальная карточка находки
        with st.container(border=True):
            status_icon = " ⭐" if cand["status"] == STATUS_FAVORITE else (" 🚫" if cand["status"] == STATUS_HIDDEN else "")
            st.markdown(
                f"<div style='font-size: 28px; font-weight: bold; color: #2e7d32; line-height: 1.2; margin-bottom: 2px;'>"
                f"{cand['word'].upper()}{status_icon}"
                f"</div>",
                unsafe_allow_html=True,
            )

            words_info = f"<b>Слов во фразе:</b> {len(cand['words'])}   ·   " if (cand.get("words") and len(cand["words"]) > 1) else ""
            total_letters = get_candidate_letter_count(cand)
            morph_parts = [format_morph_compact(w) for w in morph.get("words", [])]
            morph_parts = [p for p in morph_parts if p]
            morph_line = f"   ·   {' + '.join(morph_parts)}" if morph_parts else ""
            surprisal_val = cand.get("surprisal_score")
            surprisal_line = f"   ·   <b>Неслучайность:</b> {surprisal_val:.1f} бит" if (surprisal_val is not None and is_ru_supported) else ""

            st.markdown(
                f"<div style='margin-top: 4px; margin-bottom: 12px; font-size: 14px; color: #333;'>"
                f"{words_info}"
                f"<b>Букв:</b> {nominative_letters(total_letters)}   ·   "
                f"<b>Уровень:</b> {level_label}"
                f"{surprisal_line}"
                f"{morph_line}"
                f"</div>",
                unsafe_allow_html=True,
            )

            # Контекст находки
            st.markdown("#### Контекст находки")
            src_val = cand.get("source_file") or ""
            if src_val.startswith(("http://", "https://")):
                st.caption(f"Источник: [{src_val}]({src_val})")
            elif src_val in ("Ручной ввод", "Вставленный текст"):
                st.caption("Источник: Вставленный текст")
            elif src_val:
                st.caption(f"Источник: `{Path(src_val).name}`")

            raw_txt = st.session_state.search_texts.get(cand["source_file"])
            highlighted_html = highlight_candidate(raw_txt, cand) if raw_txt else None
            if highlighted_html:
                st.markdown(
                    f"<div style='background:#fdfdfd; color:#111; padding:14px 18px; border:1px solid #eee; "
                    f"border-left:4px solid #ff4b4b; border-radius:4px; line-height:1.6; font-size:15px; margin-top:8px;'>"
                    f"{highlighted_html}"
                    f"</div>",
                    unsafe_allow_html=True,
                )
            else:
                st.text(cand["context"])

            # Лента первых букв вокруг находки
            st.markdown("<div style='margin-top: 14px;'></div>", unsafe_allow_html=True)
            st.markdown(
                f"<b>Лента первых букв:</b> <span style='font-size: 13px; color: #666;'>(уровень {level_label})</span>",
                unsafe_allow_html=True,
            )
            st.markdown(
                f"<div style='font-family:monospace; font-size:14.5px; background:#1e1e1e; color:#eee; "
                f"padding:7px 12px; border-radius:5px; margin-top:4px;'>"
                f"<span style='color:#777;'>…{html.escape(cand['left_vicinity'])}</span> "
                f"<span style='background:#ff4b4b; color:#fff; padding:1px 5px; border-radius:3px; font-weight:bold;'>{html.escape(cand['word'].upper())}</span> "
                f"<span style='color:#777;'>{html.escape(cand['right_vicinity'])}…</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
            st.caption("Показаны соседние первые буквы справа и слева от находки.")

            # Всплывающее уведомление об успешной отправке
            if st.session_state.pop("toast_sent_success", False):
                st.toast("🎉 Находка успешно отправлена в Музей акростихов!", icon="✅")

            # Кнопка отправки в Музей акростихов
            st.markdown("<div style='margin-top: 16px;'></div>", unsafe_allow_html=True)
            if cand_uid in st.session_state.submitted_cand_uids:
                st.success("🎉 Эта находка уже отправлена в Музей акростихов.")
            else:
                if st.button(
                    "💡 Кажется, я нашёл что-то интересное! (Отправить в Музей)",
                    use_container_width=True,
                    key=f"btn_open_museum_{cand_uid}",
                ):
                    open_museum_dialog(cand, level_label)