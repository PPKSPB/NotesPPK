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
  • ask_summary — сводка по обновлению из облака («посмотреть
    конфликты по одному» / «оставить локальные (перезаписать облако)» /
    «отложить (решить позже)»);
  • ask_conflict — конфликт версий одной заметки (взять с облака /
    оставить вашу (перезаписать облако) / отложить (решить позже));
  • ask_delete_conflict — конфликт «удаление/правка» (v52);
  • connect_dialog — ввод OAuth-токена для подключения Яндекс Диска;
  • gdrive_connect_dialog — подключение Google Drive по OAuth 2.0 + PKCE
    в фоновом потоке (шаг 3.2);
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

import os
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import (FONT_MONO_DIALOG, FONT_DIALOG_LABEL, UNDO_LIMIT,
                    ICON_FILE, APP_VERSION, APP_RELEASE_DATE,
                    APP_AUTHOR, APP_SITE, APP_LICENSE,
                    PROVIDER_YANDEX, PROVIDER_GDRIVE)
from gdrive_oauth import (get_gdrive_client_creds, start_oauth_pkce_flow,
                          save_gdrive_bundle)
from localization import BUILTIN_LOCALIZATIONS
from storage import (save_token, get_cloud_provider_id,
                     set_cloud_provider_id, update_settings)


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


