"""Исследовательский просмотрщик и разметчик кандидатов Acrofinder."""

import csv
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

# Добавляем корень проекта и папку src в sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from acrofinder.morphology import analyze_word
from acrofinder.scanner import DICTS_DIR, resolve_dictionary
from acrofinder.stats import calculate_surprisal

# -----------------------------------------------------------------------------
# 1. КОНФИГУРАЦИЯ СТРАНИЦЫ И СТИЛИ
# -----------------------------------------------------------------------------
st.set_page_config(
    page_title="Acrofinder Research Viewer",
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
        /* Адаптивность тултипов */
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
# 2. КОНСТАНТЫ И СЛОВАРИ
# -----------------------------------------------------------------------------
LEVEL_NAMES = {
    "word": "Word",
    "sentence": "Sentence",
    "paragraph": "Paragraph",
}

STATUS_NEW = "Не оценён"
STATUS_FAVORITE = "Избранное"
STATUS_HIDDEN = "Скрыт"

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

RESEARCH_DIR = Path(__file__).resolve().parent


@st.cache_data
def load_search_dictionary():
    """Загружает словарь слов для анализа многословных акростихов."""
    return resolve_dictionary("ru").words


DICT_WORDS = load_search_dictionary()


def load_stop_prefixes():
    """Загружает стоп-префиксы ядра шума с безопасным откатом к базовому списку."""
    search_paths = [
        DICTS_DIR / "stop_prefixes_ru.txt",
        ROOT_DIR / "src" / "acrofinder" / "data" / "dicts" / "stop_prefixes_ru.txt",
        RESEARCH_DIR / "stop_prefixes_ru.txt",
        ROOT_DIR / "stop_prefixes_ru.txt",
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


STOP_PREFIXES = load_stop_prefixes()


# -----------------------------------------------------------------------------
# 3. ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ И НОРМАЛИЗАЦИЯ ДАТАСЕТА
# -----------------------------------------------------------------------------
def open_file_in_editor(file_path):
    """Открывает текстовый файл в стандартной программе ОС."""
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


def is_candidate_csv(file_path: Path) -> bool:
    """Проверяет, содержит ли CSV минимально необходимые колонки кандидата."""
    try:
        with file_path.open("r", encoding="utf-8-sig") as f:
            header = f.readline().lower()
            return "word" in header and "context" in header
    except Exception:
        return False


@st.cache_data
def get_available_datasets():
    """Сканирует директорию на наличие пригодных CSV-файлов."""
    datasets = {}
    search_dirs = [RESEARCH_DIR, ROOT_DIR / "results", ROOT_DIR]
    seen_paths = set()
    for s_dir in search_dirs:
        if not s_dir.is_dir():
            continue
        for f in sorted(s_dir.glob("*.csv")):
            if f.resolve() in seen_paths:
                continue
            seen_paths.add(f.resolve())
            if is_candidate_csv(f):
                try:
                    with f.open("rb") as fp:
                        num_lines = sum(1 for _ in fp) - 1
                    num_lines = max(0, num_lines)
                    display_name = f"{f.name}   ·   ({num_lines:,} кандидатов)".replace(",", " ")
                    datasets[display_name] = f
                except Exception:
                    datasets[f.name] = f
    return datasets


def parse_letter_tape(tape_str: str):
    """Разбивает строку letter_tape на левую окрестность, слово и правую окрестность."""
    m = re.search(r"^(.*?)\s*\[(.*?)\]\s*(.*)$", str(tape_str))
    if m:
        return m.group(1).strip().lower(), m.group(2).strip().lower(), m.group(3).strip().lower()
    return "", "", ""


def find_vicinity_words(left_tape, right_tape, dict_words, max_gap=1, min_word_len=3):
    """Ищет словарные слова в левой и правой окрестности кандидата."""
    best_left = None
    best_left_gap = 0
    for gap in range(max_gap + 1):
        avail = left_tape[:len(left_tape) - gap] if gap > 0 else left_tape
        for wlen in range(min(len(avail), 12), min_word_len - 1, -1):
            sub = avail[-wlen:]
            if sub in dict_words:
                best_left = sub
                best_left_gap = gap
                break
        if best_left:
            break

    best_right = None
    best_right_gap = 0
    for gap in range(max_gap + 1):
        avail = right_tape[gap:]
        for wlen in range(min(len(avail), 12), min_word_len - 1, -1):
            sub = avail[:wlen]
            if sub in dict_words:
                best_right = sub
                best_right_gap = gap
                break
        if best_right:
            break

    return best_left, best_left_gap, best_right, best_right_gap


@st.cache_data
def load_dataset(file_path: Path) -> pd.DataFrame:
    """Загружает CSV с кандидатами, нормализует схемы данных и цепочки."""
    df = pd.read_csv(file_path, dtype=str).fillna("")

    if "status" not in df.columns:
        df["status"] = STATUS_NEW

    # Нормализация источника (source_url или source_file)
    if "source_url" in df.columns and "source_file" not in df.columns:
        df["source_file"] = df["source_url"]
    elif "source_file" in df.columns and "source_url" not in df.columns:
        df["source_url"] = df["source_file"]

    # Нормализация ленты букв
    if "letter_tape" not in df.columns:
        left_s = df.get("left_vicinity", "")
        right_s = df.get("right_vicinity", "")
        df["letter_tape"] = left_s + " [" + df["word"].astype(str).str.upper() + "] " + right_s

    # Surprisal Score
    if "surprisal_score" not in df.columns:
        df["surprisal_score"] = df.apply(
            lambda r: calculate_surprisal(
                re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(r.get("word", ""))),
                level=str(r.get("level", "sentence")),
            ),
            axis=1,
        )
    else:
        df["surprisal_score"] = pd.to_numeric(df["surprisal_score"], errors="coerce").fillna(0.0)

    # Структурные булевы флаги
    def parse_bool(val):
        if str(val).strip().lower() in ("true", "1"):
            return True
        if str(val).strip().lower() in ("false", "0"):
            return False
        return None

    if "starts_at_unit" in df.columns:
        df["starts_at_unit"] = df["starts_at_unit"].apply(parse_bool)
    else:
        df["starts_at_unit"] = None

    if "within_unit" in df.columns:
        df["within_unit"] = df["within_unit"].apply(parse_bool)
    else:
        df["within_unit"] = None

    # Поиск цепочек слов в ленте
    phrases = []
    has_phrase_list = []
    phrase_details = []
    phrase_words_list = []

    for _, row in df.iterrows():
        raw_phrase = row.get("phrase", "")
        left_t, core_w, right_t = parse_letter_tape(row.get("letter_tape", ""))

        if raw_phrase and raw_phrase.strip() and raw_phrase.strip().lower() != core_w:
            # Уже размеченная фраза из Workstation
            words = [w for w in re.split(r"[\s\[\]0-9]+", raw_phrase) if w]
            phrases.append(raw_phrase.upper())
            has_phrase_list.append(len(words) > 1)
            phrase_details.append({})
            phrase_words_list.append(words)
        else:
            l_word, l_gap, r_word, r_gap = find_vicinity_words(left_t, right_t, DICT_WORDS, max_gap=1, min_word_len=3)
            parts = []
            words = []
            if l_word:
                parts.append(l_word.upper())
                words.append(l_word)
                if l_gap > 0:
                    parts.append(f"[{l_gap}]")
            parts.append(core_w.upper())
            words.append(core_w)
            if r_word:
                if r_gap > 0:
                    parts.append(f"[{r_gap}]")
                parts.append(r_word.upper())
                words.append(r_word)

            is_phrase = bool(l_word or r_word)
            full_phrase = " ".join(parts) if is_phrase else core_w.upper()

            phrases.append(full_phrase)
            has_phrase_list.append(is_phrase)
            phrase_details.append({
                "left_word": l_word,
                "left_gap": l_gap,
                "right_word": r_word,
                "right_gap": r_gap,
                "left_tape": left_t,
                "right_tape": right_t,
            })
            phrase_words_list.append(words)

    df["display_phrase"] = phrases
    df["has_phrase"] = has_phrase_list
    df["phrase_details"] = phrase_details
    df["phrase_words"] = phrase_words_list

    # Общая длина букв (без пропусков и скобок)
    df["total_letters"] = df["phrase_words"].apply(lambda words: sum(len(re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w))) for w in words))

    return df


