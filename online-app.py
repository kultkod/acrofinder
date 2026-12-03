"""Онлайн-демонстрация Acrofinder для поиска акростихов и скрытых шифров."""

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
    st.session_state.pasted_text = load_preset_file("sample_ru.txt")
if "fetched_urls_input" not in st.session_state:
    st.session_state.fetched_urls_input = ""
if "fetched_items" not in st.session_state:
    st.session_state.fetched_items = []

# -----------------------------------------------------------------------------
# 4. ШАПКА И ИНФОРМАЦИОННЫЙ БЛОК
# -----------------------------------------------------------------------------
st.title("🔎 Acrofinder")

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
            <li>Загрузите один текст или папку с текстами</li>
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
# 5. БЛОК 1: ИСТОЧНИК ТЕКСТА
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown("#### 1. Источник текста")

    source_mode = st.radio(
        "Режим работы:",
        options=["Один текст", f"Корпус (до {MAX_CORPUS_FILES} файлов)"],
        horizontal=True,
        label_visibility="collapsed",
    )

    texts_to_process = []

    if source_mode == "Один текст":
        input_type = st.radio(
            "Способ ввода:",
            options=["Вставить текст", "Загрузить файл", "По ссылке (URL)"],
            horizontal=True,
        )

        if input_type == "Вставить текст":
            st.radio(
                "Готовые примеры:",
                options=[
                    "Известные акростихи",
                    "Преступление и наказание (сокращ.)",
                ],
                index=0,
                key="selected_preset",
                on_change=insert_selected_preset,
            )

            st.button(
                "Очистить окно ввода",
                on_click=clear_text_input,
            )

            text_area_val = st.text_area(
                "Вставьте текст для анализа:",
                key="pasted_text",
                placeholder="Вставьте сюда стихотворение или отрывок прозы...",
                height=180,
                max_chars=MAX_TEXT_AREA_CHARS,
                help=(
                    f"Максимальный объём прямого ввода: {MAX_TEXT_AREA_CHARS:,} символов. "
                    f"Для более крупных текстов используйте локальное приложение."
                ),
            )
            st.caption(f"Лимит прямого ввода: до {MAX_TEXT_AREA_CHARS:,} символов.")
            if text_area_val.strip():
                texts_to_process.append(("Вставленный текст", text_area_val))

        elif input_type == "Загрузить файл":
            uploaded_file = st.file_uploader(
                f"Выберите TXT-файл для исследования (до {MAX_FILE_SIZE_MB:.1f} МБ):",
                type=["txt"],
                help=f"Максимальный размер загружаемого файла — {MAX_FILE_SIZE_MB:.1f} МБ.",
            )
            if uploaded_file:
                if uploaded_file.size > MAX_FILE_SIZE_BYTES:
                    st.error(
                        f"Размер файла ({uploaded_file.size / (1024 * 1024):.2f} МБ) превышает "
                        f"допустимый лимит {MAX_FILE_SIZE_MB:.1f} МБ."
                    )
                else:
                    raw_bytes = uploaded_file.getvalue()
                    txt_decoded = decode_text(raw_bytes)
                    texts_to_process.append((uploaded_file.name, txt_decoded))
                    st.caption(f"Выбран файл: `{uploaded_file.name}` ({len(txt_decoded)} знаков)")

        elif input_type == "По ссылке (URL)":
            urls_raw = st.text_area(
                f"Адреса веб-страниц (до {MAX_URL_COUNT} ссылок, по одной на строку):",
                value=st.session_state.fetched_urls_input,
                placeholder="https://ru.wikisource.org/wiki/...\nhttps://ru.wikipedia.org/wiki/...",
                height=120,
                help=f"Вставьте до {MAX_URL_COUNT} прямых ссылок. Текст каждой ссылки будет извлечён и очищен.",
            )
            st.caption(f"Лимит: до {MAX_URL_COUNT} ссылок. Объём текста по каждой ссылке — до {MAX_FILE_SIZE_MB:.1f} МБ.")
            url_col1, _ = st.columns([1.8, 4.2])
            with url_col1:
                fetch_btn = st.button("Загрузить страницы", use_container_width=True)

            if fetch_btn and urls_raw.strip():
                raw_lines = [line.strip() for line in urls_raw.splitlines() if line.strip()]
                target_urls = raw_lines[:MAX_URL_COUNT]
                if len(raw_lines) > MAX_URL_COUNT:
                    st.warning(f"Указано {len(raw_lines)} ссылок. Будут обработаны только первые {MAX_URL_COUNT}.")

                fetched_results = []
                fetch_errors = []
                progress_bar_url = st.progress(0, text="Загрузка страниц...")
                for idx, single_url in enumerate(target_urls, start=1):
                    progress_bar_url.progress(
                        (idx - 1) / len(target_urls),
                        text=f"Загрузка {idx} из {len(target_urls)}: {single_url[:45]}...",
                    )
                    try:
                        extracted = fetch_text_from_url(single_url, max_bytes=MAX_FILE_SIZE_BYTES)
                        if not extracted:
                            fetch_errors.append(f"{single_url}: на странице не найдено печатного текста.")
                        else:
                            fetched_results.append((single_url, extracted))
                    except Exception as err:
                        fetch_errors.append(f"{single_url}: {err}")
                progress_bar_url.progress(1.0, text=f"Загрузка завершена: успешно {len(fetched_results)} из {len(target_urls)}.")
                st.session_state.fetched_urls_input = urls_raw
                st.session_state.fetched_items = fetched_results
                for err_msg in fetch_errors:
                    st.error(err_msg)

            if st.session_state.fetched_items:
                st.caption(f"Успешно подготовлено страниц: {len(st.session_state.fetched_items)}")
                for u_name, u_text in st.session_state.fetched_items:
                    texts_to_process.append((u_name, u_text))

    else:
        uploaded_corpus = st.file_uploader(
            f"Выберите до {MAX_CORPUS_FILES} TXT-файлов (до {MAX_FILE_SIZE_MB:.1f} МБ каждый):",
            type=["txt"],
            accept_multiple_files=True,
            help=f"Максимальный размер каждого файла — {MAX_FILE_SIZE_MB:.1f} МБ. Не более {MAX_CORPUS_FILES} файлов.",
        )
        st.caption(f"Сканируются загруженные TXT-файлы (до {MAX_CORPUS_FILES} файлов, каждый объёмом до {MAX_FILE_SIZE_MB:.1f} МБ).")

        if uploaded_corpus:
            if len(uploaded_corpus) > MAX_CORPUS_FILES:
                st.error(f"Превышен лимит: выбрано {len(uploaded_corpus)} файлов. Максимально допускается {MAX_CORPUS_FILES} файлов.")
            else:
                for uf in uploaded_corpus:
                    if uf.size > MAX_FILE_SIZE_BYTES:
                        st.error(
                            f"Файл «{uf.name}» ({uf.size / (1024 * 1024):.2f} МБ) превышает "
                            f"допустимый лимит {MAX_FILE_SIZE_MB:.1f} МБ."
                        )
                    else:
                        txt_decoded = decode_text(uf.getvalue())
                        texts_to_process.append((uf.name, txt_decoded))
                if texts_to_process:
                    st.caption(f"Готово к сканированию файлов: {len(texts_to_process)}")

