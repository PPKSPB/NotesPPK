# -*- coding: utf-8 -*-
"""Модальные диалоги NotesPPK (шаг 4 модульного рефакторинга, уровень UI).

В модуле собраны все собственные модальные окна на Toplevel и их
вспомогательные помощники:
  • ask_name — окно ввода имени для создания/переименования разделов и
    заметок (v48: свой стек отмены/повтора, Ctrl+C/X/V/A по коду клавиши
    в любой раскладке);
  • ask_delete — подтверждение удаления (v51: собственное окно вместо
    системного messagebox, Esc — «Отмена», Enter — «Удалить»);
  • show_message — окно с одной кнопкой «ОК» вместо системного messagebox
    (showinfo/showwarning/showerror, v55);
  • show_about — окно «О программе» (название, описание, версия, дата
    выпуска, стек, репозиторий; Esc/Enter — закрыть);
  • ask_summary — сводка по обновлению с Яндекс Диска («посмотреть
    конфликты по одному» / «оставить локальные (перезаписать ЯДиск)» /
    «отложить (решить позже)»);
  • ask_conflict — конфликт версий одной заметки (взять с ЯДиска /
    оставить вашу (перезаписать ЯДиск) / отложить (решить позже));
  • ask_delete_conflict — конфликт «удаление/правка» (v52);
  • connect_dialog — ввод OAuth-токена для подключения Яндекс Диска;
  • помощники: center_dialog (центрирование по главному окну, v49),
    retheme_dialog (перекраска виджетов в активной теме, v51),
    entry_ctrl_key (Ctrl+клавиша по коду клавиши в любой раскладке, v48).

Ограничения импорта: только стандартная библиотека (tkinter, tkinter.ttk,
time, typing), config.py (уровень L0) и storage.py
(уровень L1 — запись токена в yd_token.json). Циклический импорт из
note_app_v54.py запрещён: приложение импортирует функции отсюда, а не
наоборот. Диалоги не знают класс NotesApp — получают родителя (root),
палитру темы (pal — элемент THEMES из config.py), данные и callback-
функции, результат возвращают значением после wait_window.

Общие стандарты интерфейса: Esc и крестик — отмена/отложить, Enter —
подтверждение (где предусмотрено), кнопка «Отмена» — крайняя справа;
диалоги центрируются по главному окну и перекрашиваются активной темой.
"""

import time
import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Any, Callable, Dict, Optional, Tuple

from config import (FONT_MONO_DIALOG, FONT_DIALOG_LABEL, UNDO_LIMIT,
                    ICON_FILE, APP_VERSION, APP_RELEASE_DATE,
                    APP_AUTHOR, APP_SITE, APP_LICENSE)
from localization import BUILTIN_LOCALIZATIONS
from storage import save_token


# ---------- локализация (v58, шаг 2) ----------