@st.cache_data
def get_morphology_cache(unique_words_tuple):
    """Анализирует все уникальные слова, встречающиеся в датасете."""
    result = {}
    for w in unique_words_tuple:
        clean = re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w)).lower()
        if clean:
            result[w] = analyze_word(clean)
    return result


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


def is_noise_candidate_df(row, stop_prefixes):
    """Проверяет кандидата на вхождение любого из его слов в ядро шума."""
    if not stop_prefixes:
        return False
    words_to_check = row.get("phrase_words") or [row.get("word")]
    for w in words_to_check:
        clean = re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w)).lower()
        if len(clean) >= 5 and clean[:5] in stop_prefixes:
            return True
    return False


# -----------------------------------------------------------------------------
# 4. ПОДСВЕТКА СИМВОЛОВ И ЛЕНТА
# -----------------------------------------------------------------------------
def highlight_candidate_context(row):
    """Подсвечивает буквы кандидата в контексте (по точным координатам или фолбэком)."""
    context = row.get("context", "")
    if not context:
        return ""

    pos_json = row.get("highlight_positions", "")
    offsets = set()
    if pos_json and str(pos_json).strip().startswith("["):
        try:
            offsets = set(json.loads(pos_json))
        except Exception:
            offsets = set()

    if offsets:
        parts = []
        for idx, ch in enumerate(context):
            escaped = html.escape(ch)
            if idx in offsets:
                parts.append(
                    f"<mark style='background-color:#ffe066; color:#000; "
                    f"padding:1px 3px; font-weight:bold;'>{escaped}</mark>"
                )
            else:
                parts.append(escaped)
        return "".join(parts).replace("\n", "<br>")

    # Фолбэк подсветки (если highlight_positions отсутствует)
    clean_target = re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(row.get("word", ""))).lower()
    if not clean_target:
        return html.escape(context).replace("\n", "<br>")

    level = row.get("level", "sentence")
    if level == "word":
        pattern = r"\b([A-Za-zА-Яа-яЁё])"
    elif level == "sentence":
        pattern = r"(?:^|(?<=\n)|(?<=[.!?]))[^\w\n]*([A-Za-zА-Яа-яЁё])"
    else:
        pattern = r"(?:^|(?<=\n))[^\w\n]*([A-Za-zА-Яа-яЁё])"

    matches = list(re.finditer(pattern, context))
    seq = "".join(m.group(1).lower() for m in matches)
    found_idx = seq.find(clean_target)

    if found_idx != -1:
        target_offsets = {matches[found_idx + k].start(1) for k in range(len(clean_target))}
        parts = []
        for idx, ch in enumerate(context):
            escaped = html.escape(ch)
            if idx in target_offsets:
                parts.append(
                    f"<mark style='background-color:#ffe066; color:#000; "
                    f"padding:1px 3px; font-weight:bold;'>{escaped}</mark>"
                )
            else:
                parts.append(escaped)
        return "".join(parts).replace("\n", "<br>")

    return html.escape(context).replace("\n", "<br>")


