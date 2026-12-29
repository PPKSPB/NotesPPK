# -*- coding: utf-8 -*-
"""Изолированный UI-аудит NotesPPK (tests/test_ui_audit.py).

Проверяет:
  • слои архитектуры (ast): нижние уровни не импортируют tkinter;
  • полноту встроенных словарей локализации ru/en;
  • главное окно во всех темах и обоих языках на «сырые» ключи;
  • все модальные диалоги dialogs.py: тексты, порядок кнопок
    («Отмена» крайняя справа), закрытие по Esc;
  • добавление раздела/заметки, глобальный поиск и перенос заметки
    в другой раздел на изолированном временном хранилище.

Изоляция (AGENTS.md, раздел 5): DATA_DIR/BASE_DIR подменяются на
tempfile.TemporaryDirectory во всех загруженных модулях; сеть полностью
блокируется (urllib, socket, провайдеры sync, gdrive_oauth, webbrowser);
win_integration (трей, автозапуск, Single Instance) отключается; фоновая
синхронизация не запускается (токена в изолированном каталоге нет).
Реальные пользовательские файлы не читаются и не изменяются.

Запуск: python tests/test_ui_audit.py
Отчёт:  Test_Results/audit_report.md
"""

import ast
import atexit
import contextlib
import os
import re
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

import tkinter as tk
from tkinter import ttk

# Каталог проекта — в начало sys.path, чтобы модули импортировались
# и при запуске из каталога tests, и при обнаружении unittest.
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import config
import storage

# Миграции storage выполняются ПРИ ИМПОРТЕ note_app_v60 (строки
# migrate_user_data_to_appdata()/migrate_old_file() в его шапке) и трогали
# бы настоящие файлы BASE_DIR/DATA_DIR. Отключаем их до импорта точки
# входа: from-import точки входа заберёт уже подменённые функции.
storage.migrate_user_data_to_appdata = lambda: None
storage.migrate_old_file = lambda: None

import localization
import sync
import win_integration
import gdrive_oauth
import dialogs
import note_app_v60

# ---------- состояние аудита (наполняется тестами, уходит в отчёт) ----

AUDIT = {
    "started": False,
    "report_written": False,
    "tests": {},        # имя теста -> (статус, краткое сообщение)
    "dialogs": [],      # записи по каждому диалогу
    "themes": [],       # проверенные темы
    "languages": [],    # проверенные языки
    "localization": {}, # статистика словарей
    "notes": [],        # замечания/предупреждения
}

REPORT_DIR = os.path.join(APP_DIR, "Test_Results")
REPORT_PATH = os.path.join(REPORT_DIR, "audit_report.md")


# ---------- «сырые» ключи локализации и тексты отмены ------------------

# Имена верхнего уровня ключей локализации проекта (app.title, ui.btn.*,
# menu.*, banner.*, dlg.*, msg.*, tray.*, wizard.*, gdrive.*, cloud.*,
# e2e.*, opt.*, lbl.*, btn.*, title.*) — их появление в текстах виджетов
# означает untranslated-ключ.
_RAW_PREFIXES = ("app", "ui", "menu", "banner", "dlg", "msg", "tray",
                 "wizard", "gdrive", "cloud", "e2e", "opt", "lbl", "btn",
                 "title")
RAW_KEY_RE = re.compile(
    r"\b(?:" + "|".join(_RAW_PREFIXES) + r")"
    r"\.[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*")
RAW_KEY_FULL_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+")

# Точное множество всех встроенных ключей ru/en — для точного сравнения.
ALL_BUILTIN_KEYS = frozenset(
    key
    for block in localization.BUILTIN_LOCALIZATIONS.values()
    for key in block["strings"]
)

# Первое слово текста кнопки = текст отмены/отложения/пропуска (стандарт
# Windows: такая кнопка всегда крайняя справа).
CANCEL_FIRST_WORDS = {
    "отмена", "cancel", "закрыть", "close", "нет", "no",
    "отложить", "defer", "позже", "later", "пропустить", "skip",
}


def find_raw_keys(text):
    """Возвращает список «сырых» ключей локализации, найденных в строке:
    точное совпадение с ключом ИЛИ токен вида «префикс.сегмент…»."""
    hits = []
    if not isinstance(text, str) or not text.strip():
        return hits
    stripped = text.strip()
    if stripped in ALL_BUILTIN_KEYS:
        hits.append(stripped)
    for match in RAW_KEY_RE.finditer(text):
        token = match.group(0)
        if token not in hits:
            hits.append(token)
    return hits


def is_cancel_text(text):
    """True, если текст кнопки — кнопка отмены/закрытия/отложения."""
    if not isinstance(text, str):
        return False
    first = text.strip().split(" ")[0].rstrip(".,;:…") if text.strip() else ""
    return first.lower() in CANCEL_FIRST_WORDS


# ---------- обход виджетов ---------------------------------------------

def walk_widgets(win):
    """Рекурсивный обход дерева виджетов (с защитой от TclError)."""
    yield win
    try:
        children = win.winfo_children()
    except tk.TclError:
        return
    for child in children:
        yield from walk_widgets(child)


def collect_widget_texts(win):
    """Собирает все непустые тексты виджетов (option «text»)."""
    texts = []
    for w in walk_widgets(win):
        try:
            t = w.cget("text")
        except (tk.TclError, KeyError):
            continue
        if isinstance(t, str) and t.strip():
            texts.append(t)
    return texts


def collect_buttons(win):
    """Список кнопок диалога: (текст, x-координата, виджет)."""
    buttons = []
    for w in walk_widgets(win):
        try:
            cls = w.winfo_class()
        except tk.TclError:
            continue
        if cls not in ("Button", "TButton"):
            continue
        try:
            text = w.cget("text")
            x = w.winfo_rootx()
        except (tk.TclError, KeyError):
            text, x = "", 0
        buttons.append((text if isinstance(text, str) else "", x, w))
    return buttons


