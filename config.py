# -*- coding: utf-8 -*-
"""Конфигурация приложения NotesPPK (шаг 1 модульного рефакторинга, уровень L0).

Здесь собраны все глобальные константы, пути к файлам, настройки по умолчанию,
цветовые темы и параметры таймингов блокнота-каталогизатора.

Модуль использует только стандартную библиотеку Python 3.8+ (os, sys) и НЕ
импортирует другие модули проекта — это самый нижний уровень графа зависимостей,
циклические импорты через него невозможны.
"""

import os
import sys

# ---------- версия приложения ----------

APP_VERSION = "v60"
APP_RELEASE_DATE = "28.12.2026"

# Данные для окна «О программе» (единый источник — этот файл)
APP_AUTHOR = "Peter Porai-Koshits"
APP_SITE = "https://github.com/PPKSPB/NotesPPK"
APP_LICENSE = "MIT"

# ---------- пути к файлам и каталогам ----------

# v57: хелперы каталогов (перенесены из LauncherPPK core_v18.py).
# Директории на диске при импорте НЕ создаются — модуль остаётся чистым L0.


def get_base_dir() -> str:
    """
    Возвращает каталог расположения исполняемого скрипта или EXE.

    Для EXE-сборки (sys.frozen) — каталог рядом с NotesPPK.exe
    (os.path.realpath(sys.executable)), чтобы данные и резервные копии
    создавались строго рядом с исполняемым файлом, а не во временной
    папке _MEIPASS.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.realpath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_resource_dir() -> str:
    """
    Возвращает каталог встроенных ресурсов.

    При сборке PyInstaller --onefile ресурсы (totoro.ico, themes/*.tcl)
    распаковываются во временный каталог sys._MEIPASS; при запуске
    из исходников возвращается каталог приложения (get_base_dir()).
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return get_base_dir()


def get_data_dir() -> str:
    """
    Возвращает каталог пользовательских данных.

    Portable-режим: если рядом с приложением лежит portable.flag —
    данные хранятся в каталоге приложения (get_base_dir()).
    Иначе — %LOCALAPPDATA%\\NotesPPK (при отсутствии переменной
    окружения — домашний каталог пользователя).
    """
    if os.path.isfile(os.path.join(get_base_dir(), "portable.flag")):
        return get_base_dir()
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local_app, "NotesPPK")


# v57: константы каталогов (единый источник — функции выше).
BASE_DIR = get_base_dir()
_BASE_DIR = BASE_DIR  # совместимость со старыми импортами (_BASE_DIR в note_app_v60.py)
RESOURCE_DIR = get_resource_dir()
IS_PORTABLE = os.path.isfile(os.path.join(BASE_DIR, "portable.flag"))
DATA_DIR = get_data_dir()

# v57: рабочие данные — в DATA_DIR (portable: папка приложения,
# иначе %LOCALAPPDATA%\NotesPPK). Ресурсы — в RESOURCE_DIR (sys._MEIPASS).
DATA_FILE = os.path.join(DATA_DIR, "notes_data.json")
OLD_DATA_FILE = os.path.join(DATA_DIR, "заметки_data.json")  # старое имя (миграция)
TOKEN_FILE = os.path.join(DATA_DIR, "yd_token.json")
SYNC_FILE = os.path.join(DATA_DIR, "notes_sync.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "app_settings.json")

# Кольцо резервных копий данных: сдвигается перед каждой перезаписью основного
# файла (bak — свежая копия, bak3 — самая старая).
BACKUP_FILES = [DATA_FILE + ".bak", DATA_FILE + ".bak2", DATA_FILE + ".bak3"]

# Суточные снимки базы (v46): первая запись за день копирует notes_data.json
# в snapshots/notes_ГГГГ-ММ-ДД.json — точка отката на вчерашний день.
SNAPSHOT_DIR = os.path.join(DATA_DIR, "snapshots")
SNAPSHOT_KEEP = 7  # сколько суточных снимков хранить


def resource_path(name):
    """Путь к ресурсу: рядом с exe/скриптом или внутри one-file бандла PyInstaller."""
    return os.path.join(RESOURCE_DIR, name)


# Иконка окна (в панели задач и в заголовке)
ICON_FILE = resource_path("totoro.ico")

# ---------- Яндекс Диск ----------

REMOTE_DIR = "/NotesPPK"
REMOTE_FILENAME = "notes_data.json"  # имя открытого файла заметок на облаке
REMOTE_PATH = REMOTE_DIR + "/" + REMOTE_FILENAME
API_ROOT = "https://cloud-api.yandex.net/v1/disk"
REQUEST_TIMEOUT = 10  # секунд на любой сетевой запрос

# ---------- облачные провайдеры (шаг 1.1) ----------

PROVIDER_YANDEX = "yandex"          # Яндекс Диск (базовый провайдер)
PROVIDER_GDRIVE = "gdrive"          # Google Drive (подготовка)
DEFAULT_CLOUD_PROVIDER = PROVIDER_YANDEX  # провайдер по умолчанию
GDRIVE_TOKEN_FILE = os.path.join(DATA_DIR, "gdrive_token.json")
# Шаг 3.4a: раздельные файлы состояния синхронизации по провайдерам —
# у Яндекс Диска остаётся notes_sync.json (обратная совместимость),
# у Google Drive — собственный notes_sync_gdrive.json
GDRIVE_SYNC_FILE = os.path.join(DATA_DIR, "notes_sync_gdrive.json")

# ---------- E2E-шифрование заметок (шаг 4.1) ----------

E2E_MAGIC = b"NPPK1"                  # сигнатура зашифрованного блока
E2E_PBKDF2_ITERS = 200000             # итерации PBKDF2-HMAC-SHA256
E2E_REMOTE_FILENAME = "notes_data.enc"  # имя шифртекста на облаке
E2E_REMOTE_PATH = f"{REMOTE_DIR}/{E2E_REMOTE_FILENAME}"  # путь на ЯДиске
E2E_KEY_FILE = os.path.join(DATA_DIR, "e2e_key.json")  # мастер-пароль (DPAPI)

# ---------- Google Drive API и OAuth 2.0 (шаг 2.1) ----------

GDRIVE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GDRIVE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GDRIVE_API_ROOT = "https://www.googleapis.com/drive/v3"
GDRIVE_UPLOAD_ROOT = "https://www.googleapis.com/upload/drive/v3"
GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.appdata"
GDRIVE_REMOTE_FILENAME = "notes_data.json"
GDRIVE_CLIENT_ID = ""        # OAuth Client ID (заполнить из консоли Google Cloud)
GDRIVE_CLIENT_SECRET = ""    # OAuth Client Secret (заполнить из консоли Google Cloud)

# ---------- поле поиска ----------

# подсказка в пустом поле поиска (светло-серым; при вводе исчезает)
SEARCH_PLACEHOLDER = "Поиск…"
SEARCH_PH_COLOR = "#a0a0a0"

# ---------- параметры окна и списков ----------

WINDOW_GEOMETRY = "1100x650"   # начальный размер окна при первом запуске
WIN_COL_W_DEFAULT = 175        # ширина колонок разделов/заметок по умолчанию, px
WIN_COL_W_MIN = 120            # граница валидации сохранённой ширины колонок
WIN_COL_W_MAX = 400
MIN_WINDOW_EXTRA_WIDTH = 340   # прибавка к минимальной ширине: две колонки списков
                               # + редактор с полосами прокрутки по ширине
MIN_WINDOW_HEIGHT = 400        # минимальная высота окна (шапка, статус, заголовки,
                               # три кнопки и несколько строк списков — по высоте)
LIST_HEIGHT = 25               # число видимых строк в списке разделов (Treeview)

# ---------- шрифты интерфейса ----------

FONT_BANNER = ("Segoe UI", 9)             # баннер статуса в шапке
FONT_HEADER = ("Segoe UI", 11, "bold")    # заголовки колонок «Разделы»/«Заметки»
FONT_EDITOR = ("Consolas", 11)            # редактор заметки (моноширинный)
FONT_MONO_DIALOG = ("Courier New", 9)     # моноширинный текст в диалоге конфликта версий
FONT_DIALOG_LABEL = ("Segoe UI", 10)      # подпись в диалоге подключения Диска

# ---------- история правок ----------

UNDO_LIMIT = 200  # глубина истории отмены (редактор заметок и диалоги ввода имени)

# ---------- тайминги, миллисекунды ----------

IDLE_PUSH_MS = 10000      # пауза без правок, после которой выгружаем на Диск
IMMEDIATE_PUSH_MS = 300   # v55: мгновенная выгрузка после слияния и выбора
                          # в диалоге конфликта — без ожидания 10 секунд
REDRAW_MS = 300           # пауза после последней правки перед пересчётом ссылок/подсветки (v46)
SEARCH_RECOUNT_MS = 250   # пауза после набора запроса перед пересчётом результатов поиска (v46)
RETRY_PUSH_MS = 15000     # пауза авто-повтора выгрузки после сбоя связи
RETRY_STARTUP_MS = 3000   # пауза авто-повтора стартовой синхронизации (v44)

# ---------- темы оформления (v51, v60: палитры Forest-ttk-theme) ----------
# Каждая тема — словарь цветов. v60: основные цвета приведены в полное
# соответствие с палитрами LauncherPPK (core_v18.py THEMES: windows/day/night)
# для локальной темы Forest-ttk-theme из themes/ (без pip-зависимостей):
# фирменный акцент #217346 (standard/night) и #C97A16 (day), фоны
# #FFFFFF / #FFFDF4 / #313131. Ключ "ttk_theme" задаёт имя .tcl-темы
# в папке themes/ для загрузки через tk.call("source", ...).
# Специфичные ключи NotesPPK (banner_*, search_*, link, strip_*, menu_*
# и др.) сохранены и гармонизированы с новыми палитрами.
THEMES = {
    "standard": {
        "ttk_theme": "forest-light",
        "win_bg": "#ffffff", "win_fg": "#313131",
        "text_bg": "#ffffff", "text_fg": "#313131",
        "editor_disabled_bg": "#eeeeee",
        "select_bg": "#d9ece1", "select_fg": "#313131",
        "insert": "#313131",
        "entry_bg": "#ffffff", "entry_fg": "#313131",
        "search_entry_fg": "#313131", "placeholder": "#8c8c8c",
        "tree_bg": "#ffffff", "tree_fg": "#313131",
        "btn_bg": "#ffffff", "btn_fg": "#313131",
        "btn_active": "#d9ece1",
        "border": "#d0d0d0",
        "strip_bg": "#f3f3f3", "strip_corner": "#d0d0d0",
        "link": "#0078d7", "hint_fg": "#595959",
        "search_hit": "#fff3a0", "search_cur": "#ffc78f",
        "banner_green": "#c8ebd6", "banner_yellow": "#fbf0d9",
        "banner_red": "#f5d6d3", "banner_gray": "#f3f3f3",
        "banner_fg": "#313131", "banner_red_fg": "#c42b1c",
        "menu_bg": "#ffffff", "menu_fg": "#313131",
        "menu_active_bg": "#d9ece1",
        "menu_active_fg": "#313131",
        "menu_disabled": "#8c8c8c", "status_fg": "#313131",
    },
    "day": {
        "ttk_theme": "forest-day",
        "win_bg": "#fffdf4", "win_fg": "#2f2a1e",
        "text_bg": "#fffdf4", "text_fg": "#2f2a1e",
        "editor_disabled_bg": "#f5eed8",
        "select_bg": "#f4e2be", "select_fg": "#2f2a1e",
        "insert": "#2f2a1e",
        "entry_bg": "#fffdf4", "entry_fg": "#2f2a1e",
        "search_entry_fg": "#2f2a1e", "placeholder": "#7a7260",
        "tree_bg": "#fffdf4", "tree_fg": "#2f2a1e",
        "btn_bg": "#fffdf4", "btn_fg": "#2f2a1e",
        "btn_active": "#f4e2be",
        "border": "#d8cca8",
        "strip_bg": "#f5eed8", "strip_corner": "#d8cca8",
        "link": "#c97a16", "hint_fg": "#5e5747",
        "search_hit": "#ffe9a0", "search_cur": "#ffcf8f",
        "banner_green": "#d2ecc8", "banner_yellow": "#f4e2be",
        "banner_red": "#f3d3ce", "banner_gray": "#f5eed8",
        "banner_fg": "#2f2a1e", "banner_red_fg": "#b82a1e",
        "menu_bg": "#fffdf4", "menu_fg": "#2f2a1e",
        "menu_active_bg": "#f4e2be", "menu_active_fg": "#2f2a1e",
        "menu_disabled": "#7a7260", "status_fg": "#2f2a1e",
    },
    "night": {
        "ttk_theme": "forest-dark",
        "win_bg": "#313131", "win_fg": "#eeeeee",
        "text_bg": "#292929", "text_fg": "#eeeeee",
        "editor_disabled_bg": "#242424",
        "select_bg": "#254a36", "select_fg": "#eeeeee",
        "insert": "#eeeeee",
        "entry_bg": "#292929", "entry_fg": "#eeeeee",
        "search_entry_fg": "#eeeeee", "placeholder": "#7a7a7a",
        "tree_bg": "#292929", "tree_fg": "#eeeeee",
        "btn_bg": "#3a3a3a", "btn_fg": "#eeeeee",
        "btn_active": "#254a36",
        "border": "#525252",
        "strip_bg": "#282828", "strip_corner": "#525252",
        "link": "#38b770", "hint_fg": "#b5b5b5",
        "search_hit": "#4a4426", "search_cur": "#6b4a2a",
        "banner_green": "#28593d", "banner_yellow": "#4a3f14",
        "banner_red": "#4a1f1f", "banner_gray": "#282828",
        "banner_fg": "#eeeeee", "banner_red_fg": "#f27066",
        "menu_bg": "#383838", "menu_fg": "#eeeeee",
        "menu_active_bg": "#254a36", "menu_active_fg": "#eeeeee",
        "menu_disabled": "#7a7a7a", "status_fg": "#eeeeee",
    },
}