def render_tape_html(row):
    """Отображает стилизованную моноширинную ленту букв с подсветкой акростиха."""
    details = row.get("phrase_details")
    core_word = str(row["word"]).upper()

    if not details or not (details.get("left_word") or details.get("right_word")):
        left_t, _, right_t = parse_letter_tape(row.get("letter_tape", ""))
        return (
            f"<div style='font-family:monospace; font-size:16px; background:#1e1e1e; color:#eee; "
            f"padding:10px 14px; border-radius:6px; margin-top:6px;'>"
            f"<span style='color:#777;'>…{html.escape(left_t)}</span> "
            f"<span style='background:#ff4b4b; color:#fff; padding:2px 6px; border-radius:4px; font-weight:bold;'>{html.escape(core_word)}</span> "
            f"<span style='color:#777;'>{html.escape(right_t)}…</span>"
            f"</div>"
        )

    l_tape = details.get("left_tape", "")
    r_tape = details.get("right_tape", "")
    l_word = details.get("left_word")
    l_gap = details.get("left_gap", 0)
    r_word = details.get("right_word")
    r_gap = details.get("right_gap", 0)

    parts = ["…"]
    if l_word:
        prefix_len = len(l_tape) - l_gap - len(l_word)
        l_prefix = l_tape[:prefix_len]
        l_gap_str = l_tape[prefix_len + len(l_word):]
        parts.append(f"<span style='color:#777;'>{html.escape(l_prefix)}</span>")
        parts.append(f"<span style='background:#ffa726; color:#000; padding:2px 5px; border-radius:3px; font-weight:bold;'>{html.escape(l_word.upper())}</span>")
        if l_gap_str:
            parts.append(f"<span style='color:#ff7043;'>[{html.escape(l_gap_str)}]</span>")
    else:
        parts.append(f"<span style='color:#777;'>{html.escape(l_tape)}</span>")

    parts.append(f" <span style='background:#ff4b4b; color:#fff; padding:2px 6px; border-radius:4px; font-weight:bold;'>{html.escape(core_word)}</span> ")

    if r_word:
        r_gap_str = r_tape[:r_gap]
        r_suffix = r_tape[r_gap + len(r_word):]
        if r_gap_str:
            parts.append(f"<span style='color:#ff7043;'>[{html.escape(r_gap_str)}]</span>")
        parts.append(f"<span style='background:#ffa726; color:#000; padding:2px 5px; border-radius:3px; font-weight:bold;'>{html.escape(r_word.upper())}</span>")
        parts.append(f"<span style='color:#777;'>{html.escape(r_suffix)}</span>")
    else:
        parts.append(f"<span style='color:#777;'>{html.escape(r_tape)}</span>")

    parts.append("…")

    return (
        f"<div style='font-family:monospace; font-size:16px; background:#1e1e1e; color:#eee; "
        f"padding:10px 14px; border-radius:6px; margin-top:6px;'>"
        f"{''.join(parts)}"
        f"</div>"
    )


