# -*- coding: utf-8 -*-
r"""
NotesPPK — модуль интеграции с Windows (win_integration.py).

Адаптирован из отлаженного кода интеграции с Windows проекта LauncherPPK
(core_v18.py, main_v18.py). Использует только стандартную библиотеку
Python 3.8+: ctypes, winreg, os, sys, threading — сторонние пакеты
не применяются.

Разделы модуля:
1. Автозапуск с Windows — HKCU\Software\Microsoft\Windows\CurrentVersion\Run
   с поддержкой sys.frozen (EXE-сборка) и pythonw.exe вместо python.exe.
2. Контроль границ мониторов — clamp_window_to_monitors() возвращает
   координаты окна в рабочую область всех подключённых мониторов.
3. Системный трей Windows (Shell_NotifyIconW) — скрытое служебное окно
   в отдельном daemon-потоке с циклом сообщений, 64-битные типы ctypes
   для Python 3.15; ЛКМ восстанавливает окно, ПКМ показывает нативное
   контекстное меню («Открыть NotesPPK» / «Синхронизировать с
   Яндекс.Диском» / «Выход»); подписи меню обновляются через
   set_menu_labels() без перезапуска приложения.
4. Защита от второго экземпляра (CreateMutexW + CreateEventW) —
   именованный мьютекс не допускает запуск второй копии; сигнал активации
   работающему экземпляру передаётся именованным auto-reset событием,
   которое ожидает фоновый daemon-поток. Контроль можно отключить
   (enabled=False, например флаг --no-single-instance) — для тестирования
   запуска двух экземпляров из разных папок.

Модуль НЕ читает и НЕ изменяет пользовательские JSON-файлы
(notes_data.json, yd_token.json, notes_sync.json, app_settings.json).
"""

import ctypes
import os
import sys
import threading
import winreg
from typing import Any, Callable, Optional, Tuple

from localization import BUILTIN_LOCALIZATIONS

# Имя приложения: ключ записи автозапуска в реестре и подсказка трея
APP_NAME = "NotesPPK"

# Имя главного скрипта, запускаемого из автозагрузки (лежит рядом с модулем)
MAIN_SCRIPT_NAME = "note_app_v60.py"

# Флаг командной строки: отключает контроль единственного экземпляра
# (тестирование запуска двух копий из разных папок)
NO_SINGLE_INSTANCE_FLAG = "--no-single-instance"


def single_instance_enabled(argv=None) -> bool:
    """
    Возвращает, нужно ли включать контроль единственного экземпляра.

    По умолчанию включён; отключается, если в argv (или в sys.argv[1:],
    если argv не передан) присутствует флаг --no-single-instance.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    return NO_SINGLE_INSTANCE_FLAG not in args


# ==================== Автозапуск с Windows ====================

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _get_main_script_path() -> str:
    """Возвращает путь к note_app_v60.py, расположенному рядом с win_integration.py."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), MAIN_SCRIPT_NAME)


def _get_python_launcher() -> str:
    """
    Путь к интерпретатору Python для автозапуска (запуск из исходников).

    Предпочитает pythonw.exe вместо python.exe — GUI-приложение стартует
    без дополнительного окна консоли. Если pythonw.exe рядом с python.exe
    отсутствует, возвращается текущий интерпретатор (sys.executable).
    """
    exe = sys.executable
    exe_dir, exe_name = os.path.split(exe)
    if exe_name.lower() == "python.exe":
        pythonw = os.path.join(exe_dir, "pythonw.exe")
        if os.path.isfile(pythonw):
            return pythonw
    return exe


def build_autostart_command(minimized: bool = False) -> str:
    """
    Формирует строку запуска для автозагрузки Windows.

    Для EXE-сборки (sys.frozen) используется только путь к исполняемому
    файлу, иначе — путь к интерпретатору (pythonw.exe, если доступен)
    и главный скрипт. При minimized=True добавляется аргумент « --minimized».
    """
    if getattr(sys, "frozen", False):
        cmd = f'"{os.path.realpath(sys.executable)}"'
    else:
        cmd = f'"{_get_python_launcher()}" "{_get_main_script_path()}"'
    if minimized:
        cmd += " --minimized"
    return cmd