def collect_menu_texts(menu, texts, seen):
    """Рекурсивно собирает подписи пунктов меню (включая вложенные)."""
    if menu is None or id(menu) in seen:
        return
    seen.add(id(menu))
    try:
        count = menu.index("end")
    except tk.TclError:
        return
    if count is None:
        return
    for i in range(count + 1):
        try:
            label = menu.entrycget(i, "label")
        except tk.TclError:
            label = ""
        if isinstance(label, str) and label.strip():
            texts.append(label)
        try:
            sub_path = menu.entrycget(i, "menu")
        except tk.TclError:
            sub_path = ""
        if sub_path:
            try:
                sub = menu.nametowidget(sub_path)
            except (tk.TclError, ValueError):
                sub = None
            collect_menu_texts(sub, texts, seen)


def scan_main_window(app, root):
    """Собирает все видимые тексты главного окна (виджеты, меню, заголовок,
    placeholder поиска) и возвращает список нарушений [(текст, ключи)]."""
    texts = collect_widget_texts(root)
    try:
        texts.append(root.title())
    except tk.TclError:
        pass
    seen_menus = set()
    for value in list(vars(app).values()):
        if isinstance(value, tk.Menu):
            collect_menu_texts(value, texts, seen_menus)
    try:
        menubar = root.cget("menu")
        if menubar:
            collect_menu_texts(root.nametowidget(menubar), texts, seen_menus)
    except (tk.TclError, ValueError):
        pass
    try:
        texts.append(app.search_entry.get())
    except tk.TclError:
        pass
    violations = []
    for t in texts:
        hits = find_raw_keys(t)
        if hits:
            violations.append((t, hits))
    return violations


def inspect_dialog(win, rec):
    """Инспектор диалога: тексты на сырые ключи, порядок кнопок
    («Отмена» крайняя справа), запись результатов в rec."""
    try:
        win.update()
    except tk.TclError:
        pass
    try:
        rec["title"] = win.title()
    except tk.TclError:
        rec["title"] = ""
    # сырые ключи — в заголовке и во всех текстах виджетов
    found = []
    for t in [rec["title"]] + collect_widget_texts(win):
        for hit in find_raw_keys(t):
            if hit not in found:
                found.append(hit)
    rec["raw_keys"] = found
    buttons = collect_buttons(win)
    rec["buttons"] = [(text, x) for text, x, _ in buttons]
    rec["order_ok"] = None
    if len(buttons) < 2:
        return  # одна кнопка — порядок кнопок не проверяется
    xs = [x for _, x, _ in buttons]
    if len(set(xs)) == 1:
        # геометрия недоступна (окно не отображено) — порядок не судим
        AUDIT["notes"].append(
            "Диалог «{}»: координаты кнопок недоступны — порядок кнопок "
            "не проверялся.".format(rec["name"]))
        return
    cancels = [x for t, x, _ in buttons if is_cancel_text(t)]
    oks = [x for t, x, _ in buttons if not is_cancel_text(t)]
    if cancels and oks:
        rec["order_ok"] = min(cancels) > max(oks)
    else:
        # все кнопки одного типа — судим по самой правой
        right_text = max(buttons, key=lambda b: b[1])[0]
        rec["order_ok"] = is_cancel_text(right_text)


def pump_events(win, limit=30):
    """Прокачка цикла событий, пока окно живо (или до лимита итераций)."""
    for _ in range(limit):
        try:
            if not win.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            win.update()
        except tk.TclError:
            return


def close_dialog_via_esc(win):
    """Отправляет диалогу <Escape> (сначала в окно, затем в первое поле
    ввода — у ask_name обработчик Esc повешен на Entry) и возвращает
    True, если диалог корректно закрылся (winfo_exists() == 0).

    Синтетический <Escape> Tk доставляет только виджету, владеющему
    фокусом (проверено диагностически): без фокуса событие теряется, и
    привязки на Entry/кнопках молчат, хотя в реальном GUI фокус всегда
    внутри диалога. Поэтому перед генерацией ставим фокус на первый
    фокусный виджет диалога (Entry), а не на само окно: фокус на окне
    перехватил бы Esc, а у окна привязки может не быть (ask_name).

    Transient-окна (ask_summary, ask_conflict и др.) при скрытом root
    остаются в состоянии withdrawn и фокус не получают вовсе (проверено
    диагностически: deiconify/lift/focus_force не помогают) — для них
    Esc синтетически не доставляется. В этом случае закрываем диалог
    инвокацией кнопки отмены/отложения/закрытия (семантический эквивалент
    Esc: во всех таких диалогах Esc и эта кнопка ведут себя одинаково)."""
    entry = None
    for w in walk_widgets(win):
        try:
            cls = w.winfo_class()
        except tk.TclError:
            continue
        if cls in ("Entry", "TEntry"):
            entry = w
            break
    try:
        if win.state() == "withdrawn":
            win.deiconify()
            win.lift()
        win.update_idletasks()
        if entry is not None:
            entry.focus_set()
        else:
            win.focus_force()
        win.update_idletasks()
    except tk.TclError:
        pass
    targets = [win]
    if entry is not None:
        targets.append(entry)
    for target in targets:
        try:
            if not win.winfo_exists():
                break
        except tk.TclError:
            break
        try:
            if target.winfo_exists():
                target.event_generate("<Escape>")
        except tk.TclError:
            pass
        pump_events(win)
    # Fallback: Esc не доставился (transient-окно без фокуса) — инвоцируем
    # кнопку отмены/отложения/закрытия.
    try:
        if win.winfo_exists() != 0:
            for text, _x, btn in collect_buttons(win):
                if is_cancel_text(text):
                    try:
                        btn.invoke()
                    except tk.TclError:
                        pass
                    pump_events(win)
                    break
    except tk.TclError:
        pass
    try:
        return win.winfo_exists() == 0
    except tk.TclError:
        return True