def nav_to_candidate(row_idx):
    """Callback-функция для безопасного переключения выбранного кандидата до отрисовки таблицы."""
    st.session_state["results_table"] = {
        "selection": {"rows": [row_idx], "columns": []}
    }


def save_candidate_status_to_disk(df, file_path, row_idx, new_status):
    """Обновляет статус кандидата в DataFrame и атомарно сохраняет файл на диск."""
    df.at[row_idx, "status"] = new_status
    save_df = df.drop(
        columns=["display_phrase", "has_phrase", "phrase_details", "phrase_words", "total_letters"],
        errors="ignore",
    )
    save_df.to_csv(file_path, index=False, encoding="utf-8-sig")


# -----------------------------------------------------------------------------
# 5. ШАПКА И ВЫБОР ДАТАСЕТА
# -----------------------------------------------------------------------------
st.title("🔎 Acrofinder Research Viewer")

datasets = get_available_datasets()
if not datasets:
    st.error("В папке проекта не найдено CSV-таблиц кандидатов.")
    st.caption("Убедитесь, что CSV-файл находится в корне или папке research/results.")
    st.stop()

with st.container(border=True):
    st.markdown("#### Выбор датасета для исследования")
    selected_dataset_name = st.selectbox(
        "Файл датасета:",
        options=list(datasets.keys()),
        label_visibility="collapsed",
    )
    current_file = datasets[selected_dataset_name]

if "loaded_dataset_path" not in st.session_state or st.session_state.loaded_dataset_path != current_file:
    st.session_state.loaded_dataset_path = current_file
    st.session_state.df_raw = load_dataset(current_file)
    if "results_table" in st.session_state:
        del st.session_state["results_table"]

df_base = st.session_state.df_raw

# Кэш морфологии всех уникальных слов
all_unique_words = set()
for words in df_base["phrase_words"]:
    for w in words:
        all_unique_words.add(str(w).lower().strip())
morph_map = get_morphology_cache(tuple(sorted(all_unique_words)))