# -----------------------------------------------------------------------------
# 6. БЛОК 2: ПАРАМЕТРЫ ПОИСКА
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown("#### 2. Параметры поиска")
    p_col1, p_col2 = st.columns(2)

    with p_col1:
        language = st.selectbox(
            "Язык словаря",
            options=["ru", "en"],
            format_func=lambda x: "Русский (ru)" if x == "ru" else "Английский (en)",
            help="Язык встроенного словаря. Чтобы сделать поиск на своём словаре, добавьте его в разделе «Пользовательский словарь»",
        )

        st.markdown("**Уровень поиска:**")
        lvl_word = st.checkbox(
            "Word",
            value=True,
            help="Поиск по первым буквам слов.\n\nПример:\n[Т]рактор [р]аздавил [у]снувшего [п]ьяницу → ТРУП.",
        )
        lvl_sent = st.checkbox(
            "Sentence",
            value=True,
            help="Поиск по первым буквам предложений.\n\nПример:\n[Х]орошая работа! [Е]ще, впрочем, не дочитал до конца. [Р]ад, что делали именно вы. [Н]адеюсь, вам понравилось. [Я] вот был приятно удивлён. → ХЕРНЯ.",
        )
        lvl_para = st.checkbox(
            "Paragraph",
            value=True,
            help="Поиск по первым буквам непустых строк (в стихах) или абзацев.\n\nПример:\n[Т]оржество!\n[Л]итавры грохочут\n[Е]динение в радости!\n[Н]арод ликует → ТЛЕН.",
        )

        chosen_levels = []
        if lvl_word:
            chosen_levels.append("word")
        if lvl_sent:
            chosen_levels.append("sentence")
        if lvl_para:
            chosen_levels.append("paragraph")

    with p_col2:
        min_len_val = st.number_input(
            "Минимальная длина слова",
            min_value=4,
            max_value=35,
            value=5,
            step=1,
        )
        max_len_options = ["Без ограничений"] + list(range(int(min_len_val), 36))
        max_len_choice = st.selectbox("Максимальная длина слова", options=max_len_options)
        max_len_val = None if max_len_choice == "Без ограничений" else int(max_len_choice)

    # РАСШИРЕННЫЕ НАСТРОЙКИ ПОИСКА
    with st.expander("🧩 Расширенные настройки поиска", expanded=False):
        w_start_sent = False
        w_within_sent = False
        s_start_line = False
        s_within_line = False

        if lvl_word or lvl_sent:
            st.markdown("##### 📐 Привязка к структуре текста")
            if lvl_word:
                st.caption("**Для уровня Word:**")
                w_start_sent = st.checkbox(
                    "Начинать только с первого слова предложения",
                    value=True,
                    help=(
                        "Первая буква акростиха обязательно должна совпадать с первым словом предложения.\n\n"
                        "✅ Примется:\n«[М]ама [и]щет [р]омашки» → МИР\n\n"
                        "❌ Отсеется:\n«Она сказала: [м]ама [и]щет [р]омашки» (находка начинается с 3-го слова предложения)."
                    ),
                )
                w_within_sent = st.checkbox(
                    "Не пересекать границу предложения",
                    value=False,
                    help=(
                        "Все слова акростиха или цепочки должны закончиться строго до знака конца предложения (точки, !, ? или переноса строки).\n\n"
                        "✅ Примется:\n«[М]ама [и]щет [р]омашки.» → МИР (все буквы внутри одного предложения)\n\n"
                        "❌ Отсеется:\n«[М]ама [и]дёт. [Р]омашки цветут.» (акростих разорван точкой на два предложения)."
                    ),
                )
            if lvl_sent:
                if lvl_word:
                    st.write("")
                st.caption("**Для уровня Sentence:**")
                s_start_line = st.checkbox(
                    "Начинать только с первого предложения строки",
                    value=True,
                    help=(
                        "Первое предложение акростиха обязательно должно стоять в самом начале своей строки (после \\n).\n\n"
                        "✅ Примется:\nС начала строки: «[М]ама спит. [И]ван читает...»\n\n"
                        "❌ Отсеется:\n«Солнце встало. [М]ама спит...» (находка начинается со 2-го предложения в строке)."
                    ),
                )
                s_within_line = st.checkbox(
                    "Не пересекать границу строки",
                    value=False,
                    help=(
                        "Все предложения акростиха должны располагаться в пределах одной строки (без переносов строк \\n между ними).\n\n"
                        "✅ Примется:\n«[М]ама спит. [И]ван читает. [Р]ассвет близко.» (все предложения на одной строке)\n\n"
                        "❌ Отсеется:\n«[М]ама спит. [И]ван читает.\\n[Р]ассвет близко.» (акростих перешёл через перенос строки)."
                    ),
                )
            st.divider()

        st.markdown(
            "##### 🔗 Акростихи из нескольких слов",
            help=(
                "Больше 1 — ищем последовательности первых букв, складывающиеся в 2 и более слов.\n\n"
                "Пример:\n"
                "[Т]рактор [р]аздавил [у]снувшего [п]ьяницу. [Т]ракторист [е]л [л]уковые [о]ладьи. → ТРУП ТЕЛО"
            ),
        )
        phrase_mode = st.radio(
            "Режим поиска фраз:",
            options=[
                "Искать только из 1 слова",
                "Искать также из нескольких слов",
                "Искать только из нескольких слов",
            ],
            index=0,
            horizontal=False,
            label_visibility="collapsed",
        )

    # ПОЛЬЗОВАТЕЛЬСКИЙ СЛОВАРЬ (ТОЛЬКО ВВОД СЛОВ С ЛИМИТОМ 100 СЛОВ)
    with st.expander("📚 Пользовательский словарь", expanded=False):
        custom_words_raw = st.text_input(
            "Пользовательские слова или имена (до 100 слов):",
            placeholder="Например: борис, набоков, пушкин",
            help=f"Введите слова через запятую или пробел (до {MAX_CUSTOM_WORDS} слов).",
        )
        custom_mode = st.radio(
            "Как использовать пользовательские слова?",
            options=["Добавить к выбранному словарю", "Искать только эти слова"],
            horizontal=True,
        )

    # СВОДКА ПАРАМЕТРОВ
    summary_items = []
    if not max_len_val:
        len_desc = f"от {genitive_letters(int(min_len_val))}"
    else:
        len_desc = f"от {min_len_val} до {genitive_letters(max_len_val)}"

    if phrase_mode == "Искать только из 1 слова":
        summary_items.append(f"• <b>Слова:</b> {len_desc}")
    elif phrase_mode == "Искать также из нескольких слов":
        summary_items.append(f"• <b>Слова и фразы:</b> одиночные слова и цепочки из 2–3 слов ({len_desc})")
    else:
        summary_items.append(f"• <b>Фразы:</b> только цепочки из 2–3 слов ({len_desc})")

    if chosen_levels:
        lvls_desc = ", ".join(LEVEL_NAMES[l] for l in chosen_levels)
        summary_items.append(f"• <b>Уровни поиска:</b> {lvls_desc}")
    else:
        summary_items.append("• <b>Уровни поиска:</b> <span style='color:#e53935;'>не выбран ни один уровень</span>")

    has_custom_words = bool(custom_words_raw.strip())
    if custom_mode == "Искать только эти слова" and has_custom_words:
        dict_summary = "только пользовательские слова"
    elif has_custom_words:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'}) + пользовательские слова"
    else:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'})"
    summary_items.append(f"• <b>Словарь:</b> {dict_summary}")

    struct_rules = []
    if lvl_word and w_start_sent:
        struct_rules.append("Word: только с первого слова предложения")
    if lvl_word and w_within_sent:
        struct_rules.append("Word: не пересекать границу предложения")
    if lvl_sent and s_start_line:
        struct_rules.append("Sentence: только с первого предложения строки")
    if lvl_sent and s_within_line:
        struct_rules.append("Sentence: не пересекать границу строки")
    if struct_rules:
        summary_items.append(f"• <b>Привязка к структуре:</b> {'; '.join(struct_rules)}")

    summary_html = "".join(f"<div style='margin-bottom: 2px;'>{item}</div>" for item in summary_items)
    st.markdown(
        f"""
        <div style="background-color: rgba(128, 128, 128, 0.08); border: 1px solid rgba(128, 128, 128, 0.2); 
                    border-radius: 6px; padding: 10px 14px; margin-top: 14px; margin-bottom: 12px; font-size: 13.5px; line-height: 1.5;">
            <div style="font-weight: 600; margin-bottom: 4px; opacity: 0.85; text-transform: uppercase; font-size: 11px; letter-spacing: 0.5px;">Будем искать:</div>
            {summary_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    btn_start = st.button("Начать поиск", type="primary", use_container_width=True)

# -----------------------------------------------------------------------------
# 7. ЛОГИКА СКАНИРОВАНИЯ
# -----------------------------------------------------------------------------
if btn_start:
    try:
        if not chosen_levels:
            raise ValueError("Выберите хотя бы один уровень поиска (Word, Sentence или Paragraph).")

        custom_words = parse_custom_words(custom_words_raw)

        # Проверка лимита количества пользовательских слов
        if len(custom_words) > MAX_CUSTOM_WORDS:
            raise ValueError(
                f"Превышен лимит пользовательских слов: указано {len(custom_words)}, "
                f"максимум допускается {MAX_CUSTOM_WORDS} слов."
            )

        # Валидация языка для введённых слов
        if custom_words:
            if language == "ru":
                non_ru = [w for w in custom_words if re.search(r"[^а-яё\-]", w, re.IGNORECASE)]
                if non_ru:
                    raise ValueError(
                        f"Выбран русский словарь, но в пользовательских словах обнаружены нерусские символы: "
                        f"{', '.join(f'«{w}»' for w in non_ru)}. Пожалуйста, используйте слова на русском языке."
                    )
            elif language == "en":
                non_en = [w for w in custom_words if re.search(r"[^a-z\-]", w, re.IGNORECASE)]
                if non_en:
                    raise ValueError(
                        f"Выбран английский словарь, но в пользовательских словах обнаружены неанглийские символы: "
                        f"{', '.join(f'«{w}»' for w in non_en)}. Пожалуйста, используйте слова на английском языке."
                    )

        if custom_mode == "Искать только эти слова":
            if not custom_words:
                raise ValueError("Выбран поиск только пользовательских слов, но поле со словами не заполнено.")
            out_of_range_words = []
            for w in custom_words:
                w_len = len(w)
                if w_len < min_len_val or (max_len_val is not None and w_len > max_len_val):
                    out_of_range_words.append(f'«{w}» (длина: {w_len})')
            if out_of_range_words:
                range_str = f"от {min_len_val} до {max_len_val} букв" if max_len_val else f"от {min_len_val} букв"
                raise ValueError(
                    f"Пользовательские слова не попадают в заданный диапазон длины "
                    f"(диапазон поиска: {range_str}, а слова {', '.join(out_of_range_words)} вне диапазона)."
                )

        with st.spinner("Подготавливаем словарь..."):
            if custom_mode == "Искать только эти слова":
                active_dict = prepare_dictionary(custom_words)
                dict_desc = "Пользовательские слова"
            elif custom_words:
                base_dict = resolve_dictionary(language)
                active_dict = prepare_dictionary(base_dict.words | frozenset(custom_words))
                dict_desc = f"Встроенный {language.upper()} + пользовательские слова"
            else:
                active_dict = resolve_dictionary(language)
                dict_desc = f"Встроенный {language.upper()}"

        if not texts_to_process:
            raise ValueError("Нет текста для анализа! Укажите файл или вставьте текст.")

        if phrase_mode == "Искать только из 1 слова":
            target_word_counts = [1]
        elif phrase_mode == "Искать также из нескольких слов":
            target_word_counts = [1, 2, 3]
        else:
            target_word_counts = [2, 3]

        all_candidates = []
        text_store = {}
        total_items = len(texts_to_process)
        progress_bar = st.progress(0, text="Подготовка к сканированию...")
        counter_line = st.empty()

        for idx, (src_name, text_content) in enumerate(texts_to_process, start=1):
            progress_bar.progress(
                (idx - 1) / total_items,
                text=f"Сканирование {idx} из {total_items}: {Path(src_name).name}",
            )
            counter_line.markdown(f"🔍 **Найдено кандидатов:** {len(all_candidates)}")

            for target_wc in target_word_counts:
                cands = find_acrostics(
                    text=text_content,
                    dictionary=active_dict,
                    levels=chosen_levels,
                    min_len=int(min_len_val),
                    max_len=max_len_val,
                    vicinity_size=VICINITY_SIZE,
                    words_count=target_wc,
                    max_gap=0,
                    word_start_at_sentence=w_start_sent,
                    word_within_sentence=w_within_sent,
                    sentence_start_at_line=s_start_line,
                    sentence_within_line=s_within_line,
                )
                for c in cands:
                    c["source_file"] = src_name
                    c["status"] = STATUS_NEW
                all_candidates.extend(cands)
            text_store[src_name] = text_content

        progress_bar.progress(1.0, text="Поиск завершён! Выполняем морфологический анализ...")

        can_run_morph = (language == "ru")
        if can_run_morph:
            with st.spinner("Проводим морфологический анализ находок..."):
                morph_analyses = analyze_candidates(all_candidates)
        else:
            morph_analyses = [{"words": []} for _ in all_candidates]

        counter_line.markdown(f"🎉 **Всего найдено кандидатов:** {len(all_candidates)}")
        if "results_table" in st.session_state:
            del st.session_state["results_table"]

        st.session_state.search_results = all_candidates
        st.session_state.search_morphology = morph_analyses
        st.session_state.search_texts = text_store
        st.session_state.search_meta = {
            "mode": f"Корпус (до {MAX_CORPUS_FILES} файлов)" if source_mode == f"Корпус (до {MAX_CORPUS_FILES} файлов)" else "Один текст",
            "total_texts": total_items,
            "language": language,
            "dict_desc": dict_desc,
            "levels": list(chosen_levels),
            "min_len": int(min_len_val),
            "max_len": max_len_val,
            "phrase_mode": phrase_mode,
            "word_start_at_sentence": w_start_sent,
            "word_within_sentence": w_within_sent,
            "sentence_start_at_line": s_start_line,
            "sentence_within_line": s_within_line,
        }
        st.rerun()
    except Exception as exc:
        st.error(f"Ошибка поиска: {exc}")

# -----------------------------------------------------------------------------
# 8. РЕЗУЛЬТАТЫ И СВОДКА ПОИСКА
# -----------------------------------------------------------------------------
raw_results = st.session_state.search_results
raw_morphology = st.session_state.search_morphology

if raw_results is not None and raw_morphology is not None:
    st.markdown("---")
    meta = st.session_state.search_meta
    level_order = ["paragraph", "sentence", "word"]
    sorted_levels = sorted(meta["levels"], key=lambda l: level_order.index(l) if l in level_order else 99)
    levels_repr = ", ".join(LEVEL_NAMES[l] for l in sorted_levels)

    if not meta.get("max_len"):
        len_repr = f"от {genitive_letters(meta['min_len'])}"
    else:
        len_repr = f"от {meta['min_len']} до {genitive_letters(meta['max_len'])}"

    boundary_options = []
    if meta.get("word_start_at_sentence"):
        boundary_options.append("Начинать только с первого слова предложения (Word)")
    if meta.get("word_within_sentence"):
        boundary_options.append("Не пересекать границу предложения (Word)")
    if meta.get("sentence_start_at_line"):
        boundary_options.append("Начинать только с первого предложения строки (Sentence)")
    if meta.get("sentence_within_line"):
        boundary_options.append("Не пересекать границу строки (Sentence)")

    total_txts = meta.get("total_texts", 1)
    if total_txts % 10 == 1 and total_txts % 100 != 11:
        txt_word = f"{total_txts} текст"
    elif 2 <= total_txts % 10 <= 4 and not (12 <= total_txts % 100 <= 14):
        txt_word = f"{total_txts} текста"
    else:
        txt_word = f"{total_txts} текстов"

    table_rows = [
        ("Уровни поиска", html.escape(levels_repr)),
        ("Длина слов", html.escape(len_repr)),
    ]
    p_mode = meta.get("phrase_mode", "Искать только из 1 слова")
    if p_mode != "Искать только из 1 слова":
        table_rows.append(("Слов во фразе", "от 2 до 3 слов (без пропуска букв)"))

    table_rows.append(("Словарь", html.escape(meta.get("dict_desc", ""))))
    if boundary_options:
        boundary_html = "".join(
            f"<div style='margin-bottom: 2px;'>• {html.escape(opt)}</div>"
            for opt in boundary_options
        )
        table_rows.append(("Структура", boundary_html))

    rows_html = "".join(
        f'<tr style="border-bottom: 1px solid rgba(128, 128, 128, 0.18);">'
        f'<td style="width: 135px; padding: 4px 12px 4px 0; opacity: 0.65; font-weight: 500; vertical-align: top; white-space: nowrap;">{cat}</td>'
        f'<td style="padding: 4px 0; font-weight: 500; vertical-align: top;">{val}</td>'
        f'</tr>'
        for cat, val in table_rows
    )
    table_html = (
        f'<table style="width: 100%; border-collapse: collapse; font-size: 13.5px; line-height: 1.42; margin-top: 2px;">'
        f'<tbody>{rows_html}</tbody>'
        f'</table>'
    )

    with st.container(border=True):
        st.markdown(
            "<div style='font-size: 11px; font-weight: 700; text-transform: uppercase; "
            "letter-spacing: 0.6px; opacity: 0.6; margin-bottom: 8px;'>"
            "Параметры выполненного поиска</div>",
            unsafe_allow_html=True,
        )
        col_kpi, col_tbl = st.columns([1, 2.7], gap="large")
        with col_kpi:
            st.metric(
                label="Найдено кандидатов",
                value=f"{len(raw_results):,}".replace(",", " "),
            )
            st.caption(f"📁 **{txt_word}** ({meta.get('mode', '').lower()})")
        with col_tbl:
            st.markdown(table_html, unsafe_allow_html=True)

    # -------------------------------------------------------------------------
    # 9. УПРАВЛЕНИЕ ТАБЛИЦЕЙ И ДЕЙСТВИЯ (СТРУКТУРА APP.PY)
    # -------------------------------------------------------------------------
    st.markdown("#### Таблица кандидатов")
    with st.container(border=True):
        tb_col1, tb_col2, tb_col3 = st.columns([2.3, 1.3, 1.8])

        is_ru_supported = (meta.get("language") == "ru")

        with tb_col1:
            if is_ru_supported:
                sort_options = [
                    "По степени неслучайности (сначала редкие)",
                    "По длине слова (сначала длинные)",
                ]
            else:
                sort_options = [
                    "По длине слова (сначала длинные)",
                ]

            sort_mode = st.selectbox(
                "Сортировка:",
                options=sort_options,
                help=(
                    "Сортировка по степени неслучайности оценивает математическую вероятность "
                    "случайного появления букв по законам языка. Чем выше оценка (в битах), "
                    "тем менее вероятно случайное выпадение сочетания букв."
                ),
            )
            f_word = st.text_input("Искать слово:", placeholder="Слово или его часть...")

        with tb_col2:
            st.markdown("**Показывать только (уровень):**")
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

        with tb_col3:
            st.markdown("**Показывать только (статус):**")
            st_show_new = st.checkbox("Без статуса", value=True, key="st_show_new")
            st_show_fav = st.checkbox("⭐ Избранное", value=True, key="st_show_fav")
            st_show_hid = st.checkbox("🚫 Скрытое", value=False, key="st_show_hid")

            st_hide_noise = False
            if is_ru_supported:
                st_hide_noise = st.checkbox(
                    "Скрыть стоп-слова",
                    value=False,
                    key="st_hide_noise",
                    help='Скрыть высокочастотные слова, которые чаще всего являются случайным совпадениями (260 слов типа "вопрос", "поспи", "понос" и др.)',
                )

            show_only_chains = False
            if meta.get("phrase_mode") != "Искать только из 1 слова":
                show_only_chains = st.checkbox("🔗 Только фразы (>1 слова)", value=False, key="tbl_only_chains")

        # МОРФОЛОГИЯ (РАСКРЫВАЮЩИЙСЯ БЛОК)
        if is_ru_supported:
            with st.expander("Морфология", expanded=False):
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

        stop_prefixes = load_stop_prefixes() if is_ru_supported else frozenset()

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

        table_state = st.session_state.get("results_table", {})
        selected_rows = table_state.get("selection", {}).get("rows", [])
        current_sel_idx = None
        target_cand = None
        target_morph = None

        if selected_rows and selected_rows[0] < len(filtered):
            current_sel_idx = selected_rows[0]
            target_orig_id = filtered[current_sel_idx][0]
            target_cand = raw_results[target_orig_id]
            target_morph = raw_morphology[target_orig_id]

        st.divider()
        act_col, dl_col = st.columns([3.2, 2.0])
        with act_col:
            if target_cand is not None:
                st.markdown(f"**Действия с «{target_cand['word'].upper()}»:**")
                btn_fav_lbl = "⭐ Убрать из избранного" if target_cand["status"] == STATUS_FAVORITE else "⭐ В избранное"
                btn_hide_lbl = "↩️ Показать" if target_cand["status"] == STATUS_HIDDEN else "🚫 Скрыть"

                b1, b2, _ = st.columns([1.8, 1.4, 1.6])
                with b1:
                    if st.button(btn_fav_lbl, key="box_btn_fav", use_container_width=True):
                        toggle_candidate_status(target_cand, STATUS_FAVORITE)
                        st.rerun()
                with b2:
                    if st.button(btn_hide_lbl, key="box_btn_hide", use_container_width=True):
                        toggle_candidate_status(target_cand, STATUS_HIDDEN)
                        st.rerun()
            else:
                st.caption("ℹ️ Выделите строку в таблице ниже для быстрых действий с кандидатом.")

        with dl_col:
            st.write("")
            if filtered:
                visible_rows = [c for _, c, _ in filtered]
                st.download_button(
                    label=f"💾 Скачать таблицу в CSV ({len(visible_rows)})",
                    data=make_csv_bytes(visible_rows),
                    file_name="acrofinder_filtered.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

    # -------------------------------------------------------------------------
    # 10. ТАБЛИЦА
    # -------------------------------------------------------------------------
    st.caption("Выделите любую строку таблицы, чтобы открыть детальную карточку находки:")
    with st.spinner("Поиск завершён. Подготавливаем таблицу кандидатов..."):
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
                elif src_val and "Корпус" in meta["mode"]:
                    src_display = Path(src_val).name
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
    # 11. ДЕТАЛЬНАЯ КАРТОЧКА НАХОДКИ И НАВИГАЦИЯ СТРЕЛКАМИ
    # -------------------------------------------------------------------------
    if target_cand is not None and current_sel_idx is not None and target_morph is not None:
        cand = target_cand
        morph = target_morph
        level_label = LEVEL_NAMES.get(cand["level"], cand["level"].capitalize())
        total_items = len(filtered)

        st.divider()
        nav_col1, nav_col2, nav_col3 = st.columns([1.6, 2.0, 1.6])
        has_prev = current_sel_idx > 0
        has_next = current_sel_idx < total_items - 1

        with nav_col1:
            st.button(
                "← Предыдущий",
                disabled=not has_prev,
                use_container_width=True,
                key="btn_prev_cand",
                on_click=nav_to_candidate,
                args=(current_sel_idx - 1,),
            )
        with nav_col2:
            st.markdown(
                f"<div style='text-align: center; font-size: 14px; color: #555; padding-top: 6px;'>"
                f"Кандидат <b>{current_sel_idx + 1}</b> из <b>{total_items}</b>"
                f"</div>",
                unsafe_allow_html=True,
            )
        with nav_col3:
            st.button(
                "Следующий →",
                disabled=not has_next,
                use_container_width=True,
                key="btn_next_cand",
                on_click=nav_to_candidate,
                args=(current_sel_idx + 1,),
            )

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
                        if (tag === 'INPUT' || tag === 'TEXTAREA' || (active && active.isContentEditable)) {
                            return;
                        }
                        if (e.key === 'ArrowLeft') {
                            const btns = Array.from(pDoc.querySelectorAll('button'));
                            const prevBtn = btns.find(b => b.innerText && b.innerText.includes('Предыдущий') && !b.disabled);
                            if (prevBtn) {
                                e.preventDefault();
                                prevBtn.click();
                            }
                        } else if (e.key === 'ArrowRight') {
                            const btns = Array.from(pDoc.querySelectorAll('button'));
                            const nextBtn = btns.find(b => b.innerText && b.innerText.includes('Следующий') && !b.disabled);
                            if (nextBtn) {
                                e.preventDefault();
                                nextBtn.click();
                            }
                        }
                    });
                    pDoc.addEventListener('touchstart', function(e) {
                        const target = e.target.closest('[data-testid="stTooltipIcon"], [data-testid="stTooltipHoverTarget"]');
                        if (target) {
                            target.focus();
                        }
                    }, {passive: true});
                } catch(err) {}
            })();
            </script>
            """,
            height=0,
            width=0,
        )

        with st.container(border=True):
            card_top_l, card_top_r = st.columns([3.8, 1.4])
            status_icon = ""
            if cand["status"] == STATUS_FAVORITE:
                status_icon = " ⭐"
            elif cand["status"] == STATUS_HIDDEN:
                status_icon = " 🚫"

            with card_top_l:
                st.markdown(
                    f"""
                    <div style="font-size: 12px; color: #777; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 2px;">
                        Детальная карточка находки
                    </div>
                    <div style="font-size: 28px; font-weight: bold; color: #2e7d32; line-height: 1.2;">
                        {cand['word'].upper()}{status_icon}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            with card_top_r:
                btn_c1, btn_c2, btn_c3 = st.columns(3)
                with btn_c1:
                    fav_help = "Убрать из избранного" if cand["status"] == STATUS_FAVORITE else "В избранное"
                    if st.button("⭐", key="card_btn_star", help=fav_help, use_container_width=True):
                        toggle_candidate_status(cand, STATUS_FAVORITE)
                        st.rerun()
                with btn_c2:
                    hide_icon = "↩️" if cand["status"] == STATUS_HIDDEN else "🚫"
                    hide_help = "Показать (убрать из скрытых)" if cand["status"] == STATUS_HIDDEN else "Скрыть"
                    if st.button(hide_icon, key="card_btn_trash", help=hide_help, use_container_width=True):
                        toggle_candidate_status(cand, STATUS_HIDDEN)
                        st.rerun()
                with btn_c3:
                    show_submit = st.button("📮", key="card_btn_send", help="Прислать интересную находку автору", use_container_width=True)

            # Формирование шаблона отправки письма автору
            if st.session_state.get("show_send_box", False) or show_submit:
                st.session_state.show_send_box = True
                with st.expander("📮 Отправить находку автору проекта", expanded=True):
                    surprisal_str = f"{cand.get('surprisal_score', 0):.1f} бит" if is_ru_supported else "не оценивалось"
                    mail_subject = f"Находка Acrofinder: {cand['word'].upper()}"
                    mail_body = (
                        f"Привет! Нашёл интересный акростих через Acrofinder:\n\n"
                        f"• Слово / фраза: {cand['word'].upper()}\n"
                        f"• Уровень: {level_label}\n"
                        f"• Оценка неслучайности: {surprisal_str}\n"
                        f"• Источник: {cand.get('source_file') or 'Вставленный текст'}\n\n"
                        f"Контекст:\n{cand.get('context', '')}\n\n"
                        f"Лента букв:\n…{cand.get('left_vicinity', '')} [{cand['word'].upper()}] {cand.get('right_vicinity', '')}…\n\n"
                        f"Комментарий (почему это интересно):\n"
                    )
                    encoded_subject = urllib.parse.quote(mail_subject)
                    encoded_body = urllib.parse.quote(mail_body)
                    mailto_url = f"mailto:{AUTHOR_EMAIL}?subject={encoded_subject}&body={encoded_body}"

                    st.markdown(
                        f"Если вы нашли необычное совпадение или реальный скрытый шифр, "
                        f"отправьте его в коллекцию проекта на почту <b>{AUTHOR_EMAIL}</b>:",
                        unsafe_allow_html=True,
                    )
                    st.link_button("✉️ Открыть почтовую программу с готовым письмом", url=mailto_url, use_container_width=True)
                    if st.button("Закрыть окно отправки", key="btn_close_send"):
                        st.session_state.show_send_box = False
                        st.rerun()

            words_info = ""
            if cand.get("words") and len(cand["words"]) > 1:
                words_info = f"<b>Слов во фразе:</b> {len(cand['words'])}   ·   "
            total_letters = get_candidate_letter_count(cand)

            morph_parts = [format_morph_compact(w) for w in morph.get("words", [])]
            morph_parts = [p for p in morph_parts if p]
            morph_line = f"   ·   {' + '.join(morph_parts)}" if morph_parts else ""

            surprisal_val = cand.get("surprisal_score")
            surprisal_line = f"   ·   <b>Неслучайность:</b> {surprisal_val:.1f} бит" if (surprisal_val is not None and is_ru_supported) else ""

            st.markdown(
                f"<div style='margin-top: 6px; margin-bottom: 12px; font-size: 14px; color: #333;'>"
                f"{words_info}"
                f"<b>Букв:</b> {nominative_letters(total_letters)}   ·   "
                f"<b>Уровень:</b> {level_label}"
                f"{surprisal_line}"
                f"{morph_line}"
                f"</div>",
                unsafe_allow_html=True,
            )

            # 1. Контекст находки
            st.markdown("#### Контекст находки")
            src_val = cand.get("source_file") or ""
            if src_val.startswith(("http://", "https://")):
                st.caption(f"Источник: [{src_val}]({src_val})")
            elif src_val in ("Ручной ввод", "Вставленный текст"):
                st.caption("Источник: Вставленный текст")
            elif src_val:
                st.caption(f"Источник: `{Path(src_val).name}`")

            raw_txt = st.session_state.search_texts.get(cand["source_file"])
            highlighted_html = None
            if raw_txt:
                highlighted_html = highlight_candidate(raw_txt, cand)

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

            # 2. Лента первых букв вокруг находки
            st.markdown("<br>", unsafe_allow_html=True)
            st.markdown(f"#### Лента первых букв вокруг находки (уровень {level_label})")
            st.markdown(
                f"<div style='font-family:monospace; font-size:16px; background:#1e1e1e; color:#eee; "
                f"padding:10px 14px; border-radius:6px; margin-top:6px;'>"
                f"<span style='color:#777;'>…{html.escape(cand['left_vicinity'])}</span> "
                f"<span style='background:#ff4b4b; color:#fff; padding:2px 6px; border-radius:4px; font-weight:bold;'>{html.escape(cand['word'].upper())}</span> "
                f"<span style='color:#777;'>{html.escape(cand['right_vicinity'])}…</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
            st.caption("Показаны первые буквы единиц текста до находки и после неё.")