def _tr(loc, key: str, **kwargs) -> str:
    """Переводит строку диалога по ключу локализации.

    Если передан экземпляр LocalizationManager (loc), строка берётся
    из loc.tr(key, **kwargs) с подстановкой плейсхолдеров. При loc=None
    (обратная совместимость со старым note_app_v58.py, ещё не передающим
    менеджер) используется встроенный русский словарь
    BUILTIN_LOCALIZATIONS["ru"]; kwargs подставляются через .format(),
    при неверных плейсхолдерах возвращается текст без форматирования.
    """
    if loc is not None:
        try:
            return loc.tr(key, **kwargs)
        except Exception:
            pass
    text = BUILTIN_LOCALIZATIONS["ru"]["strings"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            return text
    return text


# ---------- вспомогательные помощники ----------

def entry_ctrl_key(event) -> Optional[str]:
    """Ctrl+клавиша в поле ввода — по коду клавиши, в любой раскладке
    (v48): A — выделить всё, C — копировать, X — вырезать, V — вставить.
    Нераспознанные сочетания не трогаем. Для полей диалогов, где у
    ttk.Entry нет своего обработчика правок, этого достаточно."""
    w = event.widget
    try:
        key = chr(event.keycode).lower()
    except (ValueError, OverflowError):
        return None
    if key == "a":      # выделить всё
        w.select_range(0, "end")
        w.icursor("end")
        return "break"
    if key == "c":      # копировать выделенное
        try:
            w.clipboard_clear()
            w.clipboard_append(w.selection_get())
        except tk.TclError:
            pass
        return "break"
    if key == "x":      # вырезать выделенное
        try:
            sel = w.selection_get()
        except tk.TclError:
            return "break"
        w.clipboard_clear()
        w.clipboard_append(sel)
        w.delete("sel.first", "sel.last")
        return "break"
    if key == "v":      # вставить (заменив выделенное)
        try:
            clip = w.clipboard_get()
        except tk.TclError:
            return "break"
        try:
            w.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        w.insert(w.index("insert"), clip)
        return "break"
    return None


def center_dialog(root: tk.Misc, win: tk.Toplevel,
                  width: Optional[int] = None, height: Optional[int] = None) -> None:
    """Ставит диалоговое окно по центру главного окна (v49)."""
    win.update_idletasks()
    w = width or win.winfo_reqwidth()
    h = height or win.winfo_reqheight()
    x = root.winfo_x() + max(0, (root.winfo_width() - w) // 2)
    y = root.winfo_y() + max(0, (root.winfo_height() - h) // 2)
    win.geometry(f"+{x}+{y}")


def _retheme_widget(w: tk.Misc, pal: Dict[str, str]) -> None:
    """Перекрасить дерево tk-виджетов по палитре. ttk-виджеты (классы
    с префиксом T) красятся через ttk.Style и здесь не трогаются. В отличие
    от обхода темы главного окна, в дереве диалога меню не встречается."""
    try:
        cls = w.winfo_class()
    except tk.TclError:
        return
    if cls in ("Frame", "Toplevel"):
        try:
            w.config(bg=pal["win_bg"])
        except tk.TclError:
            pass
    elif cls == "Label":
        try:
            w.config(bg=pal["win_bg"], fg=pal["win_fg"])
        except tk.TclError:
            pass
    elif cls == "Button":
        try:
            w.config(bg=pal["btn_bg"], fg=pal["btn_fg"],
                     activebackground=pal["btn_active"],
                     activeforeground=pal["btn_fg"])
        except tk.TclError:
            pass
    elif cls == "Entry":
        try:
            w.config(bg=pal["entry_bg"], fg=pal["entry_fg"],
                     insertbackground=pal["insert"])
        except tk.TclError:
            pass
    elif cls == "Listbox":
        try:
            w.config(bg=pal["tree_bg"], fg=pal["tree_fg"],
                     selectbackground=pal["select_bg"],
                     selectforeground=pal["select_fg"])
        except tk.TclError:
            pass
    try:
        children = w.winfo_children()
    except tk.TclError:
        children = []
    for c in children:
        _retheme_widget(c, pal)


def retheme_dialog(win: tk.Toplevel, pal: Dict[str, str]) -> None:
    """Перекрасить диалог текущей темой: свои окна создаются с умолчаниями,
    вызов перед wait_window приводит их к активной палитре (v51)."""
    _retheme_widget(win, pal)


# ---------- ввод имени (разделы, заметки) ----------

def ask_name(root: tk.Misc, pal: Dict[str, str], title: str,
             label: str, initial: str = "", loc=None) -> Optional[str]:
    """Окно ввода имени (v48) вместо simpledialog.askstring: у
    стандартного поля нет встроенной отмены, а привязки по коду клавиши
    к нему не применялись — в диалогах не работали Ctrl+Z и вставка в
    русской раскладке. Теперь: Ctrl+C/X/V/A — по коду клавиши (любая
    раскладка), Ctrl+Z — отмена (вставка откатывается целиком, набор —
    посимвольно), Ctrl+Y / Ctrl+Shift+Z — повтор, Enter — ОК, Esc и
    крестик — отмена. Возвращает введённое имя или None при отмене."""
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    win.resizable(False, False)
    win.grab_set()
    try:
        win.iconbitmap(ICON_FILE)   # v55: иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    frm = ttk.Frame(win, padding=10)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=label).pack(anchor="w")
    entry = ttk.Entry(frm, width=40)
    entry.pack(fill="x", pady=(4, 10))
    entry.insert(0, initial)
    entry.icursor("end")
    result = {"value": None}
    undo_stack, redo_stack = [], []

    def snapshot():
        return (entry.get(), entry.index("insert"))

    def record(_e=None):
        snap = snapshot()
        if undo_stack and undo_stack[-1][0] == snap[0]:
            return  # текст не менялся (стрелки, модификаторы)
        undo_stack.append(snap)
        if len(undo_stack) > UNDO_LIMIT:
            undo_stack.pop(0)
        redo_stack.clear()

    def restore(txt, cur):
        entry.delete(0, "end")
        entry.insert(0, txt)
        entry.icursor(min(cur, len(txt)))

    def do_undo(_e=None):
        if not undo_stack:
            return "break"
        redo_stack.append(snapshot())
        txt, cur = undo_stack.pop()
        restore(txt, cur)
        return "break"

    def do_redo(_e=None):
        if not redo_stack:
            return "break"
        undo_stack.append(snapshot())
        txt, cur = redo_stack.pop()
        restore(txt, cur)
        return "break"

    def ctrl_key(event):
        try:
            key = chr(event.keycode).lower()
        except (ValueError, OverflowError):
            return None
        if key in ("a", "c", "x", "v"):
            if key in ("x", "v"):
                # v49: вырезка/вставка попадают в историю диалога —
                # Ctrl+Z после вставки откатывает ровно вставку
                undo_stack.append(snapshot())
                if len(undo_stack) > UNDO_LIMIT:
                    undo_stack.pop(0)
                redo_stack.clear()
            return entry_ctrl_key(event)
        shift = bool(event.state & 0x0001)  # зажат Shift
        if key == "z":
            return do_redo() if shift else do_undo()
        if key == "y":
            return do_redo()
        return None

    def ok(_e=None):
        result["value"] = entry.get()
        win.grab_release()
        win.destroy()

    def cancel(_e=None):
        win.grab_release()
        win.destroy()

    entry.bind("<Key>", record)
    entry.bind("<Control-KeyPress>", ctrl_key)
    entry.bind("<Return>", ok)
    entry.bind("<Escape>", cancel)
    row = ttk.Frame(frm)
    row.pack(fill="x")
    # v55: порядок pack — сначала «Отмена» (крайняя справа), затем «ОК»
    # слева от неё: стандарт Windows [ОК] [Отмена], как в остальных диалогах
    # (v58, шаг 2: подписи кнопок — из локализации dlg.btn.*)
    ttk.Button(row, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")
    ttk.Button(row, text=_tr(loc, "dlg.btn.ok"),
               command=ok).pack(side="right", padx=(0, 6))
    win.protocol("WM_DELETE_WINDOW", cancel)
    entry.focus_set()
    retheme_dialog(win, pal)  # v51: диалог красится текущей темой
    center_dialog(root, win)  # v49: по центру главного окна
    win.wait_window(win)
    root.focus_set()  # фокус назад в главное окно после диалога
    return result["value"]


# ---------- подтверждение удаления ----------

def ask_confirm(root: tk.Misc, pal: Dict[str, str], title: str, question: str,
                ok_text: Optional[str] = None, loc=None) -> bool:
    """Универсальное подтверждение (v55): собственное окно вместо
    системного messagebox — системное окно не перекрашивается темами
    и не поддаётся унификации Esc. Esc и «Отмена» закрывают с False,
    Enter и кнопка «ok_text» — с True. Тот же стиль, что у ask_name /
    ask_summary: Toplevel + transient, перекраска retheme_dialog,
    центрирование center_dialog, порядок кнопок Windows [ok_text] [Отмена].
    ok_text=None — подпись кнопки берётся из локализации (dlg.btn.ok);
    loc — экземпляр LocalizationManager (v58, шаг 2)."""
    if ok_text is None:
        ok_text = _tr(loc, "dlg.btn.ok")
    win = tk.Toplevel(root)
    win.title(title)
    win.resizable(False, False)
    win.transient(root)
    try:
        win.iconbitmap(ICON_FILE)   # v55: иконка как у главного окна
    except Exception:
        pass
    choice = {"v": False}
    frm = tk.Frame(win, padx=16, pady=14)
    frm.pack()
    tk.Label(frm, text=question, justify="left", wraplength=380).pack()
    box = tk.Frame(frm)
    box.pack(pady=(12, 0))

    def yes():
        choice["v"] = True
        win.destroy()

    def no():
        win.destroy()

    # v55: порядок pack — сначала «Отмена» (крайняя справа), затем
    # «ok_text» слева от неё: стандарт Windows [ok_text] [Отмена]
    # (v58, шаг 2: «Отмена» — из локализации dlg.btn.cancel)
    tk.Button(box, text=_tr(loc, "dlg.btn.cancel"),
              width=12, command=no).pack(side="right")
    tk.Button(box, text=ok_text, width=12, command=yes).pack(side="right", padx=(0, 8))
    win.bind("<Escape>", lambda e: no())  # Esc — «Отмена», как в остальных диалогах
    win.bind("<Return>", lambda e: yes())
    win.protocol("WM_DELETE_WINDOW", no)
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    win.grab_set()
    win.focus_set()
    root.wait_window(win)
    return choice["v"]


def ask_delete(root: tk.Misc, pal: Dict[str, str], question: str,
               loc=None) -> bool:
    """Подтверждение удаления (v51, обобщено в v55): обёртка над
    ask_confirm с заголовком «Удаление» и кнопкой «Удалить». Esc и
    «Отмена» закрывают без удаления, Enter — «Удалить». True —
    удаление подтверждено. Тексты — из локализации (v58, шаг 2)."""
    return ask_confirm(root, pal, _tr(loc, "dlg.delete.title"), question,
                       ok_text=_tr(loc, "dlg.btn.delete"), loc=loc)


# ---------- информационное окно вместо messagebox ----------

def show_message(root: tk.Misc, pal: Dict[str, str], title: str, message: str,
                 ok_text: Optional[str] = None, loc=None) -> None:
    """Информационное окно (v55): собственное модальное окно вместо
    системного messagebox (showinfo/showwarning/showerror) — единый стиль
    приложения: тема через retheme_dialog, центрирование через
    center_dialog, иконка главного окна; Enter, Esc и крестик закрывают
    окно. По образцу ask_confirm, но с единственной кнопкой «ok_text»
    (ok_text=None — подпись из локализации dlg.btn.ok, v58 шаг 2)."""
    if ok_text is None:
        ok_text = _tr(loc, "dlg.btn.ok")
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    win.resizable(False, False)
    try:
        win.iconbitmap(ICON_FILE)   # v55: иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    frm = ttk.Frame(win, padding=10)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=message, justify="left", wraplength=420).pack(anchor="w")
    row = ttk.Frame(frm)
    row.pack(pady=(12, 0))

    def close(_e=None):
        win.destroy()

    ttk.Button(row, text=ok_text, command=close).pack()
    win.bind("<Return>", close)     # Enter — «ok_text»
    win.bind("<Escape>", close)     # Esc — закрыть
    win.protocol("WM_DELETE_WINDOW", close)
    retheme_dialog(win, pal)        # v51: диалог красится текущей темой
    center_dialog(root, win)        # v49: по центру главного окна
    win.grab_set()
    win.focus_set()
    win.wait_window()
    root.focus_set()                # фокус назад в главное окно после диалога


# ---------- окно «О программе» ----------

# Шрифты окна «О программе» (по образцу «О программе» из LauncherPPK):
# крупный полужирный заголовок, обычный текст, подчёркнутая ссылка
ABOUT_TITLE_FONT = ("Segoe UI", 13, "bold")
ABOUT_TEXT_FONT = ("Segoe UI", 9)
ABOUT_LINK_FONT = ("Segoe UI", 9, "underline")


def show_about(root: tk.Misc, pal: Dict[str, str], loc=None) -> None:
    """Окно «О программе» (по образцу LauncherPPK): крупный заголовок
    «NotesPPK v…», дата выпуска, краткое описание, автор, кликабельная
    ссылка на сайт (подчёркнутая, цвет ссылки активной темы, курсор-ладошка,
    webbrowser.open) и строка лицензии; кнопка «Закрыть» — справа.
    Единый стиль с show_message: Toplevel + transient, иконка ICON_FILE,
    перекраска retheme_dialog, центрирование center_dialog; Enter, Esc
    и крестик закрывают окно."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.about.title"))
    win.transient(root)
    win.resizable(False, False)
    try:
        win.iconbitmap(ICON_FILE)   # иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    win.configure(padx=18, pady=14)  # поля как в «О программе» LauncherPPK

    # Заголовок: название и версия крупным полужирным шрифтом
    # (v58, шаг 2: строки — из локализации dlg.about.*)
    tk.Label(win, text=_tr(loc, "dlg.about.version", version=APP_VERSION),
             font=ABOUT_TITLE_FONT,
             anchor="w").pack(fill="x", pady=(0, 4))

    # Дата выпуска (приглушённый цвет — как fg_muted у LauncherPPK)
    date_lbl = tk.Label(win,
                        text=_tr(loc, "dlg.about.release_date",
                                 date=APP_RELEASE_DATE),
                        font=ABOUT_TEXT_FONT, anchor="w")
    date_lbl.pack(fill="x", pady=(0, 10))

    # Краткое описание приложения
    tk.Label(win, text=_tr(loc, "dlg.about.description"),
             font=ABOUT_TEXT_FONT, justify="left", wraplength=380,
             anchor="w").pack(fill="x", pady=(0, 10))

    # Автор
    tk.Label(win, text=_tr(loc, "dlg.about.author", author=APP_AUTHOR),
             font=ABOUT_TEXT_FONT, anchor="w").pack(fill="x")

    # Кликабельная ссылка на сайт: подчёркнутая, цветом pal["link"],
    # курсор-ладошка, по клику — браузер по умолчанию
    site_lbl = tk.Label(win, text=_tr(loc, "dlg.about.site", site=APP_SITE),
                        font=ABOUT_LINK_FONT, cursor="hand2", anchor="w")
    site_lbl.pack(fill="x")
    site_lbl.bind(
        "<Button-1>",
        lambda _event: webbrowser.open(APP_SITE) or "break",
    )

    # Лицензия
    tk.Label(win, text=_tr(loc, "dlg.about.license", license=APP_LICENSE),
             font=ABOUT_TEXT_FONT, anchor="w").pack(fill="x", pady=(0, 12))

    # Кнопка «Закрыть» — строго самая правая (стандарт LauncherPPK)
    btn_bar = tk.Frame(win)
    btn_bar.pack(fill="x")

    def close(_e=None):
        win.destroy()

    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.close"), width=11,
               command=close).pack(side="right")

    win.protocol("WM_DELETE_WINDOW", close)
    win.bind("<Escape>", close)     # Esc — закрыть
    win.bind("<Return>", close)     # Enter — закрыть
    retheme_dialog(win, pal)        # диалог красится активной темой
    # retheme_dialog ставит win_fg на все Label — цвета даты и ссылки
    # возвращаются на место после перекраски
    date_lbl.config(fg=pal.get("hint_fg", pal["win_fg"]))
    site_lbl.config(fg=pal["link"])
    center_dialog(root, win)        # по центру главного окна
    win.grab_set()
    win.focus_set()
    win.wait_window()
    root.focus_set()                # фокус назад в главное окно после диалога


# ---------- диалоги слияния с Яндекс Диска ----------

def ask_summary(root: tk.Misc, pal: Dict[str, str],
                n_all: int, n_conf: int, n_del: int = 0,
                loc=None) -> Optional[str]:
    """Сводка по обновлению: что затронуто и как быть с конфликтами.
    Возвращает each / local / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.summary.* (v58, шаг 2)."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.summary.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    head = _tr(loc, "dlg.summary.header", n_all=n_all, n_conf=n_conf)
    if n_del:
        head += _tr(loc, "dlg.summary.header_del", n_del=n_del)
    head += _tr(loc, "dlg.summary.footer")
    tk.Label(frm, justify="left", wraplength=430,
             text=head).pack(anchor="w")
    # v55 (задача 1): пояснение разницы между перезаписью ЯДиска и паузой
    # (v58, шаг 2: пояснение — dlg.summary.hint)
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=_tr(loc, "dlg.summary.hint")
             ).pack(anchor="w", pady=(8, 0))
    box = tk.Frame(frm)
    box.pack(fill="x", pady=(10, 0))
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    # v55 (задача 1): ширины кнопок — по длине текста, ничего не обрезается
    tk.Button(box, text=_tr(loc, "dlg.summary.btn.each"), width=31,
              command=lambda: pick("each")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.summary.btn.local"), width=41,
              command=lambda: pick("local")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.btn.defer"), width=25,
              command=lambda: pick("defer")).pack(side="left")
    # v51: Esc и крестик — «Отложить (решить позже)», как и в диалоге
    # конфликта; раньше крестик молча оставлял локальные версии
    win.protocol("WM_DELETE_WINDOW", lambda: pick("defer"))
    win.bind("<Escape>", lambda e: pick("defer"))
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    root.wait_window(win)
    return choice["v"]


def ask_conflict(root: tk.Misc, pal: Dict[str, str], key: Tuple[str, str],
                 local_note: Dict[str, Any],
                 remote_note: Dict[str, Any],
                 loc=None) -> Optional[str]:
    """Диалог по одной заметке — утверждённая формулировка (вариант 3).
    Возвращает remote / local / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.conflict.* (v58, шаг 2)."""
    sect, title = key
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.conflict.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    tk.Label(frm, justify="left", wraplength=430,
             text=_tr(loc, "dlg.conflict.text", title=title)).pack(anchor="w")
    def fmt(ts):
        try:
            return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))
        except (OverflowError, OSError, TypeError, ValueError):
            return "?"
    tk.Label(frm, justify="left", anchor="w", font=FONT_MONO_DIALOG,
             text=_tr(loc, "dlg.conflict.dates",
                      remote=fmt(remote_note.get("modified")),
                      local=fmt(local_note.get("modified")))).pack(
        anchor="w", pady=(8, 2))
    tk.Label(frm, justify="left",
             text=_tr(loc, "dlg.conflict.question")).pack(anchor="w", pady=(6, 8))
    box = tk.Frame(frm)
    box.pack(fill="x")
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    # v55 (задача 1): ширины кнопок — по длине текста, ничего не обрезается
    tk.Button(box, text=_tr(loc, "dlg.conflict.btn.remote"), width=28,
              command=lambda: pick("remote")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.conflict.btn.local"), width=38,
              command=lambda: pick("local")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.btn.defer"), width=25,
              command=lambda: pick("defer")).pack(side="left")
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=(_tr(loc, "dlg.conflict.hint1") + "\n"
                   + _tr(loc, "dlg.conflict.hint2") + "\n"
                   + _tr(loc, "dlg.defer.hint"))).pack(anchor="w", pady=(10, 0))
    win.bind("<Escape>", lambda e: pick("defer"))  # v51: Esc — как «Отложить»
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    root.wait_window(win)
    return choice["v"]