# -----------------------------------------------------------------------------
# 6. KPI-БЛОК СВЕДЕНИЙ О ДАТАСЕТЕ
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown(
        "<div style='font-size: 11px; font-weight: 700; text-transform: uppercase; "
        "letter-spacing: 0.6px; opacity: 0.6; margin-bottom: 8px;'>"
        "Сведения о загруженном датасете</div>",
        unsafe_allow_html=True,
    )
    col_kpi, col_tbl = st.columns([1, 2.7], gap="large")
    with col_kpi:
        st.metric(
            label="Всего кандидатов",
            value=f"{len(df_base):,}".replace(",", " "),
        )
        st.caption(f"📄 `{current_file.name}`")
    with col_tbl:
        available_levels = sorted(df_base["level"].dropna().unique().tolist())
        levels_repr = ", ".join(LEVEL_NAMES.get(l, l) for l in available_levels)
        min_l = int(df_base["total_letters"].min()) if not df_base.empty else 1
        max_l = int(df_base["total_letters"].max()) if not df_base.empty else 20
        corpora_str = ", ".join(df_base["corpus"].dropna().unique().tolist()) if "corpus" in df_base.columns else "Не указан"

        summary_rows = [
            ("Уровни в файле", html.escape(levels_repr)),
            ("Длина слов", f"от {min_l} до {max_l} букв"),
            ("Корпуса", html.escape(corpora_str)),
            ("Путь к файлу", f"<span style='font-size:12px; font-family:monospace;'>{html.escape(str(current_file))}</span>"),
        ]
        rows_html = "".join(
            f'<tr style="border-bottom: 1px solid rgba(128, 128, 128, 0.18);">'
            f'<td style="width: 120px; padding: 3px 12px 3px 0; opacity: 0.65; font-weight: 500; vertical-align: top; white-space: nowrap;">{cat}</td>'
            f'<td style="padding: 3px 0; font-weight: 500; vertical-align: top;">{val}</td>'
            f'</tr>'
            for cat, val in summary_rows
        )
        st.markdown(
            f'<table style="width: 100%; border-collapse: collapse; font-size: 13.5px; line-height: 1.4; margin-top: 2px;">'
            f'<tbody>{rows_html}</tbody>'
            f'</table>',
            unsafe_allow_html=True,
        )

