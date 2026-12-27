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

APP_VERSION = "v59"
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

    При сборке PyInstaller --onefile ресурсы (totoro.ico) распаковываются
    во временный каталог sys._MEIPASS; при запуске из исходников
    возвращается каталог приложения (get_base_dir()).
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
_BASE_DIR = BASE_DIR  # совместимость со старыми импортами (_BASE_DIR в note_app_v59.py)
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

# ---------- темы оформления (v51) ----------
# Каждая тема — словарь цветов. «standard» повторяет классическую светлую
# палитру Windows явными hex-кодами (без системных констант), чтобы тема
# одинаково выглядела на едином движке ttk clam и не сдвигала интерфейс.
THEMES = {
    "standard": {
        "win_bg": "#f0f0f0", "win_fg": "#000000",
        "text_bg": "#ffffff", "text_fg": "#000000",
        "editor_disabled_bg": "#f2f2f2",
        "select_bg": "#0078d7", "select_fg": "#ffffff",
        "insert": "#000000",
        "entry_bg": "#ffffff", "entry_fg": "#000000",
        "search_entry_fg": "#000000", "placeholder": "#a0a0a0",
        "tree_bg": "#ffffff", "tree_fg": "#000000",
        "btn_bg": "#e1e1e1", "btn_fg": "#000000",
        "btn_active": "#e5f1fb",
        "border": "#000000",
        "strip_bg": "#e6e6e6", "strip_corner": "#d4d4d4",
        "link": "#1155cc", "hint_fg": "#555555",
        "search_hit": "#fff3a0", "search_cur": "#ffc78f",
        "banner_green": "#d9f2d9", "banner_yellow": "#fdf3d0",
        "banner_red": "#fbd9d9", "banner_gray": "#ececec",
        "banner_fg": "#1f1f1f", "banner_red_fg": "#8a1f1f",
        "menu_bg": "#f0f0f0", "menu_fg": "#000000",
        "menu_active_bg": "#0078d7",
        "menu_active_fg": "#ffffff",
        "menu_disabled": "#a0a0a0", "status_fg": "#000000",
    },
    "day": {
        "win_bg": "#faf7f0", "win_fg": "#33332d",
        "text_bg": "#fffdf7", "text_fg": "#2d2d28",
        "editor_disabled_bg": "#efe9dc",
        "select_bg": "#f5d76e", "select_fg": "#33332d",
        "insert": "#2d2d28",
        "entry_bg": "#fffdf7", "entry_fg": "#2d2d28",
        "search_entry_fg": "#2d2d28", "placeholder": "#b0a58c",
        "tree_bg": "#fffdf7", "tree_fg": "#2d2d28",
        "btn_bg": "#f3ead6", "btn_fg": "#33332d",
        "btn_active": "#e8dcb8",
        "border": "#000000",
        "strip_bg": "#e8dfc9", "strip_corner": "#d8cba8",
        "link": "#0b5cd5", "hint_fg": "#7a7260",
        "search_hit": "#ffe9a0", "search_cur": "#ffcf8f",
        "banner_green": "#d8f0cf", "banner_yellow": "#fdf0c8",
        "banner_red": "#fbd6d0", "banner_gray": "#efeadd",
        "banner_fg": "#33332d", "banner_red_fg": "#9c2f22",
        "menu_bg": "#faf7f0", "menu_fg": "#33332d",
        "menu_active_bg": "#f0e4c4", "menu_active_fg": "#33332d",
        "menu_disabled": "#b0a58c", "status_fg": "#33332d",
    },
    "night": {
        "win_bg": "#1e1e1e", "win_fg": "#dcdcdc",
        "text_bg": "#1e1e1e", "text_fg": "#dcdcdc",
        "editor_disabled_bg": "#262626",
        "select_bg": "#2d5a8a", "select_fg": "#ffffff",
        "insert": "#dcdcdc",
        "entry_bg": "#252526", "entry_fg": "#dcdcdc",
        "search_entry_fg": "#dcdcdc", "placeholder": "#777777",
        "tree_bg": "#1e1e1e", "tree_fg": "#dcdcdc",
        "btn_bg": "#333333", "btn_fg": "#dcdcdc",
        "btn_active": "#454545",
        "border": "#000000",
        "strip_bg": "#333333", "strip_corner": "#3d3d3d",
        "link": "#6cb6ff", "hint_fg": "#9a9a9a",
        "search_hit": "#4a4426", "search_cur": "#6b4a2a",
        "banner_green": "#1f3a1f", "banner_yellow": "#4a3f14",
        "banner_red": "#4a1f1f", "banner_gray": "#2d2d2d",
        "banner_fg": "#dcdcdc", "banner_red_fg": "#ff9a9a",
        "menu_bg": "#252526", "menu_fg": "#dcdcdc",
        "menu_active_bg": "#3d5a80", "menu_active_fg": "#ffffff",
        "menu_disabled": "#777777", "status_fg": "#dcdcdc",
    },
}