def rename_note_dialog(root: tk.Misc, pal: Dict[str, str],
                       current_note: str, sections: List[str],
                       current_section: str = "", loc=None
                       ) -> Optional[Dict[str, str]]:
    """Окно переименования заметки с переносом в другой раздел (v60 UX).

    В отличие от ask_name, в этом диалоге (он только для заметок)
    помимо поля заголовка есть выпадающий список разделов
    (ttk.Combobox, state="readonly",
    по умолчанию выбран current_section). Горячие клавиши, Esc/Enter,
    порядок кнопок и стек Undo/Redo — как в ask_name. Возвращает
    {"name": str, "section": str} при подтверждении или None при отмене.
    Тексты — из локализации dlg.note.rename.title / dlg.note.section_lbl /
    msg.note.rename / dlg.btn.*."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.note.rename.title"))
    win.transient(root)
    win.resizable(False, False)
    win.grab_set()
    try:
        win.iconbitmap(ICON_FILE)   # иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    win.lift()
    win.focus_force()
    frm = ttk.Frame(win, padding=10)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=_tr(loc, "msg.note.rename")).pack(anchor="w")
    entry = ttk.Entry(frm, width=40)
    entry.pack(fill="x", pady=(4, 6))
    entry.insert(0, current_note)
    entry.icursor("end")

    # выпадающий список разделов: readonly, выбран текущий раздел заметки
    row_sec = ttk.Frame(frm)
    row_sec.pack(fill="x", pady=(0, 8))
    ttk.Label(row_sec, text=_tr(loc, "dlg.note.section_lbl")).pack(
        side="left")
    section_var = tk.StringVar(value=current_section)
    cb_sec = ttk.Combobox(row_sec, textvariable=section_var,
                          state="readonly", values=list(sections),
                          width=37)
    cb_sec.pack(side="left", padx=(6, 0), fill="x", expand=True)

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
                # вставка/вырезка попадают в историю — Ctrl+Z откатит ввод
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
        result["value"] = {"name": entry.get(),
                           "section": section_var.get()}
        win.grab_release()
        win.destroy()

    def cancel(_e=None):
        win.grab_release()
        win.destroy()

    entry.bind("<Key>", record)
    entry.bind("<Control-KeyPress>", ctrl_key)
    win.bind("<Return>", ok)
    win.bind("<Escape>", cancel)   # Esc — закрыть без применения изменений
    row = ttk.Frame(frm)
    row.pack(fill="x")
    # порядок pack — сначала «Отмена» (крайняя справа), затем «ОК» слева:
    # стандарт Windows [ОК] [Отмена], как в ask_name и других диалогах
    ttk.Button(row, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")
    ttk.Button(row, text=_tr(loc, "dlg.btn.ok"),
               command=ok).pack(side="right", padx=(0, 6))
    win.protocol("WM_DELETE_WINDOW", cancel)
    entry.focus_set()
    retheme_dialog(win, pal)   # диалог красится активной темой
    center_dialog(root, win)   # по центру главного окна
    win.wait_window(win)
    root.focus_set()           # фокус назад в главное окно после диалога
    return result["value"]


# ---------- подтверждение удаления ----------

def _btn_width(text: str) -> int:
    """Ширина кнопки в символах: не меньше 12 и с запасом к длине надписи,
    чтобы подписи кнопок не обрезались (фикс 29.12.2026)."""
    return max(12, len(text) + 4)


def ask_confirm(root: tk.Misc, pal: Dict[str, str], title: str, question: str,
                ok_text: Optional[str] = None, loc=None,
                yes_text: Optional[str] = None,
                no_text: Optional[str] = None) -> bool:
    """Универсальное подтверждение (v55): собственное окно вместо
    системного messagebox — системное окно не перекрашивается темами
    и не поддаётся унификации Esc. Esc и «Отмена» закрывают с False,
    Enter и кнопка «ok_text» — с True. Тот же стиль, что у ask_name /
    ask_summary: Toplevel + transient, перекраска retheme_dialog,
    центрирование center_dialog, порядок кнопок Windows [ok_text] [Отмена].
    ok_text=None — подпись кнопки берётся из локализации (dlg.btn.ok);
    loc — экземпляр LocalizationManager (v58, шаг 2).
    Шаг 3.4b: yes_text/no_text — необязательные подписи кнопок «Да»/«Нет»
    (yes_text приоритетнее ok_text, no_text — вместо dlg.btn.cancel);
    значения по умолчанию полностью сохраняют прежнюю совместимость."""
    label_ok = yes_text or ok_text or _tr(loc, "dlg.btn.ok")
    label_cancel = no_text or _tr(loc, "dlg.btn.cancel")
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
        try:
            win.grab_release()   # синхронно с ok/cancel в ask_name
        except tk.TclError:
            pass
        choice["v"] = True
        win.destroy()

    def no():
        try:
            win.grab_release()   # синхронно с ok/cancel в ask_name
        except tk.TclError:
            pass
        win.destroy()

    # v55: порядок pack — сначала «Отмена» (крайняя справа), затем
    # «ok_text» слева от неё: стандарт Windows [ok_text] [Отмена]
    # (v58, шаг 2: «Отмена» — из локализации dlg.btn.cancel;
    #  шаг 3.4b: подписи могут переопределяться через yes_text/no_text)
    # фикс 29.12.2026: ширина — по длине надписи, ничего не обрезается
    tk.Button(box, text=label_cancel,
              width=_btn_width(label_cancel), command=no).pack(side="right")
    tk.Button(box, text=label_ok, width=_btn_width(label_ok),
              command=yes).pack(side="right", padx=(0, 8))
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

    ttk.Button(row, text=ok_text, width=_btn_width(ok_text),
               command=close).pack()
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

    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.close"),
               width=_btn_width(_tr(loc, "dlg.btn.close")),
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


# ---------- диалоги слияния с облаком ----------

def ask_summary(root: tk.Misc, pal: Dict[str, str],
                n_all: int, n_conf: int, n_del: int = 0,
                loc=None, cloud_name: str = "") -> Optional[str]:
    """Сводка по обновлению: что затронуто и как быть с конфликтами.
    Возвращает each / local / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.summary.* (v58, шаг 2).
    Правка 29.12.2026: cloud_name — имя активного провайдера для
    плейсхолдера {name}; при пустом значении подстановка отключается."""
    win = tk.Toplevel(root)
    kw = {"name": cloud_name} if cloud_name else {}
    win.title(_tr(loc, "dlg.summary.title", **kw))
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
    # v55 (задача 1): пояснение разницы между перезаписью облака и паузой
    # (v58, шаг 2: пояснение — dlg.summary.hint)
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=_tr(loc, "dlg.summary.hint", **kw)
             ).pack(anchor="w", pady=(8, 0))
    box = tk.Frame(frm)
    box.pack(fill="x", pady=(10, 0))
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    # v55 (задача 1): ширины кнопок — по длине текста, ничего не обрезается
    # (фикс 29.12.2026: единый хелпер _btn_width вместо ручных чисел)
    _each = _tr(loc, "dlg.summary.btn.each")
    _local = _tr(loc, "dlg.summary.btn.local", **kw)
    _defer = _tr(loc, "dlg.btn.defer")
    tk.Button(box, text=_each, width=_btn_width(_each),
              command=lambda: pick("each")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_local, width=_btn_width(_local),
              command=lambda: pick("local")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_defer, width=_btn_width(_defer),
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
                 loc=None, cloud_name: str = "") -> Optional[str]:
    """Диалог по одной заметке — утверждённая формулировка (вариант 3).
    Возвращает remote / local / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.conflict.* (v58, шаг 2).
    Правка 29.12.2026: cloud_name — имя активного провайдера для {name}."""
    sect, title = key
    kw = {"name": cloud_name} if cloud_name else {}
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.conflict.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    tk.Label(frm, justify="left", wraplength=430,
             text=_tr(loc, "dlg.conflict.text", title=title,
                      **kw)).pack(anchor="w")
    def fmt(ts):
        try:
            return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))
        except (OverflowError, OSError, TypeError, ValueError):
            return "?"
    tk.Label(frm, justify="left", anchor="w", font=FONT_MONO_DIALOG,
             text=_tr(loc, "dlg.conflict.dates",
                      remote=fmt(remote_note.get("modified")),
                      local=fmt(local_note.get("modified")), **kw)).pack(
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
    # (фикс 29.12.2026: единый хелпер _btn_width вместо ручных чисел)
    _remote = _tr(loc, "dlg.conflict.btn.remote", **kw)
    _local = _tr(loc, "dlg.conflict.btn.local", **kw)
    _defer = _tr(loc, "dlg.btn.defer")
    tk.Button(box, text=_remote, width=_btn_width(_remote),
              command=lambda: pick("remote")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_local, width=_btn_width(_local),
              command=lambda: pick("local")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_defer, width=_btn_width(_defer),
              command=lambda: pick("defer")).pack(side="left")
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=(_tr(loc, "dlg.conflict.hint1", **kw) + "\n"
                   + _tr(loc, "dlg.conflict.hint2", **kw) + "\n"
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
                        loc=None, cloud_name: str = "") -> Optional[str]:
    """Диалог конфликта «удаление/правка» (v52). kind:
    deleted_there — заметка удалена в облаке, здесь изменена;
    deleted_here — заметка удалена здесь, в облаке изменена.
    Возвращает restore / delete / defer (Esc и крестик — defer).
    Тексты — из локализации dlg.dconflict.* (v58, шаг 2).
    Правка 29.12.2026: cloud_name — имя активного провайдера для {name}."""
    sect, title = key
    kw = {"name": cloud_name} if cloud_name else {}
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.dconflict.title"))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    if kind == "deleted_here":
        head = _tr(loc, "dlg.dconflict.text_here", title=title, **kw)
        btn_keep, val_keep = _tr(loc, "dlg.dconflict.btn.restore"), "restore"
        hint = (_tr(loc, "dlg.dconflict.hint1_restore", **kw) + "\n"
                + _tr(loc, "dlg.dconflict.hint2_restore", **kw) + "\n"
                + _tr(loc, "dlg.defer.hint"))
    else:
        head = _tr(loc, "dlg.dconflict.text_there", title=title, **kw)
        btn_keep, val_keep = _tr(loc, "dlg.dconflict.btn.keep"), "keep"
        hint = (_tr(loc, "dlg.dconflict.hint1_keep", **kw) + "\n"
                + _tr(loc, "dlg.dconflict.hint2_keep", **kw) + "\n"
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
    tk.Button(box, text=btn_keep, width=_btn_width(btn_keep),
              command=lambda: pick(val_keep)).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_tr(loc, "dlg.btn.delete"),
              width=_btn_width(_tr(loc, "dlg.btn.delete")),
              command=lambda: pick("delete")).pack(side="left", padx=(0, 6))
    # v55 (задача 1): «Отложить (решить позже)» — пауза, а не перезапись
    tk.Button(box, text=_tr(loc, "dlg.btn.defer"),
              width=_btn_width(_tr(loc, "dlg.btn.defer")),
              command=lambda: pick("defer")).pack(side="left")
    win.bind("<Escape>", lambda e: pick("defer"))  # v51-стиль: Esc — как «Отложить»
    retheme_dialog(win, pal)
    win.update_idletasks()
    center_dialog(root, win)
    root.wait_window(win)
    return choice["v"]


def ask_no_baseline(root: tk.Misc, pal: Dict[str, str],
                    loc=None, cloud_name: str = "") -> Optional[str]:
    """Первая сверка с облаком (v55, баг 2): на облаке уже есть
    заметки, а локальная база ни разу не сверялась — собственное окно
    вместо системного messagebox (тот же стиль, что у ask_summary /
    ask_conflict). Возвращает download / upload / defer (Esc и крестик —
    defer: синхронизация приостановлена без изменения данных).
    Правка 29.12.2026: cloud_name — имя активного провайдера для {name}."""
    kw = {"name": cloud_name} if cloud_name else {}
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.no_baseline.title", **kw))
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    frm = tk.Frame(win, padx=14, pady=12)
    frm.pack(fill="both", expand=True)
    tk.Label(frm, justify="left", wraplength=430,
             text=_tr(loc, "dlg.no_baseline.text", **kw)).pack(anchor="w")
    # пояснение разницы между тремя действиями (v55, баг 2; v58 — dlg.no_baseline.hint*)
    tk.Label(frm, justify="left", wraplength=430, fg=pal["hint_fg"],
             text=(_tr(loc, "dlg.no_baseline.hint1", **kw) + "\n"
                   + _tr(loc, "dlg.no_baseline.hint2", **kw) + "\n"
                   + _tr(loc, "dlg.no_baseline.hint3"))
             ).pack(anchor="w", pady=(8, 0))
    box = tk.Frame(frm)
    box.pack(fill="x", pady=(10, 0))
    choice = {"v": None}
    def pick(v):
        choice["v"] = v
        win.destroy()
    # v55 (баг 2): ширины кнопок — по длине текста, ничего не обрезается
    # (фикс 29.12.2026: единый хелпер _btn_width вместо ручных чисел)
    _download = _tr(loc, "dlg.no_baseline.btn.download", **kw)
    _upload = _tr(loc, "dlg.no_baseline.btn.upload", **kw)
    _defer = _tr(loc, "dlg.no_baseline.btn.defer")
    tk.Button(box, text=_download, width=_btn_width(_download),
              command=lambda: pick("download")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_upload, width=_btn_width(_upload),
              command=lambda: pick("upload")).pack(side="left", padx=(0, 6))
    tk.Button(box, text=_defer, width=_btn_width(_defer),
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


# ---------- подключение Google Drive (шаг 3.2) ----------

def gdrive_connect_dialog(root: tk.Misc, pal: Dict[str, str],
                          on_connected: Callable[[], None],
                          loc=None) -> None:
    """Диалог подключения Google Drive (шаг 3.2). Запускает полный
    OAuth 2.0 + PKCE-поток в фоновом daemon-потоке
    (gdrive_oauth.start_oauth_pkce_flow): открывает браузер со страницей
    согласия Google и ждёт callback на одноразовый локальный сервер.
    Полученный bundle токенов сохраняется через save_gdrive_bundle
    (gdrive_token.json через DPAPI-хранилище storage); при успехе окно
    закрывается и вызывается on_connected. Отмена («Отмена», крестик,
    Esc) ставит stop_event и прерывает ожидание. Поля Client ID/Secret
    предзаполнены встроенными учётными данными (get_gdrive_client_creds)
    и позволяют указать свои; сохранённые значения уходят в настройки
    через update_settings. Тексты — из локализации gdrive.* (шаг 3.1)."""
    dlg = tk.Toplevel(root)
    dlg.title(_tr(loc, "gdrive.connect_title"))
    dlg.transient(root)
    dlg.grab_set()
    dlg.resizable(False, False)
    try:
        dlg.iconbitmap(ICON_FILE)
    except tk.TclError:
        pass

    ttk.Label(
        dlg,
        text=_tr(loc, "gdrive.connect_desc"),
        wraplength=520, justify="left", font=FONT_DIALOG_LABEL,
    ).pack(anchor="w", padx=12, pady=(14, 8))

    # учётные данные OAuth-клиента: поля видны всегда и предзаполнены
    # встроенными значениями — это покрывает случай «хочу указать свой клиент»
    cid_default, csec_default = get_gdrive_client_creds()

    ttk.Label(dlg, text=_tr(loc, "gdrive.client_id_lbl"),
              font=FONT_DIALOG_LABEL).pack(anchor="w", padx=12)
    entry_id = ttk.Entry(dlg, width=70)
    entry_id.insert(0, cid_default)
    entry_id.pack(padx=12, pady=(2, 6))
    entry_id.bind("<Control-KeyPress>", entry_ctrl_key)  # вставка в любой раскладке (v48)

    ttk.Label(dlg, text=_tr(loc, "gdrive.client_secret_lbl"),
              font=FONT_DIALOG_LABEL).pack(anchor="w", padx=12)
    entry_sec = ttk.Entry(dlg, width=70)
    entry_sec.insert(0, csec_default)
    entry_sec.pack(padx=12, pady=(2, 6))
    entry_sec.bind("<Control-KeyPress>", entry_ctrl_key)

    # строка статуса: изначально пустая; показывает «ожидание браузера»
    # или текст ошибки авторизации (tk.Label — перекрашивается retheme_dialog)
    lbl_status = tk.Label(dlg, text="", wraplength=520, justify="left",
                          font=FONT_DIALOG_LABEL)
    lbl_status.pack(anchor="w", padx=12, pady=(0, 6))

    stop_event = threading.Event()  # общий сигнал отмены для фонового потока

    def cancel():
        """Отмена: прервать ожидание фонового потока и закрыть окно."""
        stop_event.set()
        dlg.destroy()

    def on_failure(err):
        """Ошибка авторизации: если окно ещё открыто и поток не отменялся —
        вернуть кнопку в активное состояние и показать ошибку в статусе."""
        try:
            alive = bool(dlg.winfo_exists())
        except tk.TclError:
            alive = False
        if alive and not stop_event.is_set():
            lbl_status.config(text=_tr(loc, "gdrive.auth_err", err=str(err)))
            btn_browser.config(state="normal")

    def on_success(bundle):
        """Авторизация прошла: сохранить bundle токенов и закрыть диалог."""
        err = save_gdrive_bundle(bundle)
        if err:
            on_failure(f"GDrive: {err}")
            return
        dlg.destroy()
        on_connected()

    def start_flow():
        """Запустить OAuth-поток в фоне; обновления UI — только через after."""
        client_id = entry_id.get().strip()
        client_secret = entry_sec.get().strip()
        if not client_id:
            show_message(dlg, pal, _tr(loc, "gdrive.connect_title"),
                         _tr(loc, "gdrive.no_client_id"), loc=loc)
            return
        # поля учётных данных отображались — запоминаем введённые значения
        update_settings({"gdrive_client_id": client_id,
                         "gdrive_client_secret": client_secret})
        btn_browser.config(state="disabled")
        lbl_status.config(text=_tr(loc, "gdrive.waiting_browser"))

        def worker():
            """Фоновая работа: полный PKCE-поток; результат — в UI-поток."""
            try:
                bundle = start_oauth_pkce_flow(
                    client_id=client_id, client_secret=client_secret,
                    stop_event=stop_event)
            except Exception as exc:  # ValueError/TimeoutError/RuntimeError/OSError
                dlg.after(0, lambda e=exc: on_failure(e))
                return
            dlg.after(0, lambda: on_success(bundle))

        threading.Thread(target=worker, daemon=True).start()

    # акцентная кнопка запуска авторизации (tk.Button — перекрашивается темой)
    btn_browser = tk.Button(dlg, text=_tr(loc, "gdrive.btn_browser"),
                            command=start_flow)
    btn_browser.pack(anchor="w", padx=12, pady=(0, 8))

    # нижняя панель кнопок справа: отмена крайняя справа (стандарт Windows)
    btn_bar = ttk.Frame(dlg)
    btn_bar.pack(side="bottom", fill="x", padx=12, pady=10)
    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")

    dlg.protocol("WM_DELETE_WINDOW", cancel)  # крестик — отмена с остановкой потока
    dlg.bind("<Return>", lambda e: start_flow())
    dlg.bind("<Escape>", lambda e: cancel())  # Esc — отмена (v51-стиль)

    # автоподбор размера окна по содержимому — всё вмещается без обрезания
    dlg.update_idletasks()
    center_dialog(root, dlg)
    retheme_dialog(dlg, pal)
    # после перекраски темы вернуть акцентной кнопке цвета выделения темы
    btn_browser.config(bg=pal["select_bg"], fg=pal["select_fg"],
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
    С шага 3.2 предлагает выбрать облако (Яндекс Диск / Google Drive): для
    русского интерфейса по умолчанию — Яндекс Диск, иначе — Google Drive;
    выбранный провайдер сохраняется через set_cloud_provider_id. При
    нажатии «Подключить…» окно закрывается и вызывается on_connect (в
    приложении это открывает диалог подключения выбранного облака)."""
    dlg = tk.Toplevel(root)
    dlg.title(_tr(loc, "dlg.first_run.title"))
    dlg.transient(root)
    dlg.grab_set()
    dlg.resizable(False, False)
    try:
        dlg.iconbitmap(ICON_FILE)
    except tk.TclError:
        pass
    dlg.geometry("520x340")
    center_dialog(root, dlg, 520, 340)

    ttk.Label(
        dlg,
        text=(_tr(loc, "dlg.first_run.msg") + "\n\n"
              + _tr(loc, "dlg.first_run.bullet1") + "\n"
              + _tr(loc, "dlg.first_run.bullet2")),
        wraplength=480, justify="left", font=FONT_DIALOG_LABEL,
    ).pack(anchor="w", padx=14, pady=(14, 10))

    # выбор облачного провайдера (шаг 3.2): для русского интерфейса по
    # умолчанию — Яндекс Диск, иначе — Google Drive. Значение языка: у
    # LocalizationManager язык хранится в «current», «lang» — на будущее.
    lang = getattr(loc, "lang", None) or getattr(loc, "current", "ru")
    var_provider = tk.StringVar(
        value=PROVIDER_YANDEX if lang == "ru" else PROVIDER_GDRIVE)

    ttk.Label(dlg, text=_tr(loc, "wizard.choose_cloud"),
              font=FONT_DIALOG_LABEL).pack(anchor="w", padx=14, pady=(0, 4))
    rb_frame = tk.Frame(dlg)
    rb_frame.pack(anchor="w", padx=14, pady=(0, 8))
    for pid, key in ((PROVIDER_YANDEX, "cloud.yandex"),
                     (PROVIDER_GDRIVE, "cloud.gdrive")):
        # tk.Radiobutton красим палитрой явно: retheme_dialog их не трогает
        tk.Radiobutton(
            rb_frame, text=_tr(loc, key), variable=var_provider, value=pid,
            bg=pal["win_bg"], fg=pal["win_fg"],
            activebackground=pal["win_bg"], activeforeground=pal["win_fg"],
            selectcolor=pal["entry_bg"],
            font=FONT_DIALOG_LABEL, anchor="w",
        ).pack(anchor="w", fill="x")

    def connect_and_close():
        """Запомнить выбранный провайдер и открыть диалог подключения."""
        set_cloud_provider_id(var_provider.get())
        dlg.destroy()
        on_connect()

    # нижняя панель кнопок справа: действие слева, отмена справа (стандарт Windows)
    btn_bar = ttk.Frame(dlg)
    btn_bar.pack(side="bottom", fill="x", padx=14, pady=10)
    ttk.Button(btn_bar, text=_tr(loc, "dlg.btn.later"),
               command=lambda: dlg.destroy()).pack(side="right")
    ttk.Button(btn_bar, text=_tr(loc, "dlg.first_run.btn.connect"),
               command=connect_and_close).pack(side="right", padx=(0, 8))

    dlg.bind("<Return>", lambda e: connect_and_close())
    dlg.bind("<Escape>", lambda e: dlg.destroy())  # v51-стиль: Esc — отложить
    retheme_dialog(dlg, pal)