# -----------------------------------------------------------------------------
# 7. УПРАВЛЕНИЕ ТАБЛИЦЕЙ И ФИЛЬТРЫ (ДИЗАЙН ИЗ WORKSTATION)
# -----------------------------------------------------------------------------
st.markdown("#### Таблица кандидатов")
with st.container(border=True):
    tb_col1, tb_col2, tb_col3 = st.columns([2.3, 1.4, 1.8])

    with tb_col1:
        sort_mode = st.selectbox(
            "Сортировка:",
            options=[
                "По степени неслучайности (сначала редкие)",
                "По длине слова (сначала длинные)",
                "По порядку в корпусе",
            ],
            help=(
                "Сортировка по степени неслучайности оценивает суммарный сюрпрайзал "
                "первых букв в битах. Чем выше оценка, тем менее вероятно "
                "случайное выпадение данного сочетания букв."
            ),
        )
        f_word = st.text_input("Искать слово / фразу:", placeholder="Слово или его часть...")

        # Фильтр по корпусу (если столбец corpus присутствует в CSV)
        selected_corpora = None
        if "corpus" in df_base.columns:
            all_corp = sorted(c for c in df_base["corpus"].dropna().unique().tolist() if c)
            if len(all_corp) > 1:
                selected_corpora = st.multiselect("Фильтр по корпусу:", options=all_corp, default=all_corp)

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

        st.markdown("**Структура:**")
        f_start_unit = st.checkbox(
            "С начала единицы",
            value=False,
            help="Sentence: первое предложение строки.\nWord: первое слово предложения.",
        )
        f_within_unit = st.checkbox(
            "В границах единицы",
            value=False,
            help="Sentence: без переноса строки внутри.\nWord: без знаков конца предложения внутри.",
        )

    with tb_col3:
        st.markdown("**Показывать только (статус):**")
        st_show_new = st.checkbox("Без статуса", value=True, key="st_show_new")
        st_show_fav = st.checkbox("⭐ Избранное", value=True, key="st_show_fav")
        st_show_hid = st.checkbox("🚫 Скрытое", value=False, key="st_show_hid")

        st_hide_noise = st.checkbox(
            "Скрыть стоп-слова",
            value=False,
            key="st_hide_noise",
            help='Скрыть высокочастотные слова, которые чаще всего являются случайными совпадениями (260 слов ядра шума типа "вопрос", "поспи", "понос" и др.)',
        )
        show_only_chains = st.checkbox("🔗 Только фразы (>1 слова)", value=False, key="tbl_only_chains")

    # -------------------------------------------------------------------------
    # МОРФОЛОГИЯ (РАСКРЫВАЮЩИЙСЯ БЛОК)
    # -------------------------------------------------------------------------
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
        if case_code == "nominative": return chk_case_nomn
        if case_code in ("genitive", "genitive_first", "genitive_second"): return chk_case_gent
        if case_code == "dative": return chk_case_datv
        if case_code in ("accusative", "accusative_second"): return chk_case_accs
        if case_code == "instrumental": return chk_case_ablt
        if case_code in ("prepositional", "locative_first", "locative_second", "vocative"): return chk_case_loct
        return True

    def verb_form_matches(vf_code):
        if vf_code == "infinitive": return chk_vf_infn
        if vf_code == "finite": return chk_vf_finite
        return True

    def word_matches_morph_filters(w_info):
        if not w_info or w_info.get("status") != "ok":
            return chk_pos_other
        is_name = w_info.get("is_name", False)
        pos = w_info.get("part_of_speech")
        case = w_info.get("case")
        vf = w_info.get("verb_form")
        if is_name:
            if not chk_pos_name: return False
            if has_cases and case: return case_matches(case)
            return True
        if pos == "noun":
            if not chk_pos_noun: return False
            if has_cases and case: return case_matches(case)
            return True
        if pos == "adjective":
            if not chk_pos_adj: return False
            if has_cases and case: return case_matches(case)
            return True
        if pos == "pronoun":
            if not chk_pos_pron: return False
            if has_cases and case: return case_matches(case)
            return True
        if pos == "verb":
            if not chk_pos_verb: return False
            if has_verbs and vf: return verb_form_matches(vf)
            return True
        if pos == "adverb":
            return chk_pos_adv
        return chk_pos_other

    # Применение всех фильтров
    mask = df_base["level"].isin(table_active_levels)

    status_mask = pd.Series(False, index=df_base.index)
    if st_show_new: status_mask |= (df_base["status"] == STATUS_NEW)
    if st_show_fav: status_mask |= (df_base["status"] == STATUS_FAVORITE)
    if st_show_hid: status_mask |= (df_base["status"] == STATUS_HIDDEN)
    mask &= status_mask

    if f_word.strip():
        search_query = f_word.strip().lower()
        mask &= (
            df_base["display_phrase"].str.lower().str.contains(search_query, na=False)
            | df_base["word"].astype(str).str.lower().str.contains(search_query, na=False)
        )

    if selected_corpora is not None:
        mask &= df_base["corpus"].isin(selected_corpora)

    if show_only_chains:
        mask &= (df_base["has_phrase"] == True)

    if f_start_unit:
        mask &= (df_base["starts_at_unit"] == True) | (df_base["level"] == "paragraph")

    if f_within_unit:
        mask &= (df_base["within_unit"] == True)

    if st_hide_noise:
        is_noise = df_base.apply(lambda r: is_noise_candidate_df(r, STOP_PREFIXES), axis=1)
        mask &= (~is_noise)

    # Морфология (хотя бы одно слово цепочки подходит под фильтры)
    morph_mask = df_base["phrase_words"].apply(
        lambda words: any(word_matches_morph_filters(morph_map.get(str(w).lower().strip())) for w in words)
    )
    mask &= morph_mask

    df_filtered = df_base[mask].copy()

    # Сортировка
    if sort_mode == "По степени неслучайности (сначала редкие)":
        df_filtered = df_filtered.sort_values(by="surprisal_score", ascending=False)
    elif sort_mode == "По длине слова (сначала длинные)":
        df_filtered = df_filtered.sort_values(by="total_letters", ascending=False)

    # Определение выбранного кандидата
    table_state = st.session_state.get("results_table", {})
    selected_rows = table_state.get("selection", {}).get("rows", [])
    current_sel_idx = None
    target_cand_row = None
    target_orig_idx = None

    if selected_rows and selected_rows[0] < len(df_filtered):
        current_sel_idx = selected_rows[0]
        target_orig_idx = df_filtered.index[current_sel_idx]
        target_cand_row = df_base.loc[target_orig_idx]

    # -------------------------------------------------------------------------
    # БЛОК ДЕЙСТВИЙ НАД ТАБЛИЦЕЙ (WORKSTATION ACTION BAR)
    # -------------------------------------------------------------------------
    st.divider()
    act_col, dl_col = st.columns([3.2, 2.0])
    with act_col:
        if target_cand_row is not None:
            cand_word_disp = str(target_cand_row["display_phrase"]).upper()
            st.markdown(f"**Действия с «{cand_word_disp}»:**")
            btn_fav_lbl = "⭐ Убрать из избранного" if target_cand_row["status"] == STATUS_FAVORITE else "⭐ В избранное"
            btn_hide_lbl = "↩️ Показать" if target_cand_row["status"] == STATUS_HIDDEN else "🚫 Скрыть"
            b1, b2, _ = st.columns([1.8, 1.4, 1.6])
            with b1:
                if st.button(btn_fav_lbl, key="box_btn_fav", use_container_width=True):
                    new_st = STATUS_NEW if target_cand_row["status"] == STATUS_FAVORITE else STATUS_FAVORITE
                    save_candidate_status_to_disk(df_base, current_file, target_orig_idx, new_st)
                    st.rerun()
            with b2:
                if st.button(btn_hide_lbl, key="box_btn_hide", use_container_width=True):
                    new_st = STATUS_NEW if target_cand_row["status"] == STATUS_HIDDEN else STATUS_HIDDEN
                    save_candidate_status_to_disk(df_base, current_file, target_orig_idx, new_st)
                    st.rerun()
        else:
            st.caption("ℹ️ Выделите строку в таблице ниже для быстрых действий с кандидатом.")

    with dl_col:
        st.write("")
        if not df_filtered.empty:
            export_df = df_filtered.drop(
                columns=["display_phrase", "has_phrase", "phrase_details", "phrase_words", "total_letters"],
                errors="ignore",
            )
            csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                label=f"💾 Скачать таблицу в CSV ({len(df_filtered)})",
                data=csv_bytes,
                file_name=f"filtered_{current_file.name}",
                mime="text/csv",
                use_container_width=True,
            )