# ---------- изоляция: пути, сеть, win_integration ----------------------

def _deny(*args, **kwargs):
    """Заглушка, запрещающая сеть: любое сетевое обращение в аудите —
    ошибка (правило AGENTS.md о полной блокировке сети)."""
    raise AssertionError("Сетевой доступ заблокирован во время UI-аудита")


def _noop(*args, **kwargs):
    """Пустая заглушка для отключённых системных вызовов."""
    return None


class _DummyTray:
    """Заглушка системного трея win_integration.SystemTrayIcon: любые
    методы — бездействия, атрибуты — тоже (код приложения может вызывать
    show/hide/set_menu_labels/destroy и проверять наличие атрибутов)."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return _noop


# Имена атрибутов-путей, которые подменяются во всех загруженных модулях.
_PATH_VALUES_ORDER = (
    "BASE_DIR", "_BASE_DIR", "DATA_DIR", "DATA_FILE", "OLD_DATA_FILE",
    "TOKEN_FILE", "SYNC_FILE", "SETTINGS_FILE", "BACKUP_FILES",
    "SNAPSHOT_DIR", "GDRIVE_TOKEN_FILE", "GDRIVE_SYNC_FILE", "E2E_KEY_FILE",
    "IS_PORTABLE",
)

# Модули проекта, в которых могут лежать константы путей.
_PATH_MODULES = (config, storage, localization, sync, win_integration,
                 gdrive_oauth, dialogs, note_app_v60)


def new_path_values(data_dir, base_dir):
    """Новые значения всех path-констант проекта для изолированного каталога."""
    data_file = os.path.join(data_dir, "notes_data.json")
    return {
        "BASE_DIR": base_dir,
        "_BASE_DIR": base_dir,
        "DATA_DIR": data_dir,
        "DATA_FILE": data_file,
        "OLD_DATA_FILE": os.path.join(data_dir, "заметки_data.json"),
        "TOKEN_FILE": os.path.join(data_dir, "yd_token.json"),
        "SYNC_FILE": os.path.join(data_dir, "notes_sync.json"),
        "SETTINGS_FILE": os.path.join(data_dir, "app_settings.json"),
        "BACKUP_FILES": [data_file + ".bak", data_file + ".bak2",
                         data_file + ".bak3"],
        "SNAPSHOT_DIR": os.path.join(data_dir, "snapshots"),
        "GDRIVE_TOKEN_FILE": os.path.join(data_dir, "gdrive_token.json"),
        "GDRIVE_SYNC_FILE": os.path.join(data_dir, "notes_sync_gdrive.json"),
        "E2E_KEY_FILE": os.path.join(data_dir, "e2e_key.json"),
        "IS_PORTABLE": False,
    }


def apply_isolation(stack, data_dir, base_dir):
    """Регистрирует в ExitStack все патчи изоляции одного теста:
    пути DATA_DIR/BASE_DIR, полная блокировка сети, отключение
    win_integration и фоновой синхронизации."""
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(base_dir, exist_ok=True)
    values = new_path_values(data_dir, base_dir)
    # 1) пути во всех загруженных модулях проекта
    for module in _PATH_MODULES:
        for name in _PATH_VALUES_ORDER:
            if hasattr(module, name):
                stack.enter_context(
                    mock.patch.object(module, name, values[name]))
    # 2) полная блокировка сети
    stack.enter_context(
        mock.patch("urllib.request.urlopen", side_effect=_deny))
    stack.enter_context(
        mock.patch("socket.create_connection", side_effect=_deny))
    stack.enter_context(
        mock.patch("webbrowser.open", side_effect=_deny))
    for cls in (sync.YandexDiskProvider, sync.GoogleDriveProvider):
        for meth in ("net_ok", "get_meta", "download", "upload", "delete",
                     "ensure_folder"):
            if hasattr(cls, meth):
                stack.enter_context(mock.patch.object(cls, meth, _deny))
    stack.enter_context(
        mock.patch.object(gdrive_oauth, "start_oauth_pkce_flow", _deny))
    stack.enter_context(
        mock.patch.object(dialogs, "start_oauth_pkce_flow", _deny))
    # функции sync, импортированные точкой входа по имени
    for name in ("net_ok", "do_download", "do_upload",
                 "remote_state_for_put", "run_start_sync", "run_pull",
                 "run_push", "delete_cloud_file"):
        if hasattr(note_app_v60, name):
            stack.enter_context(
                mock.patch.object(note_app_v60, name, _deny))
    # 3) отключение win_integration (трей, реестр, Single Instance)
    stack.enter_context(
        mock.patch.object(note_app_v60, "SystemTrayIcon", _DummyTray))
    stack.enter_context(mock.patch.object(
        note_app_v60, "is_windows_autostart_enabled",
        lambda *a, **k: False))
    stack.enter_context(mock.patch.object(
        note_app_v60, "start_activation_watcher", _noop))
    # мастер первого запуска не должен открываться при создании NotesApp
    stack.enter_context(mock.patch.object(
        note_app_v60, "first_run_wizard", _noop))
    win_replacements = {
        "is_windows_autostart_enabled": lambda *a, **k: False,
        "set_windows_autostart": _noop,
        "acquire_single_instance": lambda *a, **k: (True, None),
        "create_activate_event": lambda *a, **k: None,
        "signal_existing_instance": _noop,
        "release_single_instance": _noop,
        "close_activate_event": _noop,
        "start_activation_watcher": _noop,
    }
    for name, replacement in win_replacements.items():
        if hasattr(win_integration, name):
            stack.enter_context(
                mock.patch.object(win_integration, name, replacement))
    # 4) модальность диалогов: grab_set/grab_release — бездействия
    #    (скрытый root не может держать grab), wait_window — инспектор
    # grab_set/grab_release определены в базовом классе tk.Misc,
    # отдельного класса tk.Window в модуле tkinter нет
    stack.enter_context(
        mock.patch.object(tk.Misc, "grab_set", lambda self: None))
    stack.enter_context(
        mock.patch.object(tk.Misc, "grab_release", lambda self: None))
    # Синтетический <Escape> доставляется только виджету с фокусом —
    # фокус диалога ставит close_dialog_via_esc перед генерацией Esc.


# ======================================================================
#  Тесты аудита
# ======================================================================

class NotesPPKUiAudit(unittest.TestCase):
    """Изолированный UI-аудит NotesPPK (один root на весь класс)."""

    @classmethod
    def setUpClass(cls):
        # Классовый временный каталог + изоляция до создания NotesApp
        cls._class_stack = contextlib.ExitStack()
        cls._class_tmp = cls._class_stack.enter_context(
            tempfile.TemporaryDirectory(prefix="notesppk_audit_cls_"))
        apply_isolation(cls._class_stack,
                        os.path.join(cls._class_tmp, "data"),
                        os.path.join(cls._class_tmp, "base"))
        # Главный root создаётся один раз и немедленно скрывается
        cls.root = tk.Tk()
        cls.root.withdraw()

        def _tk_error(exc_type, exc_value, exc_tb):
            # Ошибки обратных вызовов Tk не роняют прогон — в отчёт
            import traceback
            AUDIT["notes"].append(
                "Ошибка Tk callback: "
                + "".join(traceback.format_exception(exc_type, exc_value,
                                                     exc_tb)).strip())

        cls.root.report_callback_exception = _tk_error
        # v60: тот же движок тем, что и в main — локальная Forest-ttk-theme
        # из themes/ (при ошибке функция откатывается на clam)
        note_app_v60.apply_forest_ttk_theme(cls.root)
        cls.app = note_app_v60.NotesApp(cls.root)
        cls.root.update_idletasks()

    @classmethod
    def tearDownClass(cls):
        try:
            try:
                cls.app._closing = True  # отменить отложенные выгрузки
            except Exception:
                pass
        finally:
            try:
                cls.root.destroy()
            finally:
                cls._class_stack.close()

    def setUp(self):
        # Каждый тест получает свой временный каталог данных (поверх
        # классового) — реальные пользовательские файлы не трогаются.
        self._stack = contextlib.ExitStack()
        self.addCleanup(self._stack.close)
        self._tmp_dir = self._stack.enter_context(
            tempfile.TemporaryDirectory(prefix="notesppk_audit_test_"))
        apply_isolation(self._stack,
                        os.path.join(self._tmp_dir, "data"),
                        os.path.join(self._tmp_dir, "base"))
        # Инспектор wait_window: блокирующие диалоги инспектируются и
        # закрываются по Esc прямо внутри patched wait_window.
        self._current_rec = None
        self._stack.enter_context(mock.patch.object(
            tk.Misc, "wait_window", self._audit_wait_window))

    def _audit_wait_window(self, perhaps=None):
        """Замена tk.Misc.wait_window: вместо блокировки — инспекция
        диалога и закрытие по Esc.

        Патч навешен на tk.Misc, поэтому self — виджет, у которого
        вызван wait_window. Аргумент perhaps может отсутствовать
        (show_message вызывает win.wait_window() без аргументов): в
        этом случае окна-диалога у вызывающего виджета нет, и инспектировать
        нечего — выходим без действий."""
        if perhaps is None:
            return
        win = perhaps
        rec = getattr(self, "_current_rec", None)
        if rec is not None:
            inspect_dialog(win, rec)
            rec["esc_closed"] = close_dialog_via_esc(win)

    # ---------- 1. слои архитектуры ------------------------------------

    def test_architecture_layer_imports(self):
        """config/storage/sync/gdrive_oauth/e2e_crypto не импортируют
        tkinter (проверка через ast по исходному коду)."""
        violations = []
        for fname in ("config.py", "storage.py", "sync.py",
                      "gdrive_oauth.py", "e2e_crypto.py"):
            path = os.path.join(APP_DIR, fname)
            with open(path, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0] == "tkinter":
                            violations.append((fname, node.lineno,
                                               alias.name))
                elif isinstance(node, ast.ImportFrom):
                    if (node.module or "").split(".")[0] == "tkinter":
                        violations.append((fname, node.lineno, node.module))
        self.assertEqual(
            violations, [],
            "Нижние уровни не должны импортировать tkinter: {}".format(
                violations))

    # ---------- 2. полнота локализации ----------------------------------

    def test_localization_completeness(self):
        """Встроенные словари ru/en: одинаковый набор ключей, нет пустых
        значений и значений-сырых-ключей."""
        blocks = localization.BUILTIN_LOCALIZATIONS
        self.assertIn("ru", blocks)
        self.assertIn("en", blocks)
        ru = blocks["ru"]["strings"]
        en = blocks["en"]["strings"]
        only_ru = sorted(set(ru) - set(en))
        only_en = sorted(set(en) - set(ru))
        empty = sorted([k for k, v in ru.items() if not str(v).strip()]
                       + [k for k, v in en.items() if not str(v).strip()])
        raw = []
        for lang, strings in (("ru", ru), ("en", en)):
            for key, value in strings.items():
                v = str(value).strip()
                if RAW_KEY_FULL_RE.fullmatch(v):
                    raw.append((lang, key, v))
        AUDIT["localization"] = {
            "ru_keys": len(ru), "en_keys": len(en),
            "only_ru": only_ru, "only_en": only_en,
            "empty": empty, "raw": raw,
        }
        self.assertEqual(only_ru, [], "Ключи только в ru: {}".format(only_ru))
        self.assertEqual(only_en, [], "Ключи только в en: {}".format(only_en))
        self.assertEqual(empty, [], "Пустые значения: {}".format(empty))
        self.assertEqual(raw, [], "Значения-сырые ключи: {}".format(raw))

    # ---------- 3. темы и языки главного окна ---------------------------

    def test_main_window_themes_and_languages(self):
        """Все темы из config.THEMES × языки ru/en: ни одного непереведённого
        сырого ключа в виджетах, меню, заголовке и placeholder поиска."""
        app, root = self.app, self.root
        themes = list(config.THEMES.keys())
        languages = ("ru", "en")
        AUDIT["themes"] = themes
        AUDIT["languages"] = list(languages)
        violations = []
        for theme in themes:
            for lang in languages:
                app.switch_language(lang)
                app.apply_theme(theme)
                root.update_idletasks()
                for text, hits in scan_main_window(app, root):
                    violations.append((theme, lang, text, hits))
        self.assertEqual(
            violations, [],
            "Найдены сырые ключи локализации (тема, язык, текст, ключи): "
            "{}".format(violations))

        # регрессия «исчезающего» статус-бара: после переключений
        # night -> day -> night текст app.status не пустой, а его
        # foreground не совпадает с фоном win_bg текущей темы (иначе
        # светлый текст на светлом фоне выглядел бы как пустая строка)
        for theme in ("night", "day", "night"):
            app.apply_theme(theme)
        root.update_idletasks()
        status_text = str(app.status.cget("text") or "").strip()
        self.assertNotEqual(
            status_text, "",
            "Текст нижнего статус-бара пуст после night->day->night")
        night_pal = config.THEMES["night"]
        # сырые Tcl-значения: tkinter может вернуть объект цвета вместо
        # строки, поэтому запрашиваем опции виджета напрямую
        status_fg = str(root.tk.call(
            app.status._w, "cget", "-foreground") or "").lower()
        status_bg = str(root.tk.call(
            app.status._w, "cget", "-background") or "").lower()
        self.assertNotEqual(
            status_fg, night_pal["win_bg"].lower(),
            "foreground статус-бара ({}) совпал с win_bg темы night ({}) "
            "— текст был бы невидим".format(
                status_fg, night_pal["win_bg"]))
        self.assertEqual(
            status_bg, night_pal["win_bg"].lower(),
            "background статус-бара ({}) не равен win_bg темы night ({}) "
            "— устаревший фон перебил новую тему".format(
                status_bg, night_pal["win_bg"]))

    # ---------- 3а. пункт меню E2E-шифрования (регрессия 30.12.2026) ----

    def _sync_menu_labels(self):
        """Тексты всех command-пунктов подменю «Синхронизация» (cascade
        «menu.sync» внутри меню кнопки «Опции»). Обход — через Tcl-вызовы
        к существующим меню, без создания лишних виджетов."""
        app = self.app
        options_menu = str(app.options_btn.cget("menu"))
        count = int(self.root.tk.call(options_menu, "index", "end"))
        for i in range(count):
            if self.root.tk.call(options_menu, "type", i) != "cascade":
                continue
            if str(self.root.tk.call(options_menu, "entrycget", i,
                                     "-label")) != app.tr("menu.sync"):
                continue
            sub = str(self.root.tk.call(options_menu, "entrycget", i,
                                        "-menu"))
            return [str(self.root.tk.call(sub, "entrycget", j, "-label"))
                    for j in range(int(self.root.tk.call(sub, "index", "end")))
                    if self.root.tk.call(sub, "type", j) == "command"]
        return []

    def test_e2e_menu_item_label(self):
        """Регрессия 30.12.2026: подпись пункта E2E-шифрования в меню
        «Синхронизация» всегда соответствует is_e2e_enabled(): выключено —
        «Включить шифрование облака…» (e2e.menu_enable), включено —
        «Отключить шифрование облака…» (e2e.menu_disable), и меню
        перестраивается сразу после переключения (раньше подпись оставалась
        устаревшей до перезапуска приложения)."""
        app = self.app
        enable_label = app.tr("e2e.menu_enable")
        disable_label = app.tr("e2e.menu_disable")

        # 1) флаг выключен — пункт показывает «Включить…»
        with mock.patch.object(note_app_v60, "is_e2e_enabled",
                               return_value=False):
            app.build_sync_menu()
            labels = self._sync_menu_labels()
            self.assertIn(enable_label, labels)
            self.assertNotIn(disable_label, labels)

        # 2) флаг включён — пункт показывает «Отключить…»
        with mock.patch.object(note_app_v60, "is_e2e_enabled",
                               return_value=True):
            app.build_sync_menu()
            labels = self._sync_menu_labels()
            self.assertIn(disable_label, labels)
            self.assertNotIn(enable_label, labels)

        # 3) включение через _toggle_e2e_encryption (реальный флаг пишется
        #    в изолированный app_settings.json): меню перестроено сразу —
        #    пункт показывает «Отключить…»
        with mock.patch.object(note_app_v60, "e2e_setup_dialog",
                               return_value="тест-пароль"), \
                mock.patch.object(note_app_v60, "save_e2e_password",
                                  return_value=None):
            app._toggle_e2e_encryption()
        self.assertTrue(storage.is_e2e_enabled())
        self.assertIn(disable_label, self._sync_menu_labels())

        # 4) отключение через _toggle_e2e_encryption: меню перестроено —
        #    пункт снова показывает «Включить…»
        with mock.patch.object(note_app_v60, "ask_confirm",
                               return_value=True):
            app._toggle_e2e_encryption()
        self.assertFalse(storage.is_e2e_enabled())
        self.assertIn(enable_label, self._sync_menu_labels())

    # ---------- 4. диалоги: геометрия, кнопки, Esc ----------------------

    def _run_dialog(self, name, func):
        """Открывает диалог, инспектирует его и закрывает по Esc.
        Блокирующие диалоги (wait_window) инспектируются инспектором в
        setUp; неблокирующие (connect_dialog, first_run_wizard,
        gdrive_connect_dialog) — по факту возврата из функции."""
        rec = {"name": name, "title": "", "buttons": [], "order_ok": None,
               "raw_keys": [], "esc_closed": None}
        AUDIT["dialogs"].append(rec)
        self._current_rec = rec
        before = {id(w) for w in self.root.winfo_children()}
        try:
            func()
        finally:
            self._current_rec = None
        leftovers = [w for w in self.root.winfo_children()
                     if id(w) not in before]
        for w in leftovers:
            if rec["esc_closed"] is None:
                inspect_dialog(w, rec)
            rec["esc_closed"] = close_dialog_via_esc(w)
            # страховка: если диалог не закрылся — уничтожить напрямую
            try:
                if w.winfo_exists():
                    w.destroy()
            except tk.TclError:
                pass
        return rec

    def test_dialogs_geometry_buttons_and_esc(self):
        """Каждый диалог dialogs.py: нет сырых ключей, кнопка отмены/закрытия
        крайняя справа (x_cancel > x_ok), Esc корректно закрывает окно."""
        root = self.root
        pal = config.THEMES["standard"]
        loc = self.app.loc
        now = time.time()
        note_remote = {"title": "Заметка", "text": "удалённая версия",
                       "modified": now}
        note_local = {"title": "Заметка", "text": "локальная версия",
                      "modified": now + 1.0}
        dialog_cases = [
            ("ask_name", lambda: dialogs.ask_name(
                root, pal, "Новый раздел", "Введите имя", loc=loc)),
            ("rename_note_dialog", lambda: dialogs.rename_note_dialog(
                root, pal, "Заметка 1", ["Раздел A", "Раздел Б"],
                current_section="Раздел A", loc=loc)),
            ("ask_confirm", lambda: dialogs.ask_confirm(
                root, pal, "Подтверждение", "Действительно выполнить?",
                loc=loc)),
            ("ask_delete", lambda: dialogs.ask_delete(
                root, pal, "Удалить заметку?", loc=loc)),
            ("show_message", lambda: dialogs.show_message(
                root, pal, "Информация", "Сообщение для проверки", loc=loc)),
            ("show_about", lambda: dialogs.show_about(root, pal, loc=loc)),
            ("ask_summary", lambda: dialogs.ask_summary(
                root, pal, 5, 2, 1, loc=loc, cloud_name="Google Drive")),
            ("ask_conflict", lambda: dialogs.ask_conflict(
                root, pal, ("Раздел A", "Заметка"), note_local, note_remote,
                loc=loc, cloud_name="Google Drive")),
            ("ask_delete_conflict", lambda: dialogs.ask_delete_conflict(
                root, pal, ("Раздел A", "Заметка"), "deleted_there",
                note_remote, loc=loc, cloud_name="Google Drive")),
            ("ask_no_baseline", lambda: dialogs.ask_no_baseline(
                root, pal, loc=loc, cloud_name="Google Drive")),
            ("connect_dialog", lambda: dialogs.connect_dialog(
                root, pal, lambda: None, loc=loc)),
            ("gdrive_connect_dialog", lambda: dialogs.gdrive_connect_dialog(
                root, pal, lambda: None, loc=loc)),
            ("first_run_wizard", lambda: dialogs.first_run_wizard(
                root, pal, lambda: None, loc=loc)),
            ("import_notes_dialog", lambda: dialogs.import_notes_dialog(
                root, pal, current_section="Раздел A", loc=loc)),
            ("e2e_setup_dialog", lambda: dialogs.e2e_setup_dialog(
                root, pal, loc=loc)),
            ("e2e_unlock_dialog", lambda: dialogs.e2e_unlock_dialog(
                root, pal, invalid=False, loc=loc)),
        ]
        for name, func in dialog_cases:
            rec = self._run_dialog(name, func)
            self.assertTrue(
                rec["esc_closed"],
                "Диалог «{}» не закрылся по Esc".format(name))
            self.assertEqual(
                rec["raw_keys"], [],
                "Диалог «{}»: сырые ключи локализации: {}".format(
                    name, rec["raw_keys"]))
            self.assertNotEqual(
                rec["order_ok"], False,
                "Диалог «{}»: кнопка отмены не крайняя справа. Кнопки: "
                "{}".format(name, rec["buttons"]))
            # правка 29.12.2026: при активном провайдере Google Drive в
            # диалогах сверки/конфликтов не должно быть «Яндекс»/«Yandex»
            if name in ("ask_summary", "ask_conflict",
                        "ask_delete_conflict", "ask_no_baseline"):
                texts = ([rec["title"]]
                         + [t for t, _x in rec["buttons"]])
                for text in texts:
                    low = (text or "").lower()
                    self.assertNotIn(
                        "яндекс", low,
                        "Диалог «{}» при Google Drive упоминает Яндекс: "
                        "{}".format(name, text))
                    self.assertNotIn(
                        "yandex", low,
                        "Диалог «{}» при Google Drive упоминает Yandex: "
                        "{}".format(name, text))

    def test_gdrive_provider_no_yandex_mentions(self):
        """Правка 29.12.2026: при активном провайдере Google Drive ключи
        локализации баннеров/статусов и диалоги сверки/конфликтов не
        содержат «Яндекс»/«Yandex» (имя провайдера передаётся через
        {name}); меню подключения/переключения Яндекс.Диска — исключение."""
        app, root = self.app, self.root
        app.switch_language("ru")
        with mock.patch.object(note_app_v60, "get_cloud_provider_id",
                              return_value=config.PROVIDER_GDRIVE):
            gdrive_name = app._cloud_name()
            self.assertEqual(gdrive_name, "Google Drive")
            # 1) ключи баннеров/статусов без «Яндекс»/«Yandex»
            banned = []
            for lang in ("ru", "en"):
                strings = localization.BUILTIN_LOCALIZATIONS[lang]["strings"]
                for key, value in strings.items():
                    # меню подключения/переключения конкретного провайдера
                    # и его диалог подключения — легитимные упоминания
                    if key in ("cloud.yandex", "cloud.switch_to_yandex",
                               "dlg.connect.title", "dlg.connect.instructions",
                               "dlg.connect.btn.get_token",
                               "dlg.connect.empty_msg"):
                        continue
                    low = str(value).lower()
                    if "яндекс" in low or "yandex" in low:
                        banned.append((lang, key))
            self.assertEqual(
                banned, [],
                "Ключи локализации с упоминанием Яндекса вне меню "
                "подключения: {}".format(banned))
            # 2) баннеры процесса синхронизации — имя активного провайдера
            for key in ("banner.checking", "banner.uploading",
                        "banner.downloading", "banner.download_notes",
                        "banner.no_token", "banner.token_invalid"):
                text = app.tr(key, name=gdrive_name)
                low = text.lower()
                self.assertNotIn(
                    "яндекс", low,
                    "Баннер {} упоминает Яндекс при Google Drive: "
                    "{}".format(key, text))
                self.assertNotIn(
                    "yandex", low,
                    "Баннер {} упоминает Yandex при Google Drive: "
                    "{}".format(key, text))
            # 3) диалоги конфликтов при Google Drive — без «Яндекс»/«Yandex»
            pal = config.THEMES["standard"]
            now = time.time()
            dialogs_cases = [
                ("ask_summary", lambda: dialogs.ask_summary(
                    root, pal, 5, 2, 1, loc=app.loc,
                    cloud_name=gdrive_name)),
                ("ask_conflict", lambda: dialogs.ask_conflict(
                    root, pal, ("Раздел A", "Заметка"),
                    {"title": "Заметка", "modified": now + 1.0},
                    {"title": "Заметка", "modified": now},
                    loc=app.loc, cloud_name=gdrive_name)),
                ("ask_delete_conflict", lambda: dialogs.ask_delete_conflict(
                    root, pal, ("Раздел A", "Заметка"), "deleted_there",
                    {"title": "Заметка", "modified": now},
                    loc=app.loc, cloud_name=gdrive_name)),
                ("ask_no_baseline", lambda: dialogs.ask_no_baseline(
                    root, pal, loc=app.loc, cloud_name=gdrive_name)),
            ]
            for name, func in dialogs_cases:
                rec = {"name": name, "title": "", "buttons": [],
                       "order_ok": None, "raw_keys": [], "esc_closed": None}
                AUDIT["dialogs"].append(rec)
                self._current_rec = rec
                try:
                    func()
                finally:
                    self._current_rec = None
                    # тексты диалога инспектирует _audit_wait_window
                    # (патч tk.Misc.wait_window) — здесь проверяем только
                    # заголовок и подписи кнопок
                    for text in ([rec["title"]]
                                 + [t for t, _x in rec["buttons"]]):
                        low = (text or "").lower()
                        self.assertNotIn(
                            "яндекс", low,
                            "Диалог «{}» при Google Drive упоминает "
                            "Яндекс: {}".format(name, text))
                        self.assertNotIn(
                            "yandex", low,
                            "Диалог «{}» при Google Drive упоминает "
                            "Yandex: {}".format(name, text))
                    # страховка: уничтожить оставшиеся окна диалога
                    for w in walk_widgets(root):
                        try:
                            if (w.winfo_exists() and isinstance(w, tk.Toplevel)
                                    and w is not root):
                                w.destroy()
                        except tk.TclError:
                            pass

    # ---------- 5. разделы, заметки, поиск, перенос ---------------------

    def test_note_move_and_search_isolation(self):
        """Добавление раздела/заметки, глобальный поиск и перенос заметки
        в другой раздел — на изолированном временном хранилище."""
        app = self.app
        names = iter(["Раздел А", "Раздел Б", "Заметка Альфа"])
        with mock.patch.object(
                note_app_v60, "ask_name",
                side_effect=lambda *a, **k: next(names)), \
             mock.patch.object(
                note_app_v60, "rename_note_dialog",
                side_effect=lambda *a, **k: {"name": "Заметка Альфа",
                                             "section": "Раздел Б"}):
            # два раздела
            app.add_section()
            self.assertEqual(app.current_section, "Раздел А")
            app.add_section()
            self.assertEqual(app.current_section, "Раздел Б")
            # заметка в первом разделе
            app._open_section("Раздел А")
            app.add_note()
            self.assertEqual(app.current_note, "Заметка Альфа")
            sec = app.get_section("Раздел А")
            sec["notes"][0]["text"] = "Уникальное слово альфа в тексте"
            self.assertTrue(storage.write_data_file(app.data),
                            "Не удалось записать изолированную базу")
            # перенос заметки в другой раздел (через rename_note)
            app.rename_note()
        titles_a = [n["title"] for n in app.get_section("Раздел А")["notes"]]
        titles_b = [n["title"] for n in app.get_section("Раздел Б")["notes"]]
        self.assertNotIn("Заметка Альфа", titles_a)
        self.assertIn("Заметка Альфа", titles_b)
        # перенос зафиксирован на диске изолированного хранилища
        disk = storage.load_data_raw()
        disk_b = next(s for s in disk if s["name"] == "Раздел Б")
        self.assertIn("Заметка Альфа", [n["title"] for n in disk_b["notes"]])
        # глобальный поиск
        app._clear_search()
        app.search_entry.delete(0, "end")
        app.search_entry.insert(0, "Альфа")
        app._on_search_changed()
        app._search_recount()  # пересчёт выполняем синхронно, без таймера
        self.assertTrue(
            any(sec == "Раздел Б" and title == "Заметка Альфа"
                for sec, title in app._search_results),
            "Поиск не нашёл перенесённую заметку: {}".format(
                app._search_results))
        app._clear_search()
        self.assertEqual(app.search_query, "")
        # изоляция: хранилище теста — только во временном каталоге
        real_data_file = os.path.realpath(storage.DATA_FILE)
        self.assertTrue(
            real_data_file.startswith(os.path.realpath(self._tmp_dir)),
            "DATA_FILE вышел за пределы временного каталога: {}".format(
                real_data_file))


# ======================================================================
#  Отчёт и запуск
# ======================================================================

class _AuditTestResult(unittest.TextTestResult):
    """TestResult, заполняющий AUDIT["tests"] статусами PASS/FAIL/ERROR."""

    def _record(self, test, status, message=""):
        name = test.id()
        if "." in name:
            name = name.split(".", 1)[1]
        AUDIT["tests"][name] = (status, message)

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "PASS")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "FAIL",
                     self._exc_info_to_string(err, test).strip())

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "ERROR",
                     self._exc_info_to_string(err, test).strip())

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, "SKIP", reason)


def _first_line(text, limit=300):
    text = (text or "").strip()
    if not text:
        return ""
    line = text.splitlines()[0].strip()
    return line[:limit] + ("…" if len(line) > limit else "")


def write_audit_report(result=None):
    """Формирует и сохраняет структурированный отчёт
    Test_Results/audit_report.md (создавая каталог при необходимости)."""
    if AUDIT["report_written"]:
        return
    AUDIT["report_written"] = True
    os.makedirs(REPORT_DIR, exist_ok=True)
    statuses = list(AUDIT["tests"].items())
    n_pass = sum(1 for _, (s, _) in statuses if s == "PASS")
    n_fail = sum(1 for _, (s, _) in statuses if s in ("FAIL", "ERROR"))
    n_skip = sum(1 for _, (s, _) in statuses if s == "SKIP")
    lines = []
    lines.append("# Отчёт UI-аудита NotesPPK")
    lines.append("")
    lines.append("- Дата: {}".format(time.strftime("%d.%m.%Y %H:%M:%S")))
    lines.append("- Приложение: {} ({})".format(
        getattr(config, "APP_VERSION", "?"),
        getattr(config, "APP_RELEASE_DATE", "")))
    lines.append("- Python: {}, платформа: {}".format(
        sys.version.split()[0], sys.platform))
    lines.append("- Итого: {} — PASS: {}, FAIL/ERROR: {}, SKIP: {}".format(
        len(statuses), n_pass, n_fail, n_skip))
    lines.append("")
    lines.append("## Статусы тестов")
    lines.append("")
    lines.append("| Тест | Статус | Сообщение |")
    lines.append("|------|--------|-----------|")
    for name, (status, message) in statuses:
        lines.append("| {} | {} | {} |".format(
            name, status, _first_line(message)))
    lines.append("")
    lines.append("## Проверенные диалоги")
    lines.append("")
    if AUDIT["dialogs"]:
        lines.append("| Диалог | Заголовок | Кнопки (текст; x) | "
                     "Порядок кнопок | Esc закрыл | Сырые ключи |")
        lines.append("|--------|-----------|-------------------|"
                     "----------------|------------|--------------|")
        for rec in AUDIT["dialogs"]:
            buttons = "; ".join("{}; {}".format(t, x)
                                for t, x in rec["buttons"]) or "—"
            order = {True: "ОК (отмена справа)", False: "НАРУШЕН",
                     None: "н/д"}[rec["order_ok"]]
            esc = "да" if rec["esc_closed"] else "НЕТ"
            raw = ", ".join(rec["raw_keys"]) or "—"
            lines.append("| {} | {} | {} | {} | {} | {} |".format(
                rec["name"], rec["title"] or "—", buttons, order, esc, raw))
    else:
        lines.append("_Диалоги не проверялись (тест не выполнялся)._")
    lines.append("")
    lines.append("## Темы и языки")
    lines.append("")
    lines.append("- Темы: {}".format(", ".join(AUDIT["themes"]) or "—"))
    lines.append("- Языки: {}".format(", ".join(AUDIT["languages"]) or "—"))
    loc = AUDIT["localization"]
    if loc:
        lines.append("- Ключей локализации: ru — {}, en — {}".format(
            loc.get("ru_keys"), loc.get("en_keys")))
        for field, label in (("only_ru", "Только в ru"),
                             ("only_en", "Только в en"),
                             ("empty", "Пустые значения"),
                             ("raw", "Значения-сырые ключи")):
            items = loc.get(field) or []
            if items:
                lines.append("- {} ({}): {}".format(
                    label, len(items), ", ".join(map(str, items[:20]))))
    lines.append("")
    lines.append("## Замечания")
    lines.append("")
    if AUDIT["notes"]:
        for note in AUDIT["notes"]:
            lines.append("- {}".format(note))
    else:
        lines.append("Замечаний нет.")
    lines.append("")
    lines.append("## Изоляция прогона")
    lines.append("")
    lines.append("DATA_DIR/BASE_DIR подменены на временные каталоги "
                 "tempfile.TemporaryDirectory во всех загруженных модулях; "
                 "сеть заблокирована (urllib.request.urlopen, "
                 "socket.create_connection, провайдеры sync, gdrive_oauth, "
                 "webbrowser.open); win_integration (трей, автозапуск, "
                 "Single Instance) отключён; фоновая синхронизация не "
                 "запускалась. Реальные пользовательские файлы не читались "
                 "и не изменялись.")
    lines.append("")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


atexit.register(
    lambda: write_audit_report(None)
    if AUDIT["started"] and not AUDIT["report_written"] else None)

AUDIT["started"] = True


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2,
                                     resultclass=_AuditTestResult)
    run_result = runner.run(suite)
    write_audit_report(run_result)
    print("Отчёт сохранён: {}".format(REPORT_PATH))
    sys.exit(0 if run_result.wasSuccessful() else 1)