def ask_delete_conflict(root: tk.Misc, pal: Dict[str, str], key: Tuple[str, str],
                        kind: str,
                        remote_note: Dict[str, Any],
                        loc=None) -> Optional[str]:
    """Диалог конфликта «удаление/правка» (v52). kind:
    deleted_there — заметка удалена на Яндекс Диске, здесь изменена;
    deleted_here — заметка удалена здесь, на Яндекс Диске изменена.
    Возвращает restore / delete / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.dconflict.* (v58, шаг 2)."""
    sect, title = key
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.dconflict.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    if kind == "deleted_here":
        head = _tr(loc, "dlg.dconflict.text_here", title=title)
        btn_keep, val_keep = _tr(loc, "dlg.dconflict.btn.restore"), "restore"
        hint = (_tr(loc, "dlg.dconflict.hint1_restore") + "\n"
                + _tr(loc, "dlg.dconflict.hint2_restore") + "\n"
                + _tr(loc, "dlg.defer.hint"))
    else:
        head = _tr(loc, "dlg.dconflict.text_there", title=title)
        btn_keep, val_keep = _tr(loc, "dlg.dconflict.btn.keep"), "keep"
        hint = (_tr(loc, "dlg.dconflict.hint1_keep") + "\n"
                + _tr(loc, "dlg.dconflict.hint2_keep") + "\n"
                + _tr(loc, "dlg.defer.hint"))
    tk.Label(frm, justify="left", wraplength=430, text=head).pack(anchor="w")
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=hint).pack(anchor="w", pady=(8, 0))
    box = tk.Frame(frm)
    box.pack(fill="x", pady=(10, 0))
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    tk.Button(box, text=btn_keep, width=20,
              command=lambda: pick(val_keep)).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.btn.delete"), width=12,
              command=lambda: pick("delete")).pack(side="left", padx=(0, 6))
    # v55 (задача 1): «Отложить (решить позже)» — пауза, а не перезапись
    tk.Button(box, text=_tr(loc, "dlg.btn.defer"), width=25,
              command=lambda: pick("defer")).pack(side="left")
    win.bind("<Escape>", lambda e: pick("defer"))  # v51-стиль: Esc — как «Отложить»
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    root.wait_window(win)
    return choice["v"]