# -----------------------------------------------------------------------------
# 8. ТАБЛИЦА КАНДИДАТОВ
# -----------------------------------------------------------------------------
st.caption("Выделите любую строку таблицы, чтобы открыть детальную карточку находки:")

if df_filtered.empty:
    st.info("Нет кандидатов, соответствующих выбранным критериям.")
else:
    table_rows = []
    for orig_idx, row in df_filtered.iterrows():
        mark = "⭐" if row["status"] == STATUS_FAVORITE else ("🚫" if row["status"] == STATUS_HIDDEN else "")
        ctx_clean = " ".join(str(row["context"]).split())
        if len(ctx_clean) > 85:
            ctx_clean = ctx_clean[:85] + "…"

        src_disp = Path(str(row["source_file"])).name if row.get("source_file") else "—"

        left_s, core_s, right_s = parse_letter_tape(row.get("letter_tape", ""))
        tape_disp = f"…{left_s[-6:]} [{core_s.upper()}] {right_s[:6]}…"

        table_rows.append({
            "_orig_idx": orig_idx,
            "Метка": mark,
            "Слово / Фраза": str(row["display_phrase"]).upper(),
            "Уровень": LEVEL_NAMES.get(row["level"], row["level"]),
            "Контекст": ctx_clean,
            "Лента": tape_disp,
            "Источник": src_disp,
        })

    st.dataframe(
        table_rows,
        use_container_width=True,
        hide_index=True,
        selection_mode="single-row",
        on_select="rerun",
        key="results_table",
        column_config={
            "_orig_idx": None,
            "Метка": st.column_config.TextColumn("", width=40),
            "Слово / Фраза": st.column_config.TextColumn("Слово / Фраза", width="medium"),
            "Уровень": st.column_config.TextColumn("Уровень", width="small"),
            "Контекст": st.column_config.TextColumn("Контекст", width="large"),
            "Лента": st.column_config.TextColumn("Лента", width="medium"),
            "Источник": st.column_config.TextColumn("Источник", width="small"),
        },
    )

