"""Исследовательский просмотрщик и разметчик кандидатов Acrofinder."""

import html
import json
from pathlib import Path
import re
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
    page_title="Acrofinder Research Workstation",
    page_icon="🕵️",
    layout="wide",
)

st.markdown(
    """
    <style>
        div[data-testid="stAppViewBlockContainer"] {
            max-width: 1280px !important;
            padding-top: 1.2rem !important;
            padding-bottom: 4rem !important;
            margin: 0 auto !important;
        }
        .stButton button { border-radius: 6px; }
        mark { border-radius: 3px; }
        div[data-testid="stCheckbox"] label { font-size: 13.5px; }
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_NEW = "Не оценён"
STATUS_FAVORITE = "Избранное"
STATUS_HIDDEN = "Скрыт"

LEVEL_NAMES = {
    "word": "Word",
    "sentence": "Sentence",
    "paragraph": "Paragraph",
}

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

# -----------------------------------------------------------------------------
# 2. СЛОВАРИ И КЭШИРОВАНИЕ ДАННЫХ
# -----------------------------------------------------------------------------
@st.cache_data
def load_builtin_ranks():
    """Загружает частотный порядок слов русского языка."""
    dict_path = DICTS_DIR / "words_ru.txt"
    ranks = {}
    if dict_path.is_file():
        with dict_path.open(encoding="utf-8-sig") as f:
            for idx, line in enumerate(f):
                w = line.strip().lower()
                if w and w not in ranks:
                    ranks[w] = idx
    return ranks

@st.cache_data
def load_search_dictionary():
    """Загружает словарь слов для анализа многословных акростихов."""
    return resolve_dictionary("ru").words

DICT_RANKS = load_builtin_ranks()
DICT_WORDS = load_search_dictionary()

def load_stop_prefixes():
    """Загружает стоп-префиксы ядра шума без залипания в кэше."""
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
    return frozenset()

def is_candidate_csv(file_path: Path) -> bool:
    """Проверяет, что CSV является таблицей кандидатов, а не сырым корпусом."""
    try:
        with file_path.open("r", encoding="utf-8-sig") as f:
            header = f.readline().lower()
            return "word" in header and "context" in header and "source_url" in header
    except Exception:
        return False

@st.cache_data
def get_available_datasets():
    """Сканирует папку research и возвращает список валидных CSV."""
    datasets = {}
    for f in sorted(RESEARCH_DIR.glob("*.csv")):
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

@st.cache_data
def load_dataset(file_path: Path) -> pd.DataFrame:
    """Загружает CSV с кандидатами и нормализует типы данных."""
    df = pd.read_csv(file_path, dtype=str).fillna("")

    if "status" not in df.columns:
        df["status"] = STATUS_NEW

    df["len"] = df["word"].apply(lambda w: len(re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w))))

    # Поддержка и автоматический расчёт Surprisal Score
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

    if "tape_start" in df.columns:
        df["tape_start"] = pd.to_numeric(df["tape_start"], errors="coerce").fillna(0).astype(int)
    if "tape_end" in df.columns:
        df["tape_end"] = pd.to_numeric(df["tape_end"], errors="coerce").fillna(0).astype(int)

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

    return df

@st.cache_data
def get_morphology_cache(unique_words_tuple):
    """Быстрый анализ уникальных слов выборки."""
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

# -----------------------------------------------------------------------------
# 3. АНАЛИЗ МНОГОСЛОВНЫХ АКРОСТИХОВ (ФРАЗ)
# -----------------------------------------------------------------------------
def parse_letter_tape(tape_str: str):
    """Разбивает строку letter_tape на левую окрестность, слово и правую окрестность."""
    m = re.search(r"^(.*?)\s*\[(.*?)\]\s*(.*)$", tape_str)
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
def detect_phrases(df_records, max_gap=1, min_word_len=3):
    """
    Обогащает датасет информацией о многословных цепочках:
    1. Ищет слова-соседи в окрестностях ленты букв.
    2. Фиксирует сцепку последовательных кандидатов в одном тексте.
    """
    df = pd.DataFrame(df_records)
    dict_words = DICT_WORDS

    phrases = []
    has_phrase_list = []
    phrase_details = []

    for _, row in df.iterrows():
        left_t, core_w, right_t = parse_letter_tape(row.get("letter_tape", ""))
        l_word, l_gap, r_word, r_gap = find_vicinity_words(
            left_t, right_t, dict_words, max_gap=max_gap, min_word_len=min_word_len
        )

        parts = []
        if l_word:
            parts.append(l_word.upper())
            if l_gap > 0:
                parts.append(f"[{l_gap}]")
        parts.append(core_w.upper())
        if r_word:
            if r_gap > 0:
                parts.append(f"[{r_gap}]")
            parts.append(r_word.upper())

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

    df["phrase"] = phrases
    df["has_phrase"] = has_phrase_list
    df["phrase_details"] = phrase_details

    df["chained_candidate"] = False
    if "tape_start" in df.columns and "tape_end" in df.columns:
        sorted_indices = df.sort_values(by=["source_url", "level", "tape_start"]).index
        for i in range(len(sorted_indices) - 1):
            curr_idx = sorted_indices[i]
            next_idx = sorted_indices[i + 1]

            if (
                df.at[curr_idx, "source_url"] == df.at[next_idx, "source_url"]
                and df.at[curr_idx, "level"] == df.at[next_idx, "level"]
            ):
                gap = df.at[next_idx, "tape_start"] - df.at[curr_idx, "tape_end"]
                if 0 <= gap <= max_gap:
                    df.at[curr_idx, "chained_candidate"] = True
                    df.at[next_idx, "chained_candidate"] = True
                    df.at[curr_idx, "has_phrase"] = True
                    df.at[next_idx, "has_phrase"] = True

    return df

# -----------------------------------------------------------------------------
# 4. ПОДСВЕТКА СИМВОЛОВ
# -----------------------------------------------------------------------------
def highlight_context_exact(context: str, highlight_positions_json: str) -> str:
    """Подсвечивает буквы строго по точным смещениям символов."""
    if not context:
        return ""
    try:
        offsets = set(json.loads(highlight_positions_json))
    except Exception:
        offsets = set()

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

def render_tape_html(row):
    """Рендерит чёрный моноширинный блок ленты с подсветкой слова и найденных фраз."""
    details = row.get("phrase_details")
    core_word = str(row["word"]).upper()

    if not details or not (details.get("left_word") or details.get("right_word")):
        return (
            f"<div style='font-family:monospace; font-size:16px; background:#1e1e1e; color:#eee; "
            f"padding:10px 14px; border-radius:6px;'>"
            f"{html.escape(row.get('letter_tape', ''))}"
            f"</div>"
        )

    l_tape = details["left_tape"]
    r_tape = details["right_tape"]
    l_word = details["left_word"]
    l_gap = details["left_gap"]
    r_word = details["right_word"]
    r_gap = details["right_gap"]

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
        f"padding:10px 14px; border-radius:6px;'>"
        f"{''.join(parts)}"
        f"</div>"
    )

def nav_to_candidate(row_idx):
    """Callback для переключения выбранного кандидата стрелками."""
    st.session_state["results_table"] = {"selection": {"rows": [row_idx], "columns": []}}

# -----------------------------------------------------------------------------
# 5. ШАПКА И ВЫБОР ДАТАСЕТА
# -----------------------------------------------------------------------------
st.title("🕵️ Acrofinder Research Workstation")

datasets = get_available_datasets()
if not datasets:
    st.error(f"В папке `{RESEARCH_DIR}` не найдено CSV-таблиц кандидатов.")
    st.caption("Убедитесь, что запустили сканирование и файл лежит в `research/*.csv`")
    st.stop()

selected_dataset_name = st.selectbox(
    "Выберите датасет исследования:",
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

# Кэшируем морфологию для слов текущего датасета
unique_words_tuple = tuple(sorted(set(df_base["word"].astype(str).str.lower().str.strip())))
morph_map = get_morphology_cache(unique_words_tuple)

# -----------------------------------------------------------------------------
# 6. БЛОК ФИЛЬТРОВ И МНОГОСЛОВНЫХ НАСТРОЕК
# -----------------------------------------------------------------------------
with st.container(border=True):
    col_lvl, col_stat, col_struct, col_search = st.columns([1.1, 1.3, 1.6, 2.5])

    with col_lvl:
        st.markdown("**Уровень:**")
        show_para = st.checkbox("Paragraph", value=True)
        show_sent = st.checkbox("Sentence", value=True)
        show_word = st.checkbox("Word", value=True)

        active_levels = set()
        if show_para: active_levels.add("paragraph")
        if show_sent: active_levels.add("sentence")
        if show_word: active_levels.add("word")

    with col_stat:
        st.markdown("**Статус и фильтры:**")
        show_new = st.checkbox("Без статуса", value=True)
        show_fav = st.checkbox("⭐ Избранное", value=True)
        show_hid = st.checkbox("🚫 Скрытые", value=False)
        st_hide_noise = st.checkbox("🙈 Скрыть ядро шума", value=False, help="Скрывает ~40% частых случайных совпадений (ПОСПИ, ПОПКИ, ПОНОС и ещё 260 слов ядра шума).")

    with col_struct:
        st.markdown("**Структура:**")
        f_start_unit = st.checkbox(
            "Только с начала единицы",
            value=False,
            help="Sentence: первое предложение строки.\nWord: первое слово предложения.",
        )
        f_within_unit = st.checkbox(
            "В границах единицы",
            value=False,
            help="Sentence: без переноса строки внутри.\nWord: без знаков конца предложения внутри.",
        )

    with col_search:
        f_word = st.text_input("Поиск слова / части слова:", placeholder="Например: мир, цензура...")
        min_l = int(df_base["len"].min()) if not df_base.empty else 1
        max_l = int(df_base["len"].max()) if not df_base.empty else 20
        len_range = st.slider("Длина одиночного слова:", min_value=min_l, max_value=max_l, value=(min_l, max_l))

    # Секция многословных акростихов
    with st.expander("🔗 Настройки поиска многословных фраз (цепочек)", expanded=False):
        ph_c1, ph_c2, ph_c3 = st.columns([1.5, 1.5, 2.0])
        with ph_c1:
            f_only_phrases = st.checkbox("Только многословные фразы", value=False)
            f_only_chains = st.checkbox("Только сцепленные кандидаты (2+ слова ≥5 букв)", value=False)
        with ph_c2:
            p_gap = st.number_input("Макс. пропуск букв (gap):", min_value=0, max_value=5, value=1, step=1)
        with ph_c3:
            p_min_extra = st.number_input("Мин. длина соседнего слова:", min_value=2, max_value=8, value=3, step=1)

    # Запуск обнаружения фраз
    df_enriched = detect_phrases(df_base.to_dict("records"), max_gap=int(p_gap), min_word_len=int(p_min_extra))

    # Раскрывающийся блок морфологии
    with st.expander("Продвинутая сортировка (морфологический отбор)", expanded=False):
        pos_noun_val = st.session_state.get("res_chk_pos_noun", True)
        pos_name_val = st.session_state.get("res_chk_pos_name", True)
        pos_adj_val = st.session_state.get("res_chk_pos_adj", True)
        pos_pron_val = st.session_state.get("res_chk_pos_pron", True)
        pos_verb_val = st.session_state.get("res_chk_pos_verb", True)
        has_cases = any([pos_noun_val, pos_name_val, pos_adj_val, pos_pron_val])
        has_verbs = pos_verb_val
        num_cols = 1 + (1 if has_cases else 0) + (1 if has_verbs else 0)
        adv_cols = st.columns(num_cols)
        with adv_cols[0]:
            st.markdown("**Части речи:**")
            chk_pos_noun = st.checkbox("Существительное", value=True, key="res_chk_pos_noun")
            chk_pos_name = st.checkbox("Имя собственное", value=True, key="res_chk_pos_name")
            chk_pos_adj = st.checkbox("Прилагательное", value=True, key="res_chk_pos_adj")
            chk_pos_verb = st.checkbox("Глагол", value=True, key="res_chk_pos_verb")
            chk_pos_adv = st.checkbox("Наречие", value=True, key="res_chk_pos_adv")
            chk_pos_pron = st.checkbox("Местоимение", value=True, key="res_chk_pos_pron")
            chk_pos_other = st.checkbox("Другие части речи", value=True, key="res_chk_pos_other")
        col_idx = 1
        chk_case_nomn = chk_case_gent = chk_case_datv = True
        chk_case_accs = chk_case_ablt = chk_case_loct = True
        if has_cases:
            with adv_cols[col_idx]:
                st.markdown("**Падежи:**")
                chk_case_nomn = st.checkbox("Именительный", value=True, key="res_chk_case_nomn")
                chk_case_gent = st.checkbox("Родительный", value=True, key="res_chk_case_gent")
                chk_case_datv = st.checkbox("Дательный", value=True, key="res_chk_case_datv")
                chk_case_accs = st.checkbox("Винительный", value=True, key="res_chk_case_accs")
                chk_case_ablt = st.checkbox("Творительный", value=True, key="res_chk_case_ablt")
                chk_case_loct = st.checkbox("Предложный", value=True, key="res_chk_case_loct")
            col_idx += 1
        chk_vf_infn = chk_vf_finite = True
        if has_verbs:
            with adv_cols[col_idx]:
                st.markdown("**Формы глагола:**")
                chk_vf_infn = st.checkbox("Инфинитив", value=True, key="res_chk_vf_infn")
                chk_vf_finite = st.checkbox("Личная форма", value=True, key="res_chk_vf_finite")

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

    st.divider()

    col_sort, col_info, col_export = st.columns([2.2, 1.8, 1.8])
    with col_sort:
        sort_mode = st.selectbox(
            "Сортировка:",
            options=[
                "По порядку в корпусе",
                "По степени неслучайности (сначала редкие)",
                "По частотности слова (от редких к частым)",
                "По частотности слова (от частых к редким)",
                "По длине слова (сначала длинные)",
                "По длине слова (сначала короткие)",
            ],
        )

    # Применение фильтров
    mask = (
        df_enriched["level"].isin(active_levels)
        & (df_enriched["len"] >= len_range[0])
        & (df_enriched["len"] <= len_range[1])
    )

    status_mask = pd.Series(False, index=df_enriched.index)
    if show_new: status_mask |= (df_enriched["status"] == STATUS_NEW)
    if show_fav: status_mask |= (df_enriched["status"] == STATUS_FAVORITE)
    if show_hid: status_mask |= (df_enriched["status"] == STATUS_HIDDEN)
    mask &= status_mask

    if f_word.strip():
        mask &= df_enriched["phrase"].str.contains(f_word.strip().lower(), case=False, na=False)

    if f_start_unit:
        mask &= (df_enriched["starts_at_unit"] == True) | (df_enriched["level"] == "paragraph")

    if f_within_unit:
        mask &= (df_enriched["within_unit"] == True)

    if f_only_phrases:
        mask &= (df_enriched["has_phrase"] == True)

    if f_only_chains:
        mask &= (df_enriched["chained_candidate"] == True)

    # Отсечение шума
    if st_hide_noise:
        stop_prefixes = load_stop_prefixes()
        if stop_prefixes:
            is_noise = df_enriched["word"].apply(
                lambda w: len(re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w))) >= 5 
                and re.sub(r"[^A-Za-zА-Яа-яЁё]", "", str(w)).lower()[:5] in stop_prefixes
            )
            mask &= (~is_noise)

    # Морфологический фильтр
    morph_mask = df_enriched["word"].apply(lambda w: word_matches_morph_filters(morph_map.get(w)))
    mask &= morph_mask

    df_filtered = df_enriched[mask].copy()

    # Сортировка
    if sort_mode == "По степени неслучайности (сначала редкие)":
        df_filtered = df_filtered.sort_values(by="surprisal_score", ascending=False)
    elif sort_mode == "По длине слова (сначала длинные)":
        df_filtered = df_filtered.sort_values(by="len", ascending=False)
    elif sort_mode == "По длине слова (сначала короткие)":
        df_filtered = df_filtered.sort_values(by="len", ascending=True)
    elif sort_mode == "По частотности слова (от редких к частым)":
        df_filtered["rank"] = df_filtered["word"].apply(lambda w: DICT_RANKS.get(str(w).lower(), -1))
        df_filtered = df_filtered.sort_values(by="rank", ascending=False)
    elif sort_mode == "По частотности слова (от частых к редким)":
        df_filtered["rank"] = df_filtered["word"].apply(lambda w: DICT_RANKS.get(str(w).lower(), 9_999_999))
        df_filtered = df_filtered.sort_values(by="rank", ascending=True)

    with col_info:
        st.write("")
        st.caption(f"Отобрано: **{len(df_filtered):,}** из **{len(df_base):,}** кандидатов")

    with col_export:
        if not df_filtered.empty:
            export_df = df_filtered.drop(columns=["phrase_details"], errors="ignore")
            csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "💾 Скачать выборку в CSV",
                data=csv_bytes,
                file_name=f"filtered_{current_file.name}",
                mime="text/csv",
                use_container_width=True,
            )

# -----------------------------------------------------------------------------
# 7. ТАБЛИЦА РЕЗУЛЬТАТОВ
# -----------------------------------------------------------------------------
if df_filtered.empty:
    st.info("Нет кандидатов, соответствующих выбранным критериям.")
    st.stop()

table_data = []
for orig_idx, row in df_filtered.iterrows():
    mark = "⭐" if row["status"] == STATUS_FAVORITE else ("🚫" if row["status"] == STATUS_HIDDEN else "")
    ctx_clean = " ".join(row["context"].split())
    if len(ctx_clean) > 85:
        ctx_clean = ctx_clean[:85] + "…"

    struct_icons = []
    if row.get("starts_at_unit") is True or row["level"] == "paragraph":
        struct_icons.append("⇤")
    if row.get("within_unit") is True:
        struct_icons.append("⇥")
    struct_str = " ".join(struct_icons)

    chain_badge = "🔗 " if row.get("has_phrase") else ""
    display_title = chain_badge + row["phrase"]

    table_data.append({
        "_orig_idx": orig_idx,
        "Метка": mark,
        "Слово / Фраза": display_title,
        "Букв": row["len"],
        "Бит": round(float(row.get("surprisal_score", 0.0)), 1),
        "Уровень": LEVEL_NAMES.get(row["level"], row["level"]),
        "Стр.": struct_str,
        "Лента": row["letter_tape"],
        "Контекст": ctx_clean,
        "Источник": row["source_url"],
    })

st.caption("Выделите строку в таблице, чтобы открыть детальную карточку:")

st.dataframe(
    table_data,
    use_container_width=True,
    hide_index=True,
    selection_mode="single-row",
    on_select="rerun",
    key="results_table",
    column_config={
        "_orig_idx": None,
        "Метка": st.column_config.TextColumn("", width=35),
        "Слово / Фраза": st.column_config.TextColumn("Слово / Фраза", width="medium"),
        "Букв": st.column_config.NumberColumn("Букв", width=50),
        "Бит": st.column_config.NumberColumn(
            "Бит",
            width=55,
            format="%.1f",
            help="Оценка неслучайности сочетания первых букв (в битах). Чем выше число, тем аномальнее находка.",
        ),
        "Уровень": st.column_config.TextColumn("Уровень", width=80),
        "Стр.": st.column_config.TextColumn("Стр.", width=45, help="⇤ = С начала строки/предложения\n⇥ = Внутри границ единицы"),
        "Лента": st.column_config.TextColumn("Лента букв", width="medium"),
        "Контекст": st.column_config.TextColumn("Контекст", width="large"),
        "Источник": st.column_config.LinkColumn("Источник", width="small", display_text="Открыть 🌐"),
    },
)

# -----------------------------------------------------------------------------
# 8. ДЕТАЛЬНАЯ КАРТОЧКА НАХОДКИ И НАВИГАЦИЯ СТРЕЛКАМИ
# -----------------------------------------------------------------------------
table_state = st.session_state.get("results_table", {})
selected_rows = table_state.get("selection", {}).get("rows", [])

current_sel_idx = selected_rows[0] if (selected_rows and selected_rows[0] < len(df_filtered)) else None

if current_sel_idx is not None:
    target_row_dict = table_data[current_sel_idx]
    orig_df_idx = target_row_dict["_orig_idx"]
    target_cand = df_filtered.loc[orig_df_idx]

    st.divider()

    nav_c1, nav_c2, nav_c3 = st.columns([1.5, 2.0, 1.5])
    has_prev = current_sel_idx > 0
    has_next = current_sel_idx < len(table_data) - 1

    with nav_c1:
        st.button(
            "← Предыдущий",
            disabled=not has_prev,
            use_container_width=True,
            on_click=nav_to_candidate,
            args=(current_sel_idx - 1,),
        )
    with nav_c2:
        st.markdown(
            f"<div style='text-align:center; font-size:14px; color:#666; padding-top:6px;'>"
            f"Кандидат <b>{current_sel_idx + 1}</b> из <b>{len(table_data)}</b> (в выборке)"
            f"</div>",
            unsafe_allow_html=True,
        )
    with nav_c3:
        st.button(
            "Следующий →",
            disabled=not has_next,
            use_container_width=True,
            on_click=nav_to_candidate,
            args=(current_sel_idx + 1,),
        )

    components.html(
        """
        <script>
        (function() {
            try {
                const pDoc = window.parent.document;
                if (window.parent._acro_res_nav) return;
                window.parent._acro_res_nav = true;
                pDoc.addEventListener('keydown', function(e) {
                    const active = pDoc.activeElement;
                    const tag = active ? active.tagName.toUpperCase() : '';
                    if (tag === 'INPUT' || tag === 'TEXTAREA' || (active && active.isContentEditable)) return;
                    if (e.key === 'ArrowLeft') {
                        const btn = Array.from(pDoc.querySelectorAll('button')).find(b => b.innerText && b.innerText.includes('Предыдущий') && !b.disabled);
                        if (btn) { e.preventDefault(); btn.click(); }
                    } else if (e.key === 'ArrowRight') {
                        const btn = Array.from(pDoc.querySelectorAll('button')).find(b => b.innerText && b.innerText.includes('Следующий') && !b.disabled);
                        if (btn) { e.preventDefault(); btn.click(); }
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
        top_l, top_r = st.columns([3.8, 1.5])

        status_icon = " ⭐" if target_cand["status"] == STATUS_FAVORITE else (" 🚫" if target_cand["status"] == STATUS_HIDDEN else "")

        # Оценка неслучайности
        surprisal_val = target_cand.get("surprisal_score")
        try:
            surprisal_num = float(surprisal_val)
            surprisal_info = f" · Неслучайность: <b>{surprisal_num:.1f} бит</b>"
        except (ValueError, TypeError):
            surprisal_info = ""

        # Морфологический разбор
        w_morph = morph_map.get(target_cand["word"])
        morph_desc = format_morph_compact(w_morph)
        morph_info = f" · {morph_desc}" if morph_desc else ""

        with top_l:
            st.markdown(
                f"<div style='font-size:30px; font-weight:bold; color:#2e7d32; line-height:1.2;'>"
                f"{target_cand['phrase']}{status_icon}"
                f"</div>"
                f"<div style='font-size:14px; color:#555; margin-top:4px;'>"
                f"Ключевое слово: <b>{str(target_cand['word']).upper()}</b> ({target_cand['len']} букв) · "
                f"Уровень: <b>{LEVEL_NAMES.get(target_cand['level'], target_cand['level'])}</b>"
                f"{surprisal_info}"
                f"{morph_info}"
                f"</div>",
                unsafe_allow_html=True,
            )

        with top_r:
            b_fav, b_hid = st.columns(2)
            with b_fav:
                fav_lbl = "⭐ Убрать" if target_cand["status"] == STATUS_FAVORITE else "⭐ В избранное"
                if st.button(fav_lbl, use_container_width=True):
                    new_st = STATUS_NEW if target_cand["status"] == STATUS_FAVORITE else STATUS_FAVORITE
                    df_base.at[orig_df_idx, "status"] = new_st
                    save_df = df_base.drop(columns=["phrase_details", "phrase", "has_phrase", "chained_candidate"], errors="ignore")
                    save_df.to_csv(current_file, index=False)
                    st.rerun()

            with b_hid:
                hid_lbl = "↩️ Показать" if target_cand["status"] == STATUS_HIDDEN else "🚫 Скрыть"
                if st.button(hid_lbl, use_container_width=True):
                    new_st = STATUS_NEW if target_cand["status"] == STATUS_HIDDEN else STATUS_HIDDEN
                    df_base.at[orig_df_idx, "status"] = new_st
                    save_df = df_base.drop(columns=["phrase_details", "phrase", "has_phrase", "chained_candidate"], errors="ignore")
                    save_df.to_csv(current_file, index=False)
                    st.rerun()

        if target_cand.get("source_url"):
            st.link_button(
                f"🌐 Читать статью на источнике: {target_cand['source_url']}",
                url=target_cand["source_url"],
                use_container_width=True,
            )

        st.markdown("##### Контекст находки:")
        exact_highlight_html = highlight_context_exact(
            target_cand["context"],
            target_cand.get("highlight_positions", "[]"),
        )
        st.markdown(
            f"<div style='background:#fdfdfd; color:#111; padding:14px 18px; border:1px solid #eee; "
            f"border-left:4px solid #ff4b4b; border-radius:4px; line-height:1.6; font-size:15px;'>"
            f"{exact_highlight_html}"
            f"</div>",
            unsafe_allow_html=True,
        )

        st.markdown("##### Лента букв вокруг акростиха:")
        st.markdown(render_tape_html(target_cand), unsafe_allow_html=True)
        st.caption("Красным выделено ключевое слово, оранжевым — найденные в ленте слова-соседи, в квадратных скобках — пропуск (gap).")