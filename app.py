"""Локальное исследовательское приложение Acrofinder Workstation."""

import csv
import html
from html.parser import HTMLParser
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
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
from acrofinder.scanner import (
    DICTS_DIR,
    extract_sequence,
    prepare_dictionary,
    resolve_dictionary,
)

# -----------------------------------------------------------------------------
# 1. КОНФИГУРАЦИЯ СТРАНИЦЫ И СТИЛИ
# -----------------------------------------------------------------------------
st.set_page_config(
    page_title="Acrofinder Workstation",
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
        /* Убираем обрезание текста у чекбоксов */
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

# Ограничения на объём текста
MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
MAX_TEXT_AREA_CHARS = 1_000_000

CSV_FIELDS = [
    "word",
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


def fetch_text_from_url(url: str, timeout: int = 15) -> str:
    """Загружает страницу по URL и извлекает очищенный текст."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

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
    with urllib.request.urlopen(req, timeout=timeout) as response:
        content_type = response.headers.get_content_charset()
        raw_bytes = response.read()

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


def open_system_folder_picker():
    """Открывает системный проводник для выбора директории."""
    root = None
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.wm_attributes("-topmost", 1)
        folder = filedialog.askdirectory(title="Выберите папку с текстами", parent=root)
        return folder
    except Exception as exc:
        raise RuntimeError("Не удалось открыть окно выбора папки. Введите путь вручную.") from exc
    finally:
        if root is not None:
            root.destroy()


def open_file_in_editor(file_path):
    """Открывает текстовый файл в стандартной программе операционной системы."""
    path = Path(file_path)
    if not path.is_file():
        st.error(f"Файл не найден: {path}")
        return

    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))
        elif sys.platform.startswith("darwin"):
            subprocess.run(["open", str(path)], check=True)
        else:
            subprocess.run(["xdg-open", str(path)], check=True)
    except Exception as exc:
        st.error(f"Не удалось открыть файл: {exc}")


def decode_text(raw_bytes):
    """Декодирует текст в UTF-8 или CP1251."""
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1251", errors="replace")


def read_text_file(path):
    """Читает TXT-файл в UTF-8 или CP1251."""
    return decode_text(Path(path).read_bytes())


def parse_custom_words(value):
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


@st.cache_data
def load_builtin_ranks(lang: str):
    """Загружает исходный частотный порядок слов встроенного словаря."""
    path = DICTS_DIR / f"words_{lang}.txt"
    ranks = {}
    if path.is_file():
        with path.open(encoding="utf-8-sig") as f:
            for idx, line in enumerate(f):
                w = line.strip().lower()
                if w and w not in ranks:
                    ranks[w] = idx
    return ranks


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
    return len(re.sub(r"[^A-Za-zА-Яа-яЁё]", "", candidate["word"]))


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
if "search_texts" not in st.session_state:
    st.session_state.search_texts = {}
if "search_meta" not in st.session_state:
    st.session_state.search_meta = {}
if "selected_folder" not in st.session_state:
    st.session_state.selected_folder = ""
if "pasted_text" not in st.session_state:
    st.session_state.pasted_text = ""
if "fetched_url" not in st.session_state:
    st.session_state.fetched_url = ""
if "fetched_text" not in st.session_state:
    st.session_state.fetched_text = ""

# -----------------------------------------------------------------------------
# 4. ШАПКА И ИНФОРМАЦИОННЫЙ БЛОК
# -----------------------------------------------------------------------------
st.title("🔎 Acrofinder")

st.markdown(
    """
    <div style="border: 1px solid #e9ecef; border-radius: 8px; 
                padding: 12px 18px; margin-bottom: 22px; font-size: 14px; line-height: 1.5;">
        <b>Acrofinder</b> ищет возможные скрытые слова по первым буквам слов, предложений или строк.
        <br><br>
        <b>Как пользоваться утилитой</b>
        <br>
        <ul>
        <li> Загрузите один текст или папку с текстами
        <li> Настройте параметры поиска (для начала можно использовать стандартные параметры) 
        <li> Когда поиск завершится, вы увидите таблицу найденных акростихов
        <li> Выделите строку в таблице, чтобы увидеть детальную информацию о находке
        <li> Случайные совпадения можно скрыть, а понравившиеся находки добавить в избранное
        </ul> 
        <b>Как уменьшить число случайных акростихов</b>
        <br>
        <ul>
        <li> Используйте продвинутые настройки для фильтрации
        <li> Сортируйте таблицу результатов по частотности или по размеру акростиха
        </ul>
        <b>Что такое уровни поиска</b>
        <br>
        <ul>
        <li> <b>Word</b> — поиск по первым буквам <i>каждого слова в предложении</i>
        <li> <b>Sentence</b> — поиск по первым буквам <i>первых слов предложений</i>
        <li> <b>Paragraph</b> — поиск по первым буквам <i>первых слов в абзацах</i> (для стихов — в строках).
        </ul>
        <div style="margin-top: 10px;">
        <b>Ссылки</b>
        <br>
        <a href="https://github.com/kultkod/acrofinder" target="_blank" rel="noopener noreferrer" style="text-decoration:none; margin-right: 18px;">🫳 Репозиторий на GitHub</a>
        <br>
        <a href="https://sysblok.ru/philology/chto-takoe-akrostih-i-kak-najti-zashifrovannye-poslanija-v-tekste/" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">✌️ Статья на «Системном Блоке»</a>
        <br>
        <a href="https://kultkod.xyz/" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">🤌 Мой сайт</a> / <a href="https://t.me/chwzh" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">мой канал</a>
        </div>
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
        options=["Один текст", "Корпус (папка с текстами)"],
        horizontal=True,
        label_visibility="collapsed",
    )

    texts_to_process = []

    if source_mode == "Один текст":
        input_type = st.radio(
            "Способ ввода:",
            options=["Загрузить файл", "Вставить текст", "По ссылке (URL)"],
            horizontal=True,
        )

        if input_type == "Загрузить файл":
            uploaded_file = st.file_uploader(
                "Выберите TXT-файл для исследования (до 10 МБ):",
                type=["txt"],
                help="Максимальный размер загружаемого файла — 10 МБ.",
            )
            if uploaded_file:
                if uploaded_file.size > MAX_FILE_SIZE_BYTES:
                    st.error(
                        f"Размер файла ({uploaded_file.size / (1024 * 1024):.1f} МБ) превышает "
                        f"допустимый лимит {MAX_FILE_SIZE_MB} МБ."
                    )
                else:
                    raw_bytes = uploaded_file.getvalue()
                    txt_decoded = decode_text(raw_bytes)
                    texts_to_process.append((uploaded_file.name, txt_decoded))
                    st.caption(f"Выбран файл: `{uploaded_file.name}` ({len(txt_decoded)} знаков)")

        elif input_type == "Вставить текст":
            text_area_val = st.text_area(
                "Вставьте текст для анализа:",
                value=st.session_state.pasted_text,
                placeholder="Вставьте сюда стихотворение или отрывок прозы...",
                height=180,
                max_chars=MAX_TEXT_AREA_CHARS,
                help=(
                    f"Максимальный объём прямого ввода: {MAX_TEXT_AREA_CHARS:,} символов (около 1 МБ текста). "
                    f"Для более крупных текстов используйте загрузку файла или режим корпуса."
                ),
            )
            st.session_state.pasted_text = text_area_val
            st.caption("Лимит прямого ввода: до 1 000 000 символов (~1 МБ текста).")
            if text_area_val.strip():
                texts_to_process.append(("Ручной ввод", text_area_val))

        elif input_type == "По ссылке (URL)":
            url_input = st.text_input(
                "Адрес веб-страницы:",
                value=st.session_state.fetched_url,
                placeholder="https://ru.wikisource.org/wiki/...",
                help="Поддерживаются веб-страницы открытых библиотек, Викитеки и других сайтов.",
            )
            url_col1, url_col2 = st.columns([1.5, 4.5])
            with url_col1:
                fetch_btn = st.button("Загрузить текст", use_container_width=True)

            if fetch_btn and url_input.strip():
                with st.spinner("Загружаем страницу и извлекаем текст..."):
                    try:
                        extracted = fetch_text_from_url(url_input.strip())
                        if not extracted:
                            st.warning("На странице не найдено печатного текста.")
                        else:
                            st.session_state.fetched_url = url_input.strip()
                            st.session_state.fetched_text = extracted
                    except urllib.error.HTTPError as err:
                        st.error(f"Не удалось открыть страницу (HTTP-ошибка {err.code}: {err.reason}).")
                    except urllib.error.URLError as err:
                        st.error(f"Ошибка подключения к сайту: {err.reason}")
                    except Exception as exc:
                        st.error(f"Не удалось извлечь текст: {exc}")

            if st.session_state.fetched_text and st.session_state.fetched_url == url_input.strip():
                extracted_text = st.session_state.fetched_text
                texts_to_process.append((url_input.strip(), extracted_text))
                st.caption(f"Успешно извлечено: {len(extracted_text)} знаков.")
                with st.expander("Предпросмотр извлечённого текста", expanded=False):
                    st.text_area("Извлечённый текст:", value=extracted_text, height=200, disabled=True)

    else:
        dir_col1, dir_col2 = st.columns([3.5, 1.2])
        with dir_col2:
            st.write("")
            st.write("")
            if st.button("Выбор папки", use_container_width=True):
                try:
                    chosen_folder = open_system_folder_picker()
                    if chosen_folder:
                        st.session_state.selected_folder = chosen_folder
                        st.rerun()
                except RuntimeError as exc:
                    st.warning(str(exc))
        with dir_col1:
            dir_path_input = st.text_input(
                "Путь к директории с корпусом:",
                value=st.session_state.selected_folder,
                placeholder="Введите адрес или выберите директорию...",
            )

        st.caption("Сканируются TXT-файлы непосредственно в выбранной папке, без вложенных папок.")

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
            value=False,
            help="Поиск по первым буквам слов.\n\nПример:\n[Т]рактор [р]аздавил [у]снувшего [п]ьяницу → ТРУП.",
        )
        lvl_sent = st.checkbox(
            "Sentence",
            value=False,
            help="Поиск по первым буквам предложений.\n\nПример:\n[Х]орошая работа! [Е]ще, впрочем, не дочитал до конца. [Р]ад, что делали именно вы. [Н]адеюсь, вам понравилось. [Я] вот был приятно удивлён. → ХЕРНЯ.",
        )
        lvl_para = st.checkbox(
            "Paragraph",
            value=True,
            help="Поиск по первым буквам непустых строк (в стихах) или абзацев.\n\nПример:\n[Т]оржество!\n[Л]итавры грохочут\n[Е]динение в радости!\n[Н]арод ликует→ ТЛЕН.",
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
            min_value=1,
            max_value=35,
            value=5,
            step=1,
        )

        max_len_options = ["Без ограничений"] + list(range(int(min_len_val), 36))
        max_len_choice = st.selectbox("Максимальная длина слова", options=max_len_options)
        max_len_val = None if max_len_choice == "Без ограничений" else int(max_len_choice)

    # 1. РАСШИРЕННЫЕ НАСТРОЙКИ ПОИСКА (СТРУКТУРА И ЦЕПОЧКИ)
    with st.expander("🧩 Расширенные настройки поиска", expanded=False):

        # Безопасная инициализация флагов привязки к структуре по умолчанию
        w_start_sent = False
        w_within_sent = False
        s_start_line = False
        s_within_line = False

        # Привязка к структуре текста (отображается только для выбранных уровней)
        if lvl_word or lvl_sent:
            st.markdown("##### 📐 Привязка к структуре текста")

            if lvl_word:
                st.caption("**Для уровня Word:**")
                w_start_sent = st.checkbox(
                    "Начинать только с первого слова предложения",
                    value=False,
                    help=(
                        "Первая буква акростиха обязательно должна совпадать с первым словом предложения.\n\n"
                        "✅ Примется:\n"
                        "«[М]ама [и]щет [р]омашки» → МИР\n\n"
                        "❌ Отсеется:\n"
                        "«Она сказала: [м]ама [и]щет [р]омашки» (находка начинается с 3-го слова предложения)."
                    ),
                )
                w_within_sent = st.checkbox(
                    "Не пересекать границу предложения",
                    value=False,
                    help=(
                        "Все слова акростиха или цепочки должны закончиться строго до знака конца предложения (точки, !, ? или переноса строки).\n\n"
                        "✅ Примется:\n"
                        "«[М]ама [и]щет [р]омашки.» → МИР (все буквы внутри одного предложения)\n\n"
                        "❌ Отсеется:\n"
                        "«[М]ама [и]дёт. [Р]омашки цветут.» (акростих разорван точкой на два предложения)."
                    ),
                )

            if lvl_sent:
                if lvl_word:
                    st.write("")
                st.caption("**Для уровня Sentence:**")
                s_start_line = st.checkbox(
                    "Начинать только с первого предложения строки",
                    value=False,
                    help=(
                        "Первое предложение акростиха обязательно должно стоять в самом начале своей строки (после \\n).\n\n"
                        "✅ Примется:\n"
                        "С начала строки: «[М]ама спит. [И]ван читает...»\n\n"
                        "❌ Отсеется:\n"
                        "«Солнце встало. [М]ама спит...» (находка начинается со 2-го предложения в строке)."
                    ),
                )
                s_within_line = st.checkbox(
                    "Не пересекать границу строки",
                    value=False,
                    help=(
                        "Все предложения акростиха должны располагаться в пределах одной строки (без переносов строк \\n между ними).\n\n"
                        "✅ Примется:\n"
                        "«[М]ама спит. [И]ван читает. [Р]ассвет близко.» (все предложения на одной строке)\n\n"
                        "❌ Отсеется:\n"
                        "«[М]ама спит. [И]ван читает.\\n[Р]ассвет близко.» (акростих перешёл через перенос строки)."
                    ),
                )

            st.divider()

        # Акростихи из нескольких слов (цепочки)
        st.markdown("##### 🔗 Акростихи из нескольких слов (фразы)")
        c_w1, c_w2 = st.columns(2)
        with c_w1:
            words_count_val = st.number_input(
                "Количество слов в акростихе",
                min_value=1,
                max_value=10,
                value=1,
                step=1,
                help="1 — одиночные слова. 2 и более — поиск связных цепочек слов, идущих подряд.",
            )
        with c_w2:
            max_gap_val = st.number_input(
                "Пропуск букв между словами (gap)",
                min_value=0,
                max_value=10,
                value=0,
                step=1,
                disabled=(words_count_val == 1),
                help="Число букв ленты, которые разрешено пропустить между словами фразы (0 — слова идут строго подряд без пропусков).",
            )

    # 2. ПОЛЬЗОВАТЕЛЬСКИЙ СЛОВАРЬ (ОТДЕЛЬНЫЙ БЛОК)
    with st.expander("📚 Пользовательский словарь", expanded=False):
        custom_words_raw = st.text_input(
            "Пользовательские слова или имена",
            placeholder="Например: борис, набоков, пушкин",
            help="Введите слова через запятую или пробел.",
        )
        custom_mode = st.radio(
            "Как использовать пользовательские слова?",
            options=["Добавить к выбранному словарю", "Искать только эти слова"],
            horizontal=True,
        )
        custom_dict_upload = st.file_uploader(
            "Свой TXT-файл словаря",
            type=["txt"],
            help="Файл в кодировке UTF-8 или UTF-8 с BOM. Одно слово на строку.",
        )
        st.caption(
            "Если файл загружен, он используется вместо встроенного словаря. "
            "В режиме «Искать только эти слова» файл словаря не используется."
        )

    # -------------------------------------------------------------------------
    # СВОДКА ПАРАМЕТРОВ ТЕКУЩЕГО ПОИСКА
    # -------------------------------------------------------------------------
    summary_items = []

    # 1. Длина / фразы
    if not max_len_val:
        len_desc = f"от {genitive_letters(int(min_len_val))}"
    else:
        len_desc = f"от {min_len_val} до {genitive_letters(max_len_val)}"

    if words_count_val == 1:
        summary_items.append(f"• <b>Слова:</b> {len_desc}")
    else:
        gap_desc = f", пропуск между словами до {max_gap_val} букв" if max_gap_val > 0 else ", без пропуска букв"
        summary_items.append(
            f"• <b>Фразы:</b> длиною в {nominative_words(words_count_val)} (каждое слово {len_desc}{gap_desc})"
        )

    # 2. Уровни
    if chosen_levels:
        lvls_desc = ", ".join(LEVEL_NAMES[l] for l in chosen_levels)
        summary_items.append(f"• <b>Уровни поиска:</b> {lvls_desc}")
    else:
        summary_items.append("• <b>Уровни поиска:</b> <span style='color:#e53935;'>не выбран ни один уровень</span>")

    # 3. Словарь
    has_custom_words = bool(custom_words_raw.strip())
    if custom_mode == "Искать только эти слова" and has_custom_words:
        dict_summary = "только пользовательские слова"
    elif custom_dict_upload is not None:
        dict_summary = f"свой файл ({custom_dict_upload.name})" + (" + пользовательские слова" if has_custom_words else "")
    elif has_custom_words:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'}) + пользовательские слова"
    else:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'})"
    summary_items.append(f"• <b>Словарь:</b> {dict_summary}")

    # 4. Структурные ограничения (выводятся только если включены)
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

        unsuitable_words = [
            word for word in custom_words
            if len(word) < min_len_val or (max_len_val is not None and len(word) > max_len_val)
        ]
        if unsuitable_words:
            st.warning("Эти пользовательские слова не попадут в выбранный диапазон длины: " + ", ".join(unsuitable_words))

        with st.spinner("Подготавливаем словарь..."):
            dict_ranks = {}
            if custom_mode == "Искать только эти слова":
                if not custom_words:
                    raise ValueError("Выбран поиск только пользовательских слов, но поле со словами пусто.")
                active_dict = prepare_dictionary(custom_words)
                dict_desc = "Пользовательские слова"
                dict_ranks = {w: i for i, w in enumerate(custom_words)}
            elif custom_dict_upload is not None:
                dict_content = decode_text(custom_dict_upload.getvalue())
                raw_lines = [w.strip().lower() for w in dict_content.splitlines() if w.strip()]
                words = raw_lines + custom_words
                active_dict = prepare_dictionary(words)
                dict_desc = f"Свой файл ({custom_dict_upload.name})" + (" + пользовательские слова" if custom_words else "")
                dict_ranks = {w: i for i, w in enumerate(words)}
            elif custom_words:
                base_dict = resolve_dictionary(language)
                active_dict = prepare_dictionary(base_dict.words | frozenset(custom_words))
                dict_desc = f"Встроенный {language.upper()} + пользовательские слова"
                dict_ranks = dict(load_builtin_ranks(language))
                offset = len(dict_ranks)
                for i, w in enumerate(custom_words):
                    if w not in dict_ranks:
                        dict_ranks[w] = offset + i
            else:
                active_dict = resolve_dictionary(language)
                dict_desc = f"Встроенный {language.upper()}"
                dict_ranks = dict(load_builtin_ranks(language))

        if source_mode == "Корпус (папка с текстами)":
            f_path = Path(dir_path_input.strip()).expanduser()
            if not f_path.exists():
                raise FileNotFoundError(f"Папка не найдена: {f_path}")
            if not f_path.is_dir():
                raise ValueError(f"Указанный путь не является папкой: {f_path}")
            txt_files = sorted(path for path in f_path.glob("*.txt") if path.is_file())
            if not txt_files:
                raise ValueError(f"В папке {f_path} не найдено TXT-файлов.")
            for f in txt_files:
                texts_to_process.append((str(f.resolve()), read_text_file(f)))

        if not texts_to_process:
            raise ValueError("Нет текста для анализа! Укажите файл, папку или вставьте текст.")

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

            cands = find_acrostics(
                text=text_content,
                dictionary=active_dict,
                levels=chosen_levels,
                min_len=int(min_len_val),
                max_len=max_len_val,
                vicinity_size=VICINITY_SIZE,
                words_count=int(words_count_val),
                max_gap=int(max_gap_val),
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

        progress_bar.progress(1.0, text=f"Обработано текстов: {total_items} из {total_items}.")
        counter_line.markdown(f"🎉 **Всего найдено кандидатов:** {len(all_candidates)}")

        if "results_table" in st.session_state:
            del st.session_state["results_table"]

        st.session_state.search_results = all_candidates
        st.session_state.search_texts = text_store
        st.session_state.search_meta = {
            "mode": "Корпус" if source_mode == "Корпус (папка с текстами)" else "Один текст",
            "total_texts": total_items,
            "language": language,
            "dict_desc": dict_desc,
            "dict_ranks": dict_ranks,
            "levels": list(chosen_levels),
            "min_len": int(min_len_val),
            "max_len": max_len_val,
            "words_count": int(words_count_val),
            "max_gap": int(max_gap_val),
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

if raw_results is not None:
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

    # Склонение слова "текст"
    total_txts = meta.get("total_texts", 1)
    if total_txts % 10 == 1 and total_txts % 100 != 11:
        txt_word = f"{total_txts} текст"
    elif 2 <= total_txts % 10 <= 4 and not (12 <= total_txts % 100 <= 14):
        txt_word = f"{total_txts} текста"
    else:
        txt_word = f"{total_txts} текстов"

    # Формируем строки для таблицы параметров
    table_rows = [
        ("Уровни поиска", html.escape(levels_repr)),
        ("Длина слов", html.escape(len_repr)),
    ]

    if meta.get("words_count", 1) > 1:
        gap_val = meta.get("max_gap", 0)
        phrase_desc = f"{meta['words_count']} слов (допустимый интервал: {gap_val})"
        table_rows.append(("Слов во фразе", html.escape(phrase_desc)))

    table_rows.append(("Словарь", html.escape(meta.get("dict_desc", ""))))

    if boundary_options:
        boundary_html = "".join(
            f"<div style='margin-bottom: 2px;'>• {html.escape(opt)}</div>"
            for opt in boundary_options
        )
        table_rows.append(("Структура", boundary_html))

    # Генерация HTML-таблицы в одну строку без отступов (чтобы Markdown не считал их кодом)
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
    # 9. УПРАВЛЕНИЕ ТАБЛИЦЕЙ И ДЕЙСТВИЯ (ЕДИНЫЙ БЛОК)
    # -------------------------------------------------------------------------
    st.markdown("#### Таблица кандидатов")

    with st.container(border=True):
        tb_col1, tb_col2, tb_col3 = st.columns([1.1, 1.3, 2.6])

        with tb_col1:
            st.markdown("**Уровень:**")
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

        with tb_col2:
            st.markdown("**Статус и фильтры:**")
            st_show_new = st.checkbox("Без статуса", value=True, key="st_show_new")
            st_show_fav = st.checkbox("⭐ Избранное", value=True, key="st_show_fav")
            st_show_hid = st.checkbox("🚫 Скрытое", value=False, key="st_show_hid")

            # Чекбокс "только фразы" показывается только если в поиске искали фразы
            show_only_chains = False
            if meta.get("words_count", 1) > 1:
                show_only_chains = st.checkbox("🔗 Только фразы (>1 слова)", value=False, key="tbl_only_chains")

        with tb_col3:
            f_word = st.text_input("Искать слова (или часть слова):", placeholder="Слово или его часть...")
            sort_mode = st.selectbox(
                "Сортировка:",
                options=[
                    "По порядку в тексте",
                    "По частотности слова (от частых к редким)",
                    "По длине слова (сначала длинные)",
                    "По длине слова (сначала короткие)",
                ],
                help=(
                    "Сортировка по частотности:\n\n"
                    "• Для встроенных словарей слова упорядочены от наиболее употребительных в языке к редким.\n\n"
                    "• Для пользовательского словаря слова сортируются в том порядке, в котором они были перечислены в файле или списке.\n\n"
                    "• Для фраз из нескольких слов учитывается средний ранг частотности всех слов цепочки."
                ),
            )

        # Выполняем фильтрацию
        filtered = []
        for idx, c in enumerate(raw_results):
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

            is_chain = bool(c.get("words") and len(c["words"]) > 1)
            if show_only_chains and not is_chain:
                continue

            filtered.append((idx, c))

        # Сортировка
        dict_ranks = meta.get("dict_ranks", {})

        def get_candidate_rank(cand):
            words = cand.get("words")
            if words:
                return sum(dict_ranks.get(w.lower(), 9999999) for w in words) / len(words)
            w = cand["word"].lower()
            return dict_ranks.get(w, 9999999)

        if sort_mode == "По частотности слова (от частых к редким)":
            filtered.sort(key=lambda x: get_candidate_rank(x[1]))
        elif sort_mode == "По длине слова (сначала длинные)":
            filtered.sort(key=lambda x: get_candidate_letter_count(x[1]), reverse=True)
        elif sort_mode == "По длине слова (сначала короткие)":
            filtered.sort(key=lambda x: get_candidate_letter_count(x[1]))

        # Синхронизация текущего выделения строки
        table_state = st.session_state.get("results_table", {})
        selected_rows = table_state.get("selection", {}).get("rows", [])

        current_sel_idx = None
        target_cand = None
        if selected_rows and selected_rows[0] < len(filtered):
            current_sel_idx = selected_rows[0]
            target_orig_id = filtered[current_sel_idx][0]
            target_cand = raw_results[target_orig_id]

        st.divider()

        # Нижняя часть блока: быстрые действия с кандидатом и скачивание CSV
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
                visible_rows = [c for _, c in filtered]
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
            for orig_idx, c in filtered:
                mark = "⭐" if c["status"] == STATUS_FAVORITE else ("🚫" if c["status"] == STATUS_HIDDEN else "")
                left_s = c["left_vicinity"][-6:] if len(c["left_vicinity"]) > 6 else c["left_vicinity"]
                right_s = c["right_vicinity"][:6]
                ctx_clean = " ".join(c["context"].split())
                if len(ctx_clean) > 85:
                    ctx_clean = ctx_clean[:85] + "…"

                src_display = Path(c["source_file"]).name if (c["source_file"] and meta["mode"] == "Корпус") else (c["source_file"] or "Ввод")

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
    if target_cand is not None and current_sel_idx is not None:
        cand = target_cand
        level_label = LEVEL_NAMES.get(cand["level"], cand["level"].capitalize())
        total_items = len(filtered)

        st.divider()

        # ПАНЕЛЬ ПЕРЕХОДА К ПРЕДЫДУЩЕМУ / СЛЕДУЮЩЕМУ КАНДИДАТУ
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

        # Невидимый JS-скрипт перехвата клавиш стрелок клавиатуры (← и →)
        components.html(
            """
            <script>
            (function() {
                try {
                    const pDoc = window.parent.document;
                    if (window.parent._acro_nav_installed) return;
                    window.parent._acro_nav_installed = true;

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
                } catch(err) {}
            })();
            </script>
            """,
            height=0,
            width=0,
        )

        # САМА КАРТОЧКА
        with st.container(border=True):
            card_top_l, card_top_r = st.columns([4, 1.2])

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
                btn_c1, btn_c2 = st.columns(2)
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

            words_info = ""
            if cand.get("words") and len(cand["words"]) > 1:
                words_info = f"<b>Слов во фразе:</b> {len(cand['words'])}   ·   "

            total_letters = get_candidate_letter_count(cand)
            st.markdown(
                f"<div style='margin-top: 6px; margin-bottom: 12px; font-size: 14px; color: #333;'>"
                f"{words_info}"
                f"<b>Букв:</b> {nominative_letters(total_letters)}   ·   "
                f"<b>Уровень:</b> {level_label}"
                f"</div>",
                unsafe_allow_html=True,
            )

            # 1. Контекст находки
            st.markdown("#### Контекст находки")

            if cand.get("source_file") and Path(cand["source_file"]).is_file():
                if st.button(f"📄 Открыть файл: {Path(cand['source_file']).name}", key="btn_open_card"):
                    open_file_in_editor(cand["source_file"])
            elif cand.get("source_file"):
                st.caption(f"Источник: `{cand['source_file']}`")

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