def ask_no_baseline(root: tk.Misc, pal: Dict[str, str],
                    loc=None) -> Optional[str]:
    """Первая сверка с Яндекс Диском (v55, баг 2): на облаке уже есть
    заметки, а локальная база ни разу не сверялась — собственное окно
    вместо системного messagebox (тот же стиль, что у ask_summary /
    ask_conflict). Возвращает download / upload / defer (Esc и крестик —
    defer: синхронизация приостановлена без изменения данных)."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.no_baseline.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    tk.Label(frm, justify="left", wraplength=430,
             text=_tr(loc, "dlg.no_baseline.text")).pack(anchor="w")
    # пояснение разницы между тремя действиями (v55, баг 2; v58 — dlg.no_baseline.hint*)
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=(_tr(loc, "dlg.no_baseline.hint1") + "\n"
                   + _tr(loc, "dlg.no_baseline.hint2") + "\n"
                   + _tr(loc, "dlg.no_baseline.hint3"))
             ).pack(anchor="w", pady=(8, 0))
    box = tk.Frame(frm)
    box.pack(fill="x", pady=(10, 0))
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    # v55 (баг 2): ширины кнопок — по длине текста, ничего не обрезается
    tk.Button(box, text=_tr(loc, "dlg.no_baseline.btn.download"), width=43,
              command=lambda: pick("download")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.no_baseline.btn.upload"), width=41,
              command=lambda: pick("upload")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.no_baseline.btn.defer"), width=28,
              command=lambda: pick("defer")).pack(side="left")
    # Esc и крестик — «Отложить», как в остальных диалогах слияния (v51-стиль)
    win.protocol("WM_DELETE_WINDOW", lambda: pick("defer"))
    win.bind("<Escape>", lambda e: pick("defer"))
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    root.wait_window(win)
    return choice["v"]


# ---------- подключение Яндекс Диска ----------

def connect_dialog(root: tk.Misc, pal: Dict[str, str],
                   on_connected: Callable[[], None],
                   loc=None) -> None:
    """Диалог ввода OAuth-токена Яндекс Диска. Токен записывается через
    storage.save_token (yd_token.json); после успешной записи окно
    закрывается и вызывается on_connected (в приложении это запуск
    синхронизации). Пустой токен и ошибка записи показываются через
    show_message — окно при этом остаётся открытым. Esc и крестик —
    закрыть без подключения (v51). Тексты — из локализации
    dlg.connect.* (v58, шаг 2)."""
    dlg = tk.Toplevel(root)
    dlg.title(_tr(loc, "dlg.connect.title"))
    dlg.transient(root)
    dlg.grab_set()
    dlg.resizable(False, False)

    # 2-шаговая инструкция (v58, шаг 0): как получить токен и куда его вставить
    # (v58, шаг 2: текст — dlg.connect.instructions)
    ttk.Label(
        dlg,
        text=_tr(loc, "dlg.connect.instructions"),
        wraplength=520, justify="left", font=FONT_DIALOG_LABEL,
    ).pack(anchor="w", padx=12, pady=(14, 8))

    entry = ttk.Entry(dlg, width=70)
    entry.pack(padx=12, pady=4)
    entry.bind("<Control-KeyPress>", entry_ctrl_key)  # вставка в любой раскладке (v48)
    entry.focus_set()

    def open_poligon():
        """Открыть Полигон Яндекс.Диска в браузере по умолчанию (v58, шаг 0)."""
        webbrowser.open("https://yandex.ru/dev/disk/poligon/")

    # заметная акцентная кнопка получения токена (цвет — из активной темы,
    # перекраска выполняется ниже после retheme_dialog)
    btn_get = tk.Button(dlg, text=_tr(loc, "dlg.connect.btn.get_token"),
                        command=open_poligon)
    btn_get.pack(anchor="w", padx=12, pady=(6, 10))

    def ok():
        token = entry.get().strip()
        if not token:
            show_message(dlg, pal, _tr(loc, "dlg.connect.empty_title"),
                         _tr(loc, "dlg.connect.empty_msg"), loc=loc)
            return
        err = save_token(token)   # storage.py: запись yd_token.json
        if err:
            show_message(dlg, pal, _tr(loc, "dlg.connect.error_title"),
                         _tr(loc, "dlg.connect.save_error", error=err),
                         loc=loc)
            return
        dlg.destroy()
        on_connected()

    # нижняя панель кнопок справа: действие слева, отмена справа (стандарт Windows)
    btn_bar = ttk.Frame(dlg)
    btn_bar.pack(side="bottom", fill="x", padx=12, pady=10)
    # v58: при side="right" первым упакованным встаёт крайним справа —
    # сначала «Отмена», затем «Подключить» слева от неё: [Подключить] [Отмена]
    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.cancel"),
               command=lambda: dlg.destroy()).pack(side="right")
    ttk.Button(btn_bar, text=_tr(loc, "dlg.connect.btn.connect"),
               command=ok).pack(side="right", padx=(0, 8))

    dlg.bind("<Return>", lambda e: ok())
    dlg.bind("<Escape>", lambda e: dlg.destroy())  # v51: Esc — закрыть без подключения

    # автоподбор размера окна по содержимому — всё вмещается без обрезания
    dlg.update_idletasks()
    center_dialog(root, dlg)
    retheme_dialog(dlg, pal)
    # после перекраски темы вернуть акцентной кнопке цвета выделения темы
    btn_get.config(bg=pal["select_bg"], fg=pal["select_fg"],
                   activebackground=pal["select_bg"],
                   activeforeground=pal["select_fg"])


def first_run_wizard(root: tk.Misc, pal: Dict[str, str],
                     on_connect: Callable[[], None],
                     loc=None) -> None:
    """Мастер первого запуска (v57, шаг 3): показывается при чистом старте —
    нет ни базы заметок, ни токена Яндекс Диска. Кратко объясняет, как всё
    устроено (локальное хранение + синхронизация с папкой /NotesPPK), и
    предлагает подключить аккаунт; «Позже» / Esc / крестик — закрыть без
    подключения (приложение работает как раньше, баннер «Диск не подключён»).
    При нажатии «Подключить Яндекс Диск…» окно закрывается и вызывается
    on_connect (в приложении это открывает обычный диалог ввода токена)."""
    dlg = tk.Toplevel(root)
    dlg.title(_tr(loc, "dlg.first_run.title"))
    dlg.transient(root)
    dlg.grab_set()
    dlg.resizable(False, False)
    try:
        dlg.iconbitmap(ICON_FILE)
    except tk.TclError:
        pass
    dlg.geometry("520x250")
    center_dialog(root, dlg, 520, 250)

    ttk.Label(
        dlg,
        text=(_tr(loc, "dlg.first_run.msg") + "\n\n"
              + _tr(loc, "dlg.first_run.bullet1") + "\n"
              + _tr(loc, "dlg.first_run.bullet2")),
        wraplength=480, justify="left", font=FONT_DIALOG_LABEL,
    ).pack(anchor="w", padx=14, pady=(14, 10))

    # нижняя панель кнопок справа: действие слева, отмена справа (стандарт Windows)
    btn_bar = ttk.Frame(dlg)
    btn_bar.pack(side="bottom", fill="x", padx=14, pady=10)
    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.later"),
               command=lambda: dlg.destroy()).pack(side="right")
    ttk.Button(btn_bar, text=_tr(loc, "dlg.first_run.btn.connect"),
               command=lambda: (dlg.destroy(), on_connect())).pack(
        side="right", padx=(0, 8))

    dlg.bind("<Return>", lambda e: (dlg.destroy(), on_connect()))
    dlg.bind("<Escape>", lambda e: dlg.destroy())  # v51-стиль: Esc — отложить
    retheme_dialog(dlg, pal)