# ---------- импорт заметок (v60) ----------

def import_notes_dialog(root: tk.Misc, pal: Dict[str, str],
                        current_section: str = "",
                        loc=None) -> Optional[Dict[str, Any]]:
    """Диалог импорта заметок из Evernote и простых файлов (v60).

    Выбор одного или нескольких файлов (.enex / .txt / .md) через
    filedialog.askopenfilenames, режим приёмника (текущий раздел /
    раздел по имени файла / выбранный раздел) и чекбокс «Добавлять теги
    Evernote в текст заметки». Кнопки по стандарту Windows:
    [Импортировать] [Отмена] — «Отмена» крайняя справа; Esc и крестик —
    отмена без изменений. Возвращает None при отмене или
    {"files": [str], "mode": str, "custom_section": str,
     "include_tags": bool} при подтверждении. Сам разбор файлов выполняет
    вызывающая сторона (в фоновом потоке) — диалог только собирает
    параметры. Тексты — из локализации dlg.import.*."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "dlg.import.title"))
    win.transient(root)
    win.resizable(False, False)
    win.grab_set()
    try:
        win.iconbitmap(ICON_FILE)   # иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=_tr(loc, "dlg.import.desc"), wraplength=440,
              justify="left").pack(anchor="w")

    # строка выбранных файлов (read-only поле + кнопка выбора)
    row_files = ttk.Frame(frm)
    row_files.pack(fill="x", pady=(10, 0))
    ttk.Label(row_files, text=_tr(loc, "dlg.import.files_lbl")).pack(
        side="left")
    files_var = tk.StringVar(value="")
    entry_files = ttk.Entry(row_files, textvariable=files_var, width=48,
                            state="readonly")
    entry_files.pack(side="left", padx=(6, 6), fill="x", expand=True)
    selected: List[str] = []

    def choose_files():
        """Открыть системный выбор файлов с фильтрами форматов импорта."""
        paths = filedialog.askopenfilenames(
            parent=win,
            title=_tr(loc, "dlg.import.title"),
            filetypes=[("Evernote / текст", "*.enex;*.txt;*.md"),
                       ("Evernote (.enex)", "*.enex"),
                       ("Текст (.txt; .md)", "*.txt;*.md")])
        if not paths:
            return
        selected.extend(p for p in paths if p not in selected)
        # показываем имена (полные пути слишком длинны для строки)
        names = [os.path.basename(p) for p in selected]
        shown = ", ".join(names)
        if len(shown) > 120:
            shown = "…" + shown[-117:]
        files_var.set(shown)
        # v60 UX: после закрытия системного выбора файлов вернуть фокус
        # и поднимать диалог импорта, чтобы Esc работал сразу
        win.lift()
        win.focus_force()

    ttk.Button(row_files, text=_tr(loc, "dlg.import.btn.files"),
               command=choose_files).pack(side="left")

    # режим приёмника: три радиокнопки + поле имени для «В выбранный раздел»
    ttk.Label(frm, text=_tr(loc, "dlg.import.mode_lbl")).pack(
        anchor="w", pady=(10, 0))
    mode_var = tk.StringVar(value="file_name")
    mode_frame = tk.Frame(frm)
    mode_frame.pack(anchor="w")
    # tk.Radiobutton красим палитрой явно: retheme_dialog их не трогает
    for value, key in (("current", "dlg.import.mode.current"),
                       ("file_name", "dlg.import.mode.file_name"),
                       ("custom", "dlg.import.mode.custom")):
        tk.Radiobutton(
            mode_frame, text=_tr(loc, key), variable=mode_var, value=value,
            bg=pal["win_bg"], fg=pal["win_fg"],
            activebackground=pal["win_bg"], activeforeground=pal["win_fg"],
            selectcolor=pal["entry_bg"], anchor="w",
        ).pack(anchor="w", fill="x")

    row_custom = ttk.Frame(frm)
    row_custom.pack(fill="x", pady=(2, 0))
    ttk.Label(row_custom, text=_tr(loc, "dlg.import.custom_lbl")).pack(
        side="left")
    custom_var = tk.StringVar(value=current_section)
    entry_custom = ttk.Entry(row_custom, textvariable=custom_var, width=40)
    entry_custom.pack(side="left", padx=(6, 0), fill="x", expand=True)
    entry_custom.bind("<Control-KeyPress>", entry_ctrl_key)  # любая раскладка

    def on_mode_change(*_args):
        """Поле имени раздела активно только в режиме «В выбранный раздел»."""
        state = "normal" if mode_var.get() == "custom" else "disabled"
        entry_custom.config(state=state)

    mode_var.trace_add("write", on_mode_change)
    on_mode_change()

    # чекбокс тегов Evernote (tk.Checkbutton красим палитрой явно);
    # по умолчанию выключен: теги Evernote обычно не нужны в тексте
    tags_var = tk.BooleanVar(value=False)
    tk.Checkbutton(frm, text=_tr(loc, "dlg.import.chk_tags"),
                   variable=tags_var,
                   bg=pal["win_bg"], fg=pal["win_fg"],
                   activebackground=pal["win_bg"],
                   activeforeground=pal["win_fg"],
                   selectcolor=pal["entry_bg"]).pack(anchor="w", pady=(10, 0))

    result = {"value": None}

    def ok(_e=None):
        if not selected:
            show_message(win, pal, _tr(loc, "dlg.import.title"),
                         _tr(loc, "dlg.import.no_files"), loc=loc)
            return "break"
        if mode_var.get() == "custom":
            # имя целиком из пробелов отбраковываем (правило имён проекта)
            if not custom_var.get().strip():
                show_message(win, pal, _tr(loc, "dlg.import.title"),
                             _tr(loc, "dlg.import.no_custom"), loc=loc)
                return "break"
        result["value"] = {
            "files": list(selected),
            "mode": mode_var.get(),
            "custom_section": custom_var.get() if mode_var.get() == "custom"
                              else current_section,
            "include_tags": bool(tags_var.get()),
        }
        win.grab_release()
        win.destroy()
        return "break"

    def cancel(_e=None):
        win.grab_release()
        win.destroy()

    win.bind("<Return>", ok)
    win.bind("<Escape>", cancel)   # Esc — закрыть без применения изменений
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=(12, 0))
    # порядок pack — сначала «Отмена» (крайняя справа), затем «Импортировать»:
    # стандарт Windows [Импортировать] [Отмена]
    ttk.Button(row, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")
    ttk.Button(row, text=_tr(loc, "dlg.import.btn.import"),
               command=ok).pack(side="right", padx=(0, 6))
    win.protocol("WM_DELETE_WINDOW", cancel)
    retheme_dialog(win, pal)      # диалог красится активной темой
    center_dialog(root, win)      # по центру главного окна
    win.lift()                    # v60 UX: диалог поверх и в фокусе сразу,
    win.focus_force()             # чтобы Esc срабатывал без клика мышкой
    win.wait_window(win)
    root.focus_set()              # фокус назад в главное окно после диалога
    return result["value"]


# ---------- E2E-шифрование: мастер-пароль (шаг 4.3) ----------

def _e2e_error_label(frm: tk.Misc, pal: Dict[str, str]) -> ttk.Label:
    """Красная строка ошибок диалога мастер-пароля (цвет из темы:
    banner_red_fg — тёмно-красный во всех трёх темах)."""
    return ttk.Label(frm, text="",
                     foreground=pal.get("banner_red_fg", "#8a1f1f"))


def e2e_setup_dialog(root: tk.Misc, pal: Dict[str, str],
                     loc=None) -> Optional[str]:
    """Модальный ввод мастер-пароля для включения E2E-шифрования (NPPK1).
    Два поля (пароль и подтверждение) со звёздочками, чекбокс показа
    пароля; проверка минимальной длины (e2e.pwd_short) и совпадения полей
    (e2e.pwd_mismatch) — при ошибке диалог остаётся открыт, текст ошибки
    показывается под чекбоксом. Стиль — как в ask_name/ask_confirm:
    Toplevel + transient + grab_set, иконка, Enter — ОК, Esc и крестик —
    отмена, «Отмена» крайняя справа. Возвращает введённый пароль
    или None при отмене."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "e2e.setup_title"))
    win.transient(root)
    win.resizable(False, False)
    win.grab_set()
    try:
        win.iconbitmap(ICON_FILE)   # иконка как у главного окна
    except (tk.TclError, OSError):
        pass
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=_tr(loc, "e2e.setup_desc"), wraplength=380,
              justify="left").pack(anchor="w")
    ttk.Label(frm, text=_tr(loc, "e2e.pwd_lbl")).pack(anchor="w",
                                                      pady=(10, 0))
    pwd1 = ttk.Entry(frm, width=40, show="*")
    pwd1.pack(fill="x", pady=(2, 6))
    ttk.Label(frm, text=_tr(loc, "e2e.pwd_confirm_lbl")).pack(anchor="w")
    pwd2 = ttk.Entry(frm, width=40, show="*")
    pwd2.pack(fill="x", pady=(2, 6))
    show_var = tk.BooleanVar(value=False)
    # tk.Checkbutton красим палитрой явно: retheme_dialog их не трогает
    chk = tk.Checkbutton(frm, text=_tr(loc, "e2e.show_pwd"),
                         variable=show_var,
                         bg=pal["win_bg"], fg=pal["win_fg"],
                         activebackground=pal["win_bg"],
                         activeforeground=pal["win_fg"],
                         selectcolor=pal["entry_bg"])
    chk.pack(anchor="w")

    def toggle_show():
        mode = "" if show_var.get() else "*"
        pwd1.config(show=mode)
        pwd2.config(show=mode)
    show_var.trace_add("write", lambda *_a: toggle_show())

    err = _e2e_error_label(frm, pal)
    err.pack(anchor="w", pady=(4, 0))
    result = {"value": None}

    def ok(_e=None):
        pwd = pwd1.get()
        if len(pwd) < 4:
            err.config(text=_tr(loc, "e2e.pwd_short"))
            return "break"
        if pwd != pwd2.get():
            err.config(text=_tr(loc, "e2e.pwd_mismatch"))
            return "break"
        result["value"] = pwd
        win.grab_release()
        win.destroy()
        return "break"

    def cancel(_e=None):
        win.grab_release()
        win.destroy()

    win.bind("<Return>", ok)
    win.bind("<Escape>", cancel)
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=(10, 0))
    # порядок pack — сначала «Отмена» (крайняя справа), затем «ОК» слева:
    # стандарт Windows [ОК] [Отмена], как в остальных диалогах
    ttk.Button(row, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")
    ttk.Button(row, text=_tr(loc, "dlg.btn.ok"),
               command=ok).pack(side="right", padx=(0, 6))
    win.protocol("WM_DELETE_WINDOW", cancel)
    pwd1.focus_set()
    retheme_dialog(win, pal)
    center_dialog(root, win)
    win.wait_window(win)
    root.focus_set()  # фокус назад в главное окно после диалога
    return result["value"]


def e2e_unlock_dialog(root: tk.Misc, pal: Dict[str, str],
                      invalid: bool = False, loc=None) -> Optional[str]:
    """Модальный ввод мастер-пароля для расшифровки облачных заметок
    (шаг 4.3). invalid=True — под полем показывается предупреждение
    e2e.invalid_pwd (повторный ввод после неверного пароля). Пустой
    ввод не принимается (диалог остаётся открыт). Стиль — как у
    e2e_setup_dialog. Возвращает непустой пароль или None при отмене."""
    win = tk.Toplevel(root)
    win.title(_tr(loc, "e2e.unlock_title"))
    win.transient(root)
    win.resizable(False, False)
    win.grab_set()
    try:
        win.iconbitmap(ICON_FILE)
    except (tk.TclError, OSError):
        pass
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=_tr(loc, "e2e.unlock_desc"), wraplength=380,
              justify="left").pack(anchor="w")
    ttk.Label(frm, text=_tr(loc, "e2e.pwd_lbl")).pack(anchor="w",
                                                      pady=(10, 0))
    pwd1 = ttk.Entry(frm, width=40, show="*")
    pwd1.pack(fill="x", pady=(2, 6))
    show_var = tk.BooleanVar(value=False)
    chk = tk.Checkbutton(frm, text=_tr(loc, "e2e.show_pwd"),
                         variable=show_var,
                         bg=pal["win_bg"], fg=pal["win_fg"],
                         activebackground=pal["win_bg"],
                         activeforeground=pal["win_fg"],
                         selectcolor=pal["entry_bg"])
    chk.pack(anchor="w")

    def toggle_show():
        pwd1.config(show="" if show_var.get() else "*")
    show_var.trace_add("write", lambda *_a: toggle_show())

    err = _e2e_error_label(frm, pal)
    if invalid:
        err.config(text=_tr(loc, "e2e.invalid_pwd"))
    err.pack(anchor="w", pady=(4, 0))
    result = {"value": None}

    def ok(_e=None):
        pwd = pwd1.get()
        if not pwd:
            return "break"  # пустой ввод не принимаем — диалог остаётся
        result["value"] = pwd
        win.grab_release()
        win.destroy()
        return "break"

    def cancel(_e=None):
        win.grab_release()
        win.destroy()

    win.bind("<Return>", ok)
    win.bind("<Escape>", cancel)
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=(10, 0))
    ttk.Button(row, text=_tr(loc, "dlg.btn.cancel"),
               command=cancel).pack(side="right")
    ttk.Button(row, text=_tr(loc, "dlg.btn.ok"),
               command=ok).pack(side="right", padx=(0, 6))
    win.protocol("WM_DELETE_WINDOW", cancel)
    pwd1.focus_set()
    retheme_dialog(win, pal)
    center_dialog(root, win)
    win.wait_window(win)
    root.focus_set()
    return result["value"]