# -----------------------------------------------------------------------------
# 9. ДЕТАЛЬНАЯ КАРТОЧКА НАХОДКИ И НАВИГАЦИЯ
# -----------------------------------------------------------------------------
if target_cand_row is not None and current_sel_idx is not None and target_orig_idx is not None:
    cand = target_cand_row
    level_label = LEVEL_NAMES.get(cand["level"], str(cand["level"]).capitalize())
    total_items = len(df_filtered)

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

    # Инъекция JS для навигации стрелками
    components.html(
        """
        <script>
        (function() {
            try {
                const pDoc = window.parent.document;
                if (window.parent._acro_res_nav_installed) return;
                window.parent._acro_res_nav_installed = true;
                pDoc.addEventListener('keydown', function(e) {
                    const active = pDoc.activeElement;
                    const tag = active ? active.tagName.toUpperCase() : '';
                    if (tag === 'INPUT' || tag === 'TEXTAREA' || (active && active.isContentEditable)) return;
                    if (e.key === 'ArrowLeft') {
                        const btns = Array.from(pDoc.querySelectorAll('button'));
                        const prevBtn = btns.find(b => b.innerText && b.innerText.includes('Предыдущий') && !b.disabled);
                        if (prevBtn) { e.preventDefault(); prevBtn.click(); }
                    } else if (e.key === 'ArrowRight') {
                        const btns = Array.from(pDoc.querySelectorAll('button'));
                        const nextBtn = btns.find(b => b.innerText && b.innerText.includes('Следующий') && !b.disabled);
                        if (nextBtn) { e.preventDefault(); nextBtn.click(); }
                    }
                });
            } catch(err) {}
        })();
        </script>
        """,
        height=0,
        width=0,
    )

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
                    {str(cand['display_phrase']).upper()}{status_icon}
                </div>
                """,
                unsafe_allow_html=True,
            )

        with card_top_r:
            btn_c1, btn_c2 = st.columns(2)
            with btn_c1:
                fav_help = "Убрать из избранного" if cand["status"] == STATUS_FAVORITE else "В избранное"
                if st.button("⭐", key="card_btn_star", help=fav_help, use_container_width=True):
                    new_st = STATUS_NEW if cand["status"] == STATUS_FAVORITE else STATUS_FAVORITE
                    save_candidate_status_to_disk(df_base, current_file, target_orig_idx, new_st)
                    st.rerun()
            with btn_c2:
                hide_icon = "↩️" if cand["status"] == STATUS_HIDDEN else "🚫"
                hide_help = "Показать (убрать из скрытых)" if cand["status"] == STATUS_HIDDEN else "Скрыть"
                if st.button(hide_icon, key="card_btn_trash", help=hide_help, use_container_width=True):
                    new_st = STATUS_NEW if cand["status"] == STATUS_HIDDEN else STATUS_HIDDEN
                    save_candidate_status_to_disk(df_base, current_file, target_orig_idx, new_st)
                    st.rerun()

        words_list = cand.get("phrase_words") or [cand["word"]]
        words_info = f"<b>Слов во фразе:</b> {len(words_list)}   ·   " if len(words_list) > 1 else ""

        morph_parts = [format_morph_compact(morph_map.get(str(w).lower().strip())) for w in words_list]
        morph_parts = [p for p in morph_parts if p]
        morph_line = f"   ·   {' + '.join(morph_parts)}" if morph_parts else ""

        surprisal_val = cand.get("surprisal_score")
        surprisal_line = f"   ·   <b>Неслучайность:</b> {float(surprisal_val):.1f} бит" if surprisal_val else ""

        st.markdown(
            f"<div style='margin-top: 6px; margin-bottom: 12px; font-size: 14px; color: #333;'>"
            f"{words_info}"
            f"<b>Букв:</b> {cand['total_letters']}   ·   "
            f"<b>Уровень:</b> {level_label}"
            f"{surprisal_line}"
            f"{morph_line}"
            f"</div>",
            unsafe_allow_html=True,
        )

        # Контекст находки
        st.markdown("#### Контекст находки")
        src_val = str(cand.get("source_file") or cand.get("source_url") or "")
        if src_val.startswith(("http://", "https://")):
            st.link_button(f"🌐 Читать на источнике: {src_val}", url=src_val, use_container_width=True)
        elif Path(src_val).is_file():
            if st.button(f"📄 Открыть файл: {Path(src_val).name}", key="btn_open_card"):
                open_file_in_editor(src_val)
        elif src_val:
            st.caption(f"Источник: `{src_val}`")

        highlighted_html = highlight_candidate_context(cand)
        st.markdown(
            f"<div style='background:#fdfdfd; color:#111; padding:14px 18px; border:1px solid #eee; "
            f"border-left:4px solid #ff4b4b; border-radius:4px; line-height:1.6; font-size:15px; margin-top:8px;'>"
            f"{highlighted_html}"
            f"</div>",
            unsafe_allow_html=True,
        )

        # Лента первых букв
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown(f"#### Лента первых букв вокруг находки (уровень {level_label})")
        st.markdown(render_tape_html(cand), unsafe_allow_html=True)
        st.caption("Красным выделено ключевое слово, оранжевым — словарные соседи, в скобках — пропуск (gap).")