def _autostart_tr(tr: Optional[Callable], key: str, **kwargs: Any) -> str:
    """
    Переводит строку автозапуска через переданный tr (LocalizationManager.tr).

    При tr=None (обратная совместимость) или сбое перевода — безопасный
    fallback на встроенный русский словарь BUILTIN_LOCALIZATIONS["ru"]:
    строка берётся по ключу, kwargs подставляются через .format(); при
    неверных плейсхолдерах возвращается текст без форматирования.
    """
    if callable(tr):
        try:
            return tr(key, **kwargs)
        except Exception:
            pass
    text = BUILTIN_LOCALIZATIONS["ru"]["strings"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            return text
    return text


def set_windows_autostart(
    enabled: bool, minimized: bool = False,
    tr: Optional[Callable] = None,
) -> Tuple[bool, str]:
    """
    Создаёт или удаляет запись NotesPPK в HKCU\\...\\CurrentVersion\\Run
    (без прав администратора).

    tr — опциональный колбэк перевода (LocalizationManager.tr); текст
    ошибок берётся по ключам win.autostart.reg_error /
    win.autostart.write_error, при tr=None — из встроенного ru-словаря.

    Возвращает кортеж (успех, текст_ошибки_если_есть).
    """
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE
        )
    except OSError:
        try:
            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH)
        except OSError as exc:
            return False, _autostart_tr(tr, "win.autostart.reg_error", error=exc)
    try:
        if enabled:
            winreg.SetValueEx(
                key, APP_NAME, 0, winreg.REG_SZ, build_autostart_command(minimized)
            )
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass  # записи нет — удалять нечего, это не ошибка
        return True, ""
    except OSError as exc:
        return False, _autostart_tr(tr, "win.autostart.write_error", error=exc)
    finally:
        try:
            key.Close()
        except OSError:
            pass


def is_windows_autostart_enabled() -> bool:
    """Проверяет наличие записи автозапуска в реестре."""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        )
    except OSError:
        return False
    try:
        value, _ = winreg.QueryValueEx(key, APP_NAME)
        return isinstance(value, str) and value.strip() != ""
    except OSError:
        return False
    finally:
        try:
            key.Close()
        except OSError:
            pass


# ==================== Контроль границ мониторов ====================

# Метрики виртуального рабочего стола всех подключённых мониторов
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Допуск на рамки окна при прижиме позиции к границам виртуального экрана
# (заголовок/рамка окна могут выступать незначительно).
WINDOW_FRAME_MARGIN = 8


def clamp_window_to_monitors(
    x: Optional[int], y: Optional[int], win_w: int, win_h: int
) -> Optional[Tuple[int, int]]:
    """
    Корректирует координаты окна (x, y) так, чтобы оно ЦЕЛИКОМ оставалось
    в рабочей области, охватывающей все подключённые мониторы:

        x = max(vx - M, min(x, vx + vw - win_w + M))
        y = max(vy - M, min(y, vy + vh - win_h + M))

    где [vx, vy, vw, vh] — метрики виртуального экрана, M — допуск
    WINDOW_FRAME_MARGIN на рамки окна. Если окно шире/выше экрана,
    max_x/max_y оказывается левее/выше vx/vy — тогда используется
    верхний левый угол виртуального экрана.

    Возвращает скорректированные (int(x), int(y)) либо None, если
    координаты не заданы (x / y == None) — в этом случае вызывающий код
    должен открыть окно по центру основного экрана.
    """
    if x is None or y is None:
        return None
    if sys.platform != "win32":
        return (int(x), int(y))
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    # Прижим к правому/нижнему краю: окно не выходит за vx + vw / vy + vh
    # (с допуском на рамки окна).
    max_x = max(vx, vx + vw - win_w + WINDOW_FRAME_MARGIN)
    max_y = max(vy, vy + vh - win_h + WINDOW_FRAME_MARGIN)
    clamped_x = max(vx - WINDOW_FRAME_MARGIN, min(x, max_x))
    clamped_y = max(vy - WINDOW_FRAME_MARGIN, min(y, max_y))
    return (int(clamped_x), int(clamped_y))


# ==================== Системный трей Windows (чистый ctypes) ====================

WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

# Пользовательское сообщение о событиях иконки в трее
WM_TRAY_CALLBACK = 0x8001

# Команды контекстного меню трея
IDM_OPEN = 1001
IDM_SYNC = 1002
IDM_EXIT = 1003

# Флаги Shell_NotifyIconW
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

# Флаги пунктов меню
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

# Стандартная системная иконка приложения
IDI_APPLICATION = 32512

# Идентификатор стрелки курсора
IDC_ARROW = 32512

# Класс служебного окна и подсказка иконки трея
TRAY_CLASS_NAME = "NotesPPKTrayWindow"
TRAY_TIP = APP_NAME

# Подписи контекстного меню по умолчанию (обновляются set_menu_labels())
MENU_OPEN_LABEL = "Открыть NotesPPK"
MENU_SYNC_LABEL = "Синхронизировать с Яндекс.Диском"
MENU_EXIT_LABEL = "Выход"


if sys.platform == "win32":
    from ctypes import wintypes

    # LRESULT отсутствует в ctypes.wintypes отдельных сборок Python —
    # определяем явно как знаковое 64-битное целое (x64 Windows, Python 3.15)
    _LRESULT = ctypes.c_ssize_t

    # Прототип оконной процедуры (WNDPROC)
    _WNDPROC_TYPE = ctypes.WINFUNCTYPE(
        _LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    _user32 = ctypes.windll.user32
    _shell32 = ctypes.windll.shell32
    _kernel32 = ctypes.windll.kernel32

    class NOTIFYICONDATAW(ctypes.Structure):
        """Структура NOTIFYICONDATAW для Shell_NotifyIconW."""

        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeout", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        """Структура WNDCLASSEXW для RegisterClassExW."""

        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC_TYPE),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HCURSOR),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    # Явные прототипы user32 — защита от OverflowError / Access Violation
    # на 64-битной Windows
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    _user32.DefWindowProcW.restype = _LRESULT
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
    ]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = _LRESULT
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostMessageW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    # Идентификаторы ресурсов передаются через MAKEINTRESOURCE — тип c_void_p
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    _user32.LoadImageW.restype = wintypes.HICON
    _user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadCursorW.restype = wintypes.HCURSOR
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [
        wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR
    ]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.SetMenuDefaultItem.argtypes = [
        wintypes.HMENU, wintypes.UINT, wintypes.UINT
    ]
    _user32.SetMenuDefaultItem.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL

    _shell32.Shell_NotifyIconW.argtypes = [
        wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)
    ]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _load_tray_icon(icon_path: Optional[str] = None) -> Optional[int]:
    """
    Загружает дескриптор иконки трея: из переданного файла (icon_path),
    иначе — системную IDI_APPLICATION.

    Вызывающий код передаёт путь к totoro.ico (config.ICON_FILE); сам
    модуль от других модулей проекта не зависит.
    """
    if sys.platform != "win32":
        return None
    if icon_path and os.path.isfile(icon_path):
        try:
            handle = _user32.LoadImageW(
                None, icon_path, 1, 0, 0, 0x00000010 | 0x00004000
            )  # LR_LOADFROMFILE | LR_DEFAULTSIZE
            if handle:
                return int(handle)
        except Exception:
            pass
    try:
        return int(_user32.LoadIconW(None, IDI_APPLICATION))
    except Exception:
        return None


class SystemTrayIcon:
    """
    Иконка системного трея NotesPPK на чистом ctypes.

    Создаёт скрытое служебное Win32-окно в отдельном daemon-потоке с циклом
    сообщений. Одинарный левый клик по иконке вызывает on_restore(); правый
    клик показывает нативное контекстное меню («Открыть NotesPPK» /
    «Синхронизировать с Яндекс.Диском» / «Выход»).

    Колбэки вызываются из потока трея — вызывающий код должен обеспечивать
    их потокобезопасность (например, перенаправлять в главный цикл Tkinter
    через root.after).
    """

    def __init__(
        self,
        on_restore: Optional[Callable] = None,
        on_sync: Optional[Callable] = None,
        on_exit: Optional[Callable] = None,
        menu_open_label: str = MENU_OPEN_LABEL,
        menu_sync_label: str = MENU_SYNC_LABEL,
        menu_exit_label: str = MENU_EXIT_LABEL,
        icon_path: Optional[str] = None,
    ) -> None:
        self.on_restore = on_restore
        self.on_sync = on_sync
        self.on_exit = on_exit
        # Подписи контекстного меню — обновляются из главного потока
        # через set_menu_labels() без перезапуска приложения (меню
        # перестраивается при следующем показе, ПКМ по иконке трея).
        self._menu_open_label = menu_open_label
        self._menu_sync_label = menu_sync_label
        self._menu_exit_label = menu_exit_label
        self._icon_path = icon_path
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._class_ref = None  # удержание WNDCLASSEXW/WNDPROC от сборки мусора
        self._running = False
        self._icon_present = False

    # ---------- Публичный API ----------

    def set_menu_labels(
        self,
        open_label: str,
        sync_label: str,
        exit_label: str,
    ) -> None:
        """
        Обновляет подписи пунктов контекстного меню трея.

        Вызывается из главного потока (например, при смене языка
        интерфейса); меню перестраивается при следующем показе (ПКМ
        по иконке трея). Пустые/некорректные подписи игнорируются —
        остаётся предыдущее значение.
        """
        if isinstance(open_label, str) and open_label.strip():
            self._menu_open_label = open_label
        if isinstance(sync_label, str) and sync_label.strip():
            self._menu_sync_label = sync_label
        if isinstance(exit_label, str) and exit_label.strip():
            self._menu_exit_label = exit_label

    def show(self) -> None:
        """Показывает иконку в трее; при необходимости запускает служебный поток."""
        if self._running and self._hwnd:
            self._sync_icon()
            return
        self._thread = threading.Thread(
            target=self._message_loop, name="NotesPPK-Tray", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def hide(self) -> None:
        """Удаляет иконку из трея (служебное окно продолжает работать)."""
        if self._icon_present:
            try:
                self._notify(NIM_DELETE)
            except Exception:
                pass
            self._icon_present = False

    def destroy(self, timeout: float = 2.0) -> None:
        """Удаляет иконку и корректно завершает цикл сообщений без зависаний."""
        self.hide()
        thread = self._thread
        if thread and thread.is_alive() and self._hwnd:
            try:
                _user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
            thread.join(timeout)
        self._thread = None
        self._hwnd = None
        self._running = False
        self._icon_present = False

    # ---------- Внутренняя реализация ----------

    def _sync_icon(self) -> None:
        """Добавляет иконку (NIM_ADD) или обновляет её (NIM_MODIFY)."""
        if not self._hwnd:
            return
        cmd = NIM_MODIFY if self._icon_present else NIM_ADD
        if self._notify(cmd):
            self._icon_present = True

    def _notify(self, cmd: int) -> bool:
        """Вызывает Shell_NotifyIconW с заданной командой."""
        if not self._hwnd:
            return False
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        if cmd == NIM_DELETE:
            nid.uFlags = 0
        else:
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY_CALLBACK
            nid.hIcon = self._hicon or 0
            nid.szTip = TRAY_TIP
        return bool(_shell32.Shell_NotifyIconW(cmd, ctypes.byref(nid)))

    def _make_wndproc(self):
        """Создаёт WNDPROC служебного окна с обработкой кликов и меню."""
        on_restore = self.on_restore
        on_sync = self.on_sync
        on_exit = self.on_exit

        def wnd_proc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_TRAY_CALLBACK:
                    event = int(lparam) & 0xFFFF
                    if event == WM_LBUTTONUP:
                        SystemTrayIcon._invoke(on_restore)
                    elif event == WM_RBUTTONUP:
                        self._show_context_menu(int(hwnd))
                    return 0
                if msg == WM_COMMAND:
                    command = int(wparam) & 0xFFFF
                    if command == IDM_OPEN:
                        SystemTrayIcon._invoke(on_restore)
                        return 0
                    if command == IDM_SYNC:
                        SystemTrayIcon._invoke(on_sync)
                        return 0
                    if command == IDM_EXIT:
                        SystemTrayIcon._invoke(on_exit)
                        return 0
                if msg == WM_CLOSE:
                    _user32.DestroyWindow(int(hwnd))
                    return 0
            except Exception:
                return 0
            return _user32.DefWindowProcW(int(hwnd), msg, wparam, lparam)

        return _WNDPROC_TYPE(wnd_proc)

    def _show_context_menu(self, hwnd: int) -> None:
        """Показывает нативное контекстное меню трея у курсора."""
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            _user32.AppendMenuW(
                menu, MF_STRING, IDM_OPEN, self._menu_open_label
            )
            _user32.AppendMenuW(
                menu, MF_STRING, IDM_SYNC, self._menu_sync_label
            )
            _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, MF_STRING, IDM_EXIT, self._menu_exit_label)
            # Выделяем пункт по умолчанию (жирный шрифт) штатным API,
            # т.к. MF_DEFAULT в AppendMenuW делает пункт неактивным
            _user32.SetMenuDefaultItem(menu, IDM_OPEN, False)
            _user32.SetForegroundWindow(hwnd)
            point = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(point))
            _user32.TrackPopupMenu(menu, 0, point.x, point.y, 0, hwnd, None)
            # Сбрасываем модальное состояние меню после выбора пункта
            _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        except Exception:
            pass
        finally:
            try:
                _user32.DestroyMenu(menu)
            except Exception:
                pass

    @staticmethod
    def _invoke(callback: Optional[Callable]) -> None:
        """Безопасный вызов колбэка: любые исключения гасятся."""
        if callback is None:
            return
        try:
            callback()
        except Exception:
            pass

    def _message_loop(self) -> None:
        """Служебный поток: окно, иконка в трее и цикл сообщений."""
        hinstance = _kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = self._make_wndproc()
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinstance
        wc.hIcon = None
        wc.hCursor = _user32.LoadCursorW(None, IDC_ARROW)
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = TRAY_CLASS_NAME
        wc.hIconSm = None
        self._class_ref = wc  # удержание класса и колбэка от сборки мусора
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return
        hwnd = _user32.CreateWindowExW(
            0, TRAY_CLASS_NAME, TRAY_CLASS_NAME, 0,
            0, 0, 0, 0, None, None, hinstance, None,
        )
        if not hwnd:
            self._ready.set()
            return
        self._hwnd = int(hwnd)
        self._hicon = _load_tray_icon(self._icon_path)
        self._sync_icon()
        self._running = True
        self._ready.set()
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
        # Корректное завершение: удаляем иконку и уничтожаем окно
        try:
            if self._icon_present:
                self._notify(NIM_DELETE)
            if self._hwnd:
                _user32.DestroyWindow(self._hwnd)
        except Exception:
            pass
        self._running = False
        self._icon_present = False
        self._hwnd = None


# ==================== Защита от второго экземпляра (Single Instance) ====================

# Имя системного мьютекса, предотвращающего запуск второй копии приложения.
# Префикс "Local\" ограничивает область действия мьютекса текущей сессией
# пользователя.
SINGLE_INSTANCE_MUTEX_NAME = "Local\\NotesPPK_SingleInstance_Mutex"

# Имя именованного auto-reset события для сигнала активации уже запущенному
# экземпляру (перехват WNDPROC заменён событием ядра Windows).
SINGLE_INSTANCE_EVENT_NAME = "Local\\NotesPPK_Activate_Event"

ERROR_ALREADY_EXISTS = 183   # CreateMutexW: мьютекс уже существует (вторая копия)
WAIT_OBJECT_0 = 0            # WaitForSingleObject: событие в signaled-состоянии
WAIT_FAILED = 0xFFFFFFFF     # WaitForSingleObject: дескриптор недействителен
WAIT_INFINITE = 0xFFFFFFFF   # таймаут WaitForSingleObject: ожидание без предела
EVENT_MODIFY_STATE = 0x0002  # OpenEventW: права на SetEvent для события

if sys.platform == "win32":
    # Отдельный хэндл kernel32 с use_last_error: только через него
    # ctypes.get_last_error() возвращает результат GetLastError().
    _kernel32_le = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32_le.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32_le.CreateMutexW.restype = wintypes.HANDLE
    _kernel32_le.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32_le.CloseHandle.restype = wintypes.BOOL

    # Именованное событие активации Single Instance: явные прототипы
    # (хэндлы — c_void_p, коды возврата — c_uint32 / c_int, имена — c_wchar_p).
    _kernel32_le.CreateEventW.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p,
    ]
    _kernel32_le.CreateEventW.restype = ctypes.c_void_p
    _kernel32_le.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    _kernel32_le.OpenEventW.restype = ctypes.c_void_p
    _kernel32_le.SetEvent.argtypes = [ctypes.c_void_p]
    _kernel32_le.SetEvent.restype = ctypes.c_int
    _kernel32_le.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32_le.WaitForSingleObject.restype = ctypes.c_uint32


def acquire_single_instance(
    mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME, enabled: bool = True
) -> Tuple[bool, Any]:
    """
    Пытается стать основным (единственным) экземпляром приложения.

    Создаёт системный мьютекс через kernel32.CreateMutexW. Если мьютекс уже
    существует (GetLastError() == ERROR_ALREADY_EXISTS == 183), полученный
    хэндл закрывается и возвращается (False, None) — вызывающий код должен
    отправить сигнал активации запущенному экземпляру
    (signal_existing_instance()) и тихо завершиться.

    При enabled=False (например, запуск с флагом --no-single-instance)
    контроль пропускается: функция всегда возвращает (True, None) —
    это позволяет запускать два экземпляра из разных папок при тестировании.
    На не-Windows платформах всегда возвращает (True, None).
    """
    if not enabled:
        return True, None
    if sys.platform != "win32":
        return True, None
    ctypes.set_last_error(0)
    handle = _kernel32_le.CreateMutexW(None, False, mutex_name)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        if handle:
            try:
                _kernel32_le.CloseHandle(handle)
            except Exception:
                pass
        return False, None
    return True, handle


def release_single_instance(mutex_handle: Any) -> None:
    """Безопасно закрывает хэндл мьютекса Single Instance при завершении работы."""
    if sys.platform != "win32" or not mutex_handle:
        return
    try:
        _kernel32_le.CloseHandle(mutex_handle)
    except Exception:
        pass


def create_activate_event(event_name: str = SINGLE_INSTANCE_EVENT_NAME) -> Any:
    """
    Создаёт именованное auto-reset событие активации.

    Вызывает kernel32.CreateEventW(None, False, False, event_name):
    событие в начальном unsignaled-состоянии, автоматически сбрасываемое
    системой после каждого ожидания. Возвращает хэндл события (или None
    при ошибке либо вне Windows).
    """
    if sys.platform != "win32":
        return None
    try:
        handle = _kernel32_le.CreateEventW(None, False, False, event_name)
    except Exception:
        return None
    return handle if handle else None


def signal_existing_instance(event_name: str = SINGLE_INSTANCE_EVENT_NAME) -> bool:
    """
    Сигнализирует уже запущенному экземпляру об активации.

    Открывает событие через kernel32.OpenEventW(EVENT_MODIFY_STATE),
    переводит его в signaled-состояние через kernel32.SetEvent и сразу
    закрывает свой хэндл через kernel32.CloseHandle. Возвращает True при
    успехе, False — если событие недоступно (первый экземпляр уже закрыт).
    """
    if sys.platform != "win32":
        return False
    try:
        handle = _kernel32_le.OpenEventW(EVENT_MODIFY_STATE, False, event_name)
    except Exception:
        return False
    if not handle:
        return False
    try:
        _kernel32_le.SetEvent(handle)
    except Exception:
        pass
    finally:
        try:
            _kernel32_le.CloseHandle(handle)
        except Exception:
            pass
    return True


def check_activate_event(event_handle: Any) -> bool:
    """
    Неблокирующая проверка события активации.

    Вызывает kernel32.WaitForSingleObject(event_handle, 0) — строгая
    проверка без ожидания (таймаут 0 мс). Возвращает True, если событие
    находилось в signaled-состоянии (результат WAIT_OBJECT_0 == 0),
    иначе False.
    """
    if sys.platform != "win32" or not event_handle:
        return False
    try:
        return int(_kernel32_le.WaitForSingleObject(event_handle, 0)) == WAIT_OBJECT_0
    except Exception:
        return False


def close_activate_event(event_handle: Any) -> None:
    """Безопасно закрывает хэндл события активации при завершении работы."""
    if sys.platform != "win32" or not event_handle:
        return
    try:
        _kernel32_le.CloseHandle(event_handle)
    except Exception:
        pass


def start_activation_watcher(
    event_handle: Any, on_activate: Optional[Callable]
) -> Optional[threading.Thread]:
    """
    Запускает фоновый daemon-поток ожидания события активации.

    Поток циклически вызывает блокирующий WaitForSingleObject(event_handle,
    INFINITE) и при каждом сигнале от второй копии вызывает on_activate().
    Колбэк вызывается из потока-наблюдателя — вызывающий код должен
    обеспечивать его потокобезопасность (например, перенаправлять
    в главный цикл Tkinter через root.after).

    Возвращает объект потока или None, если ожидание не запущено
    (не-Windows платформа, нет хэндла события или нет колбэка).
    Закрытие хэндла события (close_activate_event()) завершает поток
    с результатом WAIT_FAILED.
    """
    if sys.platform != "win32" or not event_handle or on_activate is None:
        return None

    def _wait_loop() -> None:
        while True:
            try:
                result = int(
                    _kernel32_le.WaitForSingleObject(event_handle, WAIT_INFINITE)
                )
            except Exception:
                return
            if result == WAIT_FAILED:
                return  # хэндл закрыт — приложение завершается
            if result == WAIT_OBJECT_0:
                try:
                    on_activate()
                except Exception:
                    pass

    thread = threading.Thread(
        target=_wait_loop, name="NotesPPK-ActivateWatcher", daemon=True
    )
    thread.start()
    return thread