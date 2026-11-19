"""Онлайн-демонстрация Acrofinder для поиска акростихов и скрытых шифров."""

import csv
import html
import io
from pathlib import Path
import re
import sys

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
    TEXTS_DIR,
    extract_sequence,
    prepare_dictionary,
    resolve_dictionary,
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


# Ограничения на объём текста для онлайн-демо (до 6 МБ)
MAX_FILE_SIZE_MB = 6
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


def decode_text(raw_bytes: bytes) -> str:
    """Декодирует текст в UTF-8 или CP1251."""
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1251", errors="replace")


def load_preset_file(filename: str) -> str:
    """Загружает встроенный файл из папки texts."""
    target_path = TEXTS_DIR / filename
    if target_path.is_file():
        return decode_text(target_path.read_bytes())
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
if "pasted_text" not in st.session_state:
    # По умолчанию сразу загружаем sample_ru.txt
    st.session_state.pasted_text = load_preset_file("sample_ru.txt")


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
        <li> Загрузите один текст или корпус текстов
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
        <div style="margin-top: 10px; margin-bottom: 12px; padding: 9px 12px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; font-size: 13.5px;">
        Это онлайн-демонстрация, расширенный функционал и возможность работать с большими корпусами есть в локальном приложении — streamlit-приложение <code>app.py</code> в репозитории.
        </div>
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
        options=["Один текст", "Корпус (до 10 файлов)"],
        horizontal=True,
        label_visibility="collapsed",
    )

    texts_to_process = []

    if source_mode == "Один текст":
        input_type = st.radio(
            "Способ ввода:",
            options=["Вставить текст", "Загрузить файл"],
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
                    f"Максимальный объём прямого ввода: "
                    f"{MAX_TEXT_AREA_CHARS:,} символов (около 1 МБ текста). "
                    f"Для более крупных текстов используйте загрузку файла "
                    f"или режим корпуса."
                ),
            )

            st.caption(
                "Лимит прямого ввода: до 1 000 000 символов (~1 МБ текста)."
            )

            if text_area_val.strip():
                texts_to_process.append(
                    ("Вставленный текст", text_area_val)
                )


        elif input_type == "Загрузить файл":
            uploaded_file = st.file_uploader(
                f"Выберите TXT-файл для исследования (до {MAX_FILE_SIZE_MB} МБ):",
                type=["txt"],
                help=f"Максимальный размер загружаемого файла — {MAX_FILE_SIZE_MB} МБ.",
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

    else:
        # Режим «Корпус (до 10 файлов)»
        uploaded_corpus = st.file_uploader(
            f"Выберите до 10 TXT-файлов для исследования (до {MAX_FILE_SIZE_MB} МБ каждый):",
            type=["txt"],
            accept_multiple_files=True,
            help=f"Максимальный размер каждого файла — {MAX_FILE_SIZE_MB} МБ. Не более 10 файлов.",
        )
        st.caption(f"Сканируются загруженные TXT-файлы (до 10 файлов, каждый объёмом до {MAX_FILE_SIZE_MB} МБ).")

        if uploaded_corpus:
            if len(uploaded_corpus) > 10:
                st.error("Превышен лимит: выбрано более 10 файлов. Пожалуйста, выберите не более 10 файлов.")
            else:
                for uf in uploaded_corpus:
                    if uf.size > MAX_FILE_SIZE_BYTES:
                        st.error(
                            f"Файл «{uf.name}» ({uf.size / (1024 * 1024):.1f} МБ) превышает "
                            f"допустимый лимит {MAX_FILE_SIZE_MB} МБ."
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
        # Минимальная длина начинается строго с 4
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

        # Акростихи из нескольких слов (цепочки) — gap зафиксирован на 0
        st.markdown("##### 🔗 Акростихи из нескольких слов (фразы)")
        words_count_val = st.number_input(
            "Количество слов в акростихе",
            min_value=1,
            max_value=10,
            value=1,
            step=1,
            help="1 — одиночные слова. 2 и более — поиск связных цепочек слов, идущих строго подряд.",
        )
        max_gap_val = 0

    # 2. ПОЛЬЗОВАТЕЛЬСКИЙ СЛОВАРЬ (ТОЛЬКО СЛОВА, БЕЗ ЗАГРУЗКИ ФАЙЛА)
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
        summary_items.append(
            f"• <b>Фразы:</b> длиною в {nominative_words(words_count_val)} (каждое слово {len_desc}, без пропуска букв)"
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
    elif has_custom_words:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'}) + пользовательские слова"
    else:
        dict_summary = f"встроенный ({'русский' if language == 'ru' else 'английский'})"
    summary_items.append(f"• <b>Словарь:</b> {dict_summary}")

    # 4. Структурные ограничения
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

        if not texts_to_process:
            raise ValueError("Нет текста для анализа! Укажите файл или вставьте текст.")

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
            "mode": "Корпус" if source_mode == "Корпус (до 10 файлов)" else "Один текст",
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
        phrase_desc = f"{meta['words_count']} слов (без пропуска букв)"
        table_rows.append(("Слов во фразе", html.escape(phrase_desc)))

    table_rows.append(("Словарь", html.escape(meta.get("dict_desc", ""))))

    if boundary_options:
        boundary_html = "".join(
            f"<div style='margin-bottom: 2px;'>• {html.escape(opt)}</div>"
            for opt in boundary_options
        )
        table_rows.append(("Структура", boundary_html))

    # Генерация HTML-таблицы в одну строку без отступов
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
                    "• Для пользовательского словаря слова сортируются в том порядке, в котором они были перечислены в списке.\n\n"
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

                src_val = c.get("source_file") or ""
                if src_val.startswith(("http://", "https://")):
                    src_display = src_val
                elif src_val in ("Ручной ввод", "Вставленный текст"):
                    src_display = "Вставленный текст"
                elif src_val and meta["mode"] == "Корпус":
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
