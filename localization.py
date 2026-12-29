# -*- coding: utf-8 -*-
"""Локализация NotesPPK (шаг 1А плана v58, перенос из LauncherPPK core_v18.py).

Модуль переносит проверенную логику локализации LauncherPPK и адаптирует
её под архитектуру NotesPPK:
  • localization.json хранится в DATA_DIR (%LOCALAPPDATA%\\NotesPPK или
    рядом с программой в portable-режиме) — пользователь может редактировать
    языковые файлы без прав администратора;
  • автоопределение языка ОС через GetUserDefaultUILanguage
    (ru -> "ru", остальные -> "en");
  • поддержка до 16 языковых блоков в localization.json (встроенные
    "ru"/"en" + пользовательские);
  • служебный блок "_help" (русская и английская памятки; загрузчик
    игнорирует все ключи верхнего уровня, начинающиеся с "_");
  • автодополнение недостающих встроенных ключей при обновлении программы
    (_merge_missing_builtin_keys) — пользовательские переводы НЕ затираются;
  • резервная копия localization.json.bak и модальный диалог восстановления
    при повреждении JSON (show_recovery_dialog: Toplevel с иконкой ICON_FILE
    и перекраской в активную тему NotesPPK).

Уровень графа зависимостей: L2 — импортирует config.py (L0), storage.py (L1,
только ensure_data_dir) и tkinter (диалог восстановления). Импорт dialogs.py
и note_app_v58.py ЗАПРЕЩЁН: те будут переводиться на tr() этого модуля —
обратный импорт создал бы цикл.

Статус словарей (шаг 1Б, порции 1–2): наряду с заголовком окна, меню
«Опции» и меню системного трея BUILTIN_LOCALIZATIONS содержит переводы
всех модальных диалогов из dialogs.py (ввод имени, подтверждение
удаления, «О программе», сводка обновления, конфликт версий, конфликт
«удаление/правка», первая сверка, подключение Яндекс Диска, мастер
первого запуска), ошибок автозапуска из win_integration.py, а также
строк главного окна из note_app_v58.py (подменю «Опции», заголовки
колонок, кнопки, поле поиска, подсказки, статусные баннеры, нижняя
строка состояния и диалоги разделов/заметок/диска).
"""

import ctypes
import json
import locale
import os
import shutil
import tkinter as tk
from typing import Any, Dict, List, Optional, Tuple

from config import DATA_DIR, ICON_FILE
from storage import ensure_data_dir

# ---------- имена файлов и языки по умолчанию ----------

LOCALIZATION_FILENAME = "localization.json"
LOCALIZATION_BACKUP_FILENAME = "localization.json.bak"

# fallback-цепочка tr(): активный язык -> en -> ru -> сам ключ
DEFAULT_LANGUAGE = "ru"
FALLBACK_LANGUAGE = "en"

# Максимальное количество языковых блоков в localization.json (включая встроенные)
MAX_LANGUAGES = 16

# Лимиты длины переводов (символов): короткие строки (меню, кнопки, заголовки,
# названия языков) и длинные строки (сообщения диалогов и подсказки).
MAX_SHORT_TEXT_LEN = 48
MAX_LONG_TEXT_LEN = 240
# ---------- автоопределение языка ОС ----------

def detect_system_language() -> str:
    """Определяет язык интерфейса по настройкам ОС (перенос из LauncherPPK).

    Сначала пробуется kernel32.GetUserDefaultUILanguage() (основной
    идентификатор русского языка — 0x19; базовый язык — LANGID & 0x3FF).
    При сбое вызова резерв — locale.getlocale(). Если базовый язык ОС
    русский, возвращается "ru", иначе — "en".
    """
    try:
        langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
        return "ru" if (langid & 0x3FF) == 0x19 else "en"
    except Exception:
        pass
    try:
        loc_name = locale.getlocale()[0] or ""
        if loc_name.lower().startswith("ru"):
            return "ru"
    except Exception:
        pass
    return "en"


# ---------- служебная памятка о добавлении своего языка ----------

# Добавляется на верхний уровень localization.json под ключом "_help"
# (массив строк; загрузчик игнорирует ключи верхнего уровня, начинающиеся "_")
LOCALIZATION_HELP: List[str] = [
    "=== Как добавить свой язык в NotesPPK ===",
    "1. Откройте файл localization.json в папке данных NotesPPK",
    "(%LOCALAPPDATA%\\NotesPPK, в portable-режиме — рядом с программой)",
    "и скопируйте любой языковой блок (например, \"en\").",
    "2. Задайте новый уникальный код языка из 2-8 символов: например,",
    "\"de\", \"fr\", \"es\", \"uk\", \"kk\" или \"zh\".",
    "3. Поле \"name\" — отображаемое имя языка в меню «Язык»;",
    "максимум 48 символов.",
    "4. Поле \"strings\" — переводы интерфейса: короткие строки до 48",
    "символов, длинные (hint.*, *.msg) до 240 символов.",
    "5. Всего в localization.json может быть до 16 языков. Ключи,",
    "начинающиеся с \"_\", являются служебными и игнорируются.",
    "6. После изменений перезапустите NotesPPK.",
    "",
    "=== How to add a custom language to NotesPPK ===",
    "1. Open the localization.json file in the NotesPPK data folder",
    "(%LOCALAPPDATA%\\NotesPPK, or next to the program in portable mode)",
    "and copy any language block (for example, \"en\").",
    "2. Set a new unique language code of 2-8 characters, e.g.:",
    "\"de\", \"fr\", \"es\", \"uk\", \"kk\" or \"zh\".",
    "3. The \"name\" field is the language display name in the",
    "Language menu; maximum 48 characters.",
    "4. The \"strings\" field holds UI translations: short texts up to 48",
    "characters, long ones (hint.*, *.msg keys) up to 240 characters.",
    "5. localization.json supports up to 16 languages. Keys starting",
    "with \"_\" are service entries and are ignored.",
    "6. Restart NotesPPK after editing.",
]
# Ключи с длинными значениями под лимитом MAX_LONG_TEXT_LEN
LONG_TEXT_KEYS: Tuple[str, ...] = (
    "loc.restored",
    "dlg.custom_lang.message",
    # Шаг 1Б, порция 1: длинные строки диалогов (dialogs.py)
    "dlg.about.description",
    "dlg.connect.empty_msg",
    "dlg.summary.header",
    "dlg.summary.header_del",
    "dlg.summary.hint",
    "dlg.conflict.text",
    "dlg.conflict.dates",
    "dlg.conflict.hint1",
    "dlg.conflict.hint2",
    "dlg.dconflict.text_here",
    "dlg.dconflict.text_there",
    "dlg.dconflict.hint1_restore",
    "dlg.dconflict.hint2_restore",
    "dlg.dconflict.hint1_keep",
    "dlg.dconflict.hint2_keep",
    "dlg.defer.hint",
    "dlg.no_baseline.text",
    "dlg.no_baseline.hint1",
    "dlg.no_baseline.hint2",
    "dlg.no_baseline.hint3",
    "dlg.connect.instructions",
    "dlg.connect.save_error",
    "dlg.first_run.msg",
    "dlg.first_run.bullet1",
    "dlg.first_run.bullet2",
    # Шаг 1Б, порция 2: длинные статусные баннеры (note_app_v58.py)
    "banner.synced_first",
    "banner.synced_pull",
    "banner.download_empty_local",
    "banner.merge_wait",
    "banner.merge_dialog",
    "banner.merge_conflict",
    "banner.no_token",
    "banner.no_token_push",
    "banner.no_token_pull",
    "banner.conflict_deferred",
    "banner.sync_deferred",
    "banner.token_invalid",
    "banner.offline_blocked",
    "banner.offline_blocked_retry",
    "banner.push_fail",
    "banner.local_save_failed_push",
    "banner.local_save_failed_pull",
    "banner.remote_changed",
    "banner.exit_upload_fail",
    "banner.update_downloaded",
    "banner.update_local_kept",
    "banner.update_local_saved",
    # Шаг 3.1: мульти-облако — выбор и подключение провайдеров
    "cloud.switch_confirm",
    "gdrive.connect_desc",
    # Шаг 3.4b: очистка прежнего облака при переключении и отключении
    "cloud.cleanup_after_switch_msg",
    "cloud.disconnect_msg",
    # Шаг 4.3: E2E-шифрование заметок в облаке (NPPK1)
    "e2e.setup_desc",
    "e2e.unlock_desc",
    "e2e.disable_confirm",
)


def _is_long_text_key(key: str) -> bool:
    """Относится ли ключ к длинным текстам (подсказки, сообщения)."""
    return (
        key.startswith("hint.")
        or key.startswith("msg.")
        or key.endswith(".msg")
        or key in LONG_TEXT_KEYS
    )


def _clamp_translation(key: str, value: str) -> str:
    """Обрезает слишком длинный перевод по лимиту ключа с многоточием «…»."""
    limit = MAX_LONG_TEXT_LEN if _is_long_text_key(key) else MAX_SHORT_TEXT_LEN
    if len(value) > limit:
        return value[: limit - 1].rstrip() + "…"
    return value


def _apply_translation_format(text: str, kwargs: Dict[str, Any]) -> str:
    """Безопасная подстановка параметров в перевод через .format(**kwargs):
    при неверных плейсхолдерах пользовательского перевода возвращается
    исходный текст без форматирования — приложение не падает."""
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return text
# ---------- встроенный эталонный словарь (каркас шага 1А) ----------
# Полный набор ключей всех диалогов и статусов будет добавлен следующим
# шагом; здесь — заголовок окна, меню «Опции» и меню системного трея.

BUILTIN_LOCALIZATIONS: Dict[str, Dict[str, Any]] = {
    "ru": {
        "name": "Русский",
        "strings": {
            # ---- Заголовок окна ----
            "app.title": "NotesPPK",
            # ---- Меню «Опции» (каскады и команды) ----
            "menu.options": "Опции",
            "menu.sync": "Синхронизация",
            "menu.sort": "Сортировка",
            "menu.startup_note": "Заметка на старте",
            "menu.theme": "Тема",
            "menu.windows": "Windows",
            "menu.about": "О программе...",
            # ---- Импорт заметок (v60) ----
            "menu.import": "Импорт заметок…",
            "dlg.import.title": "Импорт заметок",
            "dlg.import.desc": (
                "Выберите файлы Evernote (.enex), .txt или .md для импорта "
                "в NotesPPK."
            ),
            "dlg.import.files_lbl": "Файлы:",
            "dlg.import.btn.files": "Выбрать файлы…",
            "dlg.import.mode_lbl": "Куда импортировать:",
            "dlg.import.mode.current": "В текущий раздел",
            "dlg.import.mode.file_name": "Создать раздел по имени файла",
            "dlg.import.mode.custom": "В текущий выбранный раздел",
            "dlg.import.custom_lbl": "Имя раздела:",
            "dlg.import.chk_tags": "Добавлять теги Evernote в текст заметки",
            "dlg.import.btn.import": "Импортировать",
            "dlg.import.no_files": (
                "Сначала выберите файлы для импорта (.enex, .txt, .md)."
            ),
            "dlg.import.no_custom": (
                "Укажите имя раздела для импорта."
            ),
            "dlg.import.ok": "Импортировано заметок: {count}",
            "dlg.import.nothing": "Заметки не импортированы: файлы пустые или не поддерживаются.",
            "dlg.import.err_title": "Ошибка импорта",
            "dlg.import.err_msg": (
                "Не удалось прочитать файл:\n{path}\n\nОстальные файлы "
                "обрабатываются дальше."
            ),
            # ---- Язык (Шаг 1В плана v58) ----
            "menu.language": "Язык",
            "menu.language_custom": "Пользовательский язык…",
            "dlg.custom_lang.title": "Пользовательский язык",
            "dlg.custom_lang.message": (
                "Смотрите файл localization.json в папке данных NotesPPK "
                "(%LOCALAPPDATA%\\NotesPPK), чтобы добавить свой язык."
            ),
            # ---- Системный трей (win_integration.py) ----
            "tray.open": "Открыть NotesPPK",
            # правка 29.12.2026: активный провайдер через {name} — пункт меню
            # синхронизации не должен упоминать Яндекс Диск при Google Drive
            "tray.sync": "Синхронизировать с {name}",
            "tray.exit": "Выход",
            # ---- Восстановление локализации (перенос из LauncherPPK) ----
            "loc.error.title": "Проблема с локализацией",
            "loc.error.msg": (
                "Файл localization.json повреждён или содержит некорректные "
                "данные.\n\nВосстановить стандартную локализацию "
                "(Русский / English) или выйти?"
            ),
            "loc.restore_long": "Восстановить стандартную локализацию",
            "loc.exit": "Выход",
            "loc.restored": (
                "Стандартная локализация восстановлена. Резервная копия "
                "повреждённого файла: {name}"
            ),
            # ---- Общие кнопки диалогов (Шаг 1Б, dialogs.py) ----
            "dlg.btn.ok": "ОК",
            "dlg.btn.cancel": "Отмена",
            "dlg.btn.delete": "Удалить",
            "dlg.btn.close": "Закрыть",
            "dlg.btn.later": "Позже",
            "dlg.btn.defer": "Отложить (решить позже)",
            # ---- Подтверждение удаления (ask_delete) ----
            "dlg.delete.title": "Удаление",
            # ---- Окно «О программе» (show_about) ----
            "dlg.about.title": "О программе",
            "dlg.about.version": "NotesPPK {version}",
            "dlg.about.release_date": "Дата выпуска: {date}",
            "dlg.about.description": (
                "Десктопный блокнот-каталогизатор с облачной синхронизацией"
            ),
            "dlg.about.author": "Автор: {author}",
            "dlg.about.site": "Сайт: {site}",
            "dlg.about.license": "Лицензия: {license}",
            # ---- Сводка обновления (ask_summary) ----
            # правка 29.12.2026: во всех диалогах сверки/конфликтов имя
            # провайдера передаётся через {name} (активное облако)
            "dlg.summary.title": "Обновление с {name}",
            "dlg.summary.header": (
                "Обновление затронет {n_all} заметок, из них конфликтуют: "
                "{n_conf}."
            ),
            "dlg.summary.header_del": (
                "\nПланируется удалений: {n_del} — в том числе конфликты "
                "«удаление/правка»."
            ),
            "dlg.summary.footer": "\nНеконфликтные заметки обновятся сразу.",
            "dlg.summary.hint": (
                "Оставить локальные — ваши версии перезапишут {name}.\n"
                "Отложить (решить позже) — сейчас ничего не менять; решить\n"
                "позже (Опции → Синхронизация → Синхронизировать сейчас)."
            ),
            "dlg.summary.btn.each": "Посмотреть конфликты по одному",
            "dlg.summary.btn.local": "Оставить локальные (перезаписать {name})",
            # ---- Конфликт версий одной заметки (ask_conflict) ----
            "dlg.conflict.title": "Конфликт версий",
            "dlg.conflict.text": (
                "Заметка «{title}» изменена и на {name}, и локально."
            ),
            "dlg.conflict.dates": (
                "   на {name}:  изменена {remote}\n"
                "   локально:   изменена {local} (ваши правки)"
            ),
            "dlg.conflict.question": "Какую версию оставить?",
            "dlg.conflict.btn.remote": "Взять версию с {name}",
            "dlg.conflict.btn.local": "Оставить вашу (перезаписать {name})",
            "dlg.conflict.hint1": (
                "Взять с {name} — локальный текст заменится; ваша правка "
                "не пропадёт: сохранится в резервных копиях."
            ),
            "dlg.conflict.hint2": (
                "Оставить вашу (перезаписать {name}) — версия на {name} будет "
                "заменена вашей и уйдёт выгрузкой в {name}."
            ),
            # ---- Конфликт «удаление/правка» (ask_delete_conflict) ----
            "dlg.dconflict.title": "Конфликт: заметка и удаление",
            "dlg.dconflict.text_here": (
                "Заметка «{title}» удалена здесь, но на {name} она "
                "изменена."
            ),
            "dlg.dconflict.text_there": (
                "Заметка «{title}» удалена на {name}, но здесь она "
                "изменена."
            ),
            "dlg.dconflict.btn.restore": "Вернуть заметку",
            "dlg.dconflict.btn.keep": "Оставить здесь",
            "dlg.dconflict.hint1_restore": (
                "Вернуть — заметка останется со своей версией с {name}."
            ),
            "dlg.dconflict.hint2_restore": (
                "Удалить — заметка будет удалена и здесь; правка с {name} не "
                "сохранится."
            ),
            "dlg.dconflict.hint1_keep": (
                "Оставить — ваша версия останется и будет выгружена в "
                "{name}."
            ),
            "dlg.dconflict.hint2_keep": (
                "Удалить — заметка исчезнет и с этого компьютера (как на "
                "{name})."
            ),
            "dlg.defer.hint": (
                "Отложить (решить позже) — сейчас ничего не менять; вопрос "
                "повторится при следующей проверке синхронизации."
            ),
            # ---- Первая сверка с облаком (ask_no_baseline) ----
            "dlg.no_baseline.title": "Первая сверка с {name}",
            "dlg.no_baseline.text": (
                "На {name} уже есть заметки, а локальная база ещё ни "
                "разу не сверялась с ним.\n\nКакую версию оставить?"
            ),
            "dlg.no_baseline.hint1": (
                "Скачать с {name} — локальная база будет заменена "
                "облачной (текущая сохранится в .bak)."
            ),
            "dlg.no_baseline.hint2": (
                "Отправить локальные — облачная база на {name} будет "
                "перезаписана вашей локальной."
            ),
            "dlg.no_baseline.hint3": (
                "Отложить — синхронизация будет приостановлена без изменения "
                "данных (повторить: Опции → Синхронизация)."
            ),
            "dlg.no_baseline.btn.download": (
                "Скачать с {name} (заменить локальные)"
            ),
            "dlg.no_baseline.btn.upload": (
                "Отправить локальные (перезаписать {name})"
            ),
            "dlg.no_baseline.btn.defer": "Отложить (не менять данные)",
            # ---- Подключение Яндекс Диска (connect_dialog) ----
            # (слова «Яндекс Диск» здесь оставлены намеренно: диалог
            #  относится непосредственно к провайдеру Яндекс Диска)
            "dlg.connect.title": "Подключение Яндекс Диска",
            "dlg.connect.instructions": (
                "Шаг 1. Нажмите кнопку ниже, авторизуйтесь на Полигоне "
                "Яндекс.Диска и скопируйте OAuth-токен.\n"
                "Шаг 2. Вставьте полученный токен в поле ниже и нажмите "
                "«Подключить»."
            ),
            "dlg.connect.btn.get_token": "Получить токен на Яндекс Диск…",
            "dlg.connect.btn.connect": "Подключить",
            "dlg.connect.empty_title": "Пустой токен",
            "dlg.connect.empty_msg": (
                "Вставьте токен, полученный на Полигоне Яндекс.Диска "
                "(yandex.ru/dev/disk/poligon)."
            ),
            "dlg.connect.error_title": "Ошибка",
            "dlg.connect.save_error": "Не удалось сохранить токен:\n{error}",
            # ---- Мастер первого запуска (first_run_wizard) ----
            # правка 29.12.2026: мастер показывает оба провайдера, поэтому
            # текст нейтральный («в облаке»), без упоминания Яндекс Диска
            "dlg.first_run.title": "Добро пожаловать в NotesPPK",
            "dlg.first_run.msg": (
                "Добро пожаловать в NotesPPK!\n\n"
                "Заметки хранятся локально на вашем компьютере и "
                "автоматически синхронизируются с выбранным облаком "
                "(папка /NotesPPK)."
            ),
            "dlg.first_run.bullet1": (
                "• Если у вас уже есть заметки в облаке, подключите аккаунт — "
                "они загрузятся автоматически."
            ),
            "dlg.first_run.bullet2": (
                "• Если вы запускаете программу впервые, подключение к облаку "
                "создаст базу и разблокирует редактирование."
            ),
            # правка 29.12.2026: подпись нейтральна — провайдер выбирается
            # радиокнопками выше (cloud.yandex / cloud.gdrive)
            "dlg.first_run.btn.connect": "Подключить…",
            # ---- Автозапуск Windows (win_integration.py) ----
            "win.autostart.reg_error": (
                "Не удалось открыть ветку реестра: {error}"
            ),
            "win.autostart.write_error": "Ошибка записи в реестр: {error}",
            # ==== Шаг 1Б, порция 2: главное окно (note_app_v58.py) ====
            # ---- Меню «Синхронизация» (правка 29.12.2026: активное облако
            #      через {name}; «Яндекс Диск» остаётся только в пунктах
            #      подключения/переключения/отключения конкретного провайдера) ----
            "menu.sync.connect": "Подключить {name}…",
            "menu.sync.now": "Синхронизировать сейчас",
            "menu.sync.pull": "Обновить с {name}",
            "menu.sync.disconnect": "Отключить {name}",
            # ---- Подменю «Сортировка» ----
            "menu.sort.alpha": "По алфавиту",
            "menu.sort.mtime": "По дате изменения",
            "menu.sort.alpha_fwd": "По алфавиту (А → Я)",
            "menu.sort.alpha_rev": "По алфавиту (Я → А)",
            "menu.sort.mtime_new": "По дате изменения (свежие сверху)",
            "menu.sort.mtime_old": "По дате изменения (старые сверху)",
            # ---- Подменю «Заметка на старте» ----
            "menu.startup.none": "Без выбора",
            "menu.startup.oldest": "Первая (самая старая по дате)",
            "menu.startup.newest": "Последняя (самая новая по дате)",
            "menu.startup.popular": "Популярная (чаще правили за неделю)",
            # ---- Подменю «Тема» ----
            "menu.theme.standard": "Стандартная Windows",
            "menu.theme.day": "Яркая День",
            "menu.theme.night": "Ночная",
            # ---- Подменю «Windows» ----
            "menu.windows.tray": "Сворачивать и закрывать в трей",
            "menu.windows.remember_pos": "Запоминать положение окна",
            "menu.windows.autostart": "Запускать с Windows",
            "menu.windows.start_minimized": "Запускать свёрнутым",
            # ---- Заголовки колонок и поле поиска ----
            "ui.col.sections": "Разделы",
            "ui.col.notes": "Заметки",
            "ui.search.placeholder": "Поиск…",
            "ui.search.counter": "Заметки · {found} из {total}",
            "ui.search.section_hit": "📁 [Раздел] {name}",
            # ---- Кнопки разделов и заметок ----
            "ui.btn.new_section": "＋ Новый раздел",
            "ui.btn.new_note": "＋ Новая заметка",
            "ui.btn.rename": "✎ Переименовать",
            "ui.btn.delete": "🗑 Удалить",
            # ---- Всплывающая подсказка кнопки синхронизации ----
            "hint.sync_now": "Синхронизировать сейчас",
            # ---- Нижняя строка состояния ----
            "status.ready": "Готово",
            "status.section": "Раздел: {section}",
            "status.note_modified": "{section} → {note}  •  изменено",
            # ---- Верхний статусный баннер (синхронизация) ----
            "banner.synced": "Синхронизировано",
            "banner.synced_ok": "✔ Синхронизировано",
            "banner.synced_first": (
                "✔ Синхронизировано (первая выгрузка выполнена)"
            ),
            "banner.synced_pull": (
                "Синхронизировано (заметки обновлены из облака {name})"
            ),
            "banner.syncing": "Синхронизирую…",
            "banner.pending": "Ожидаю синхронизацию",
            "banner.checking": "Сверяю с {name}…",
            "banner.uploading": "Выгружаю на {name}…",
            "banner.downloading": "Скачиваю с {name}…",
            "banner.download_notes": "Скачиваю заметки с {name}…",
            "banner.download_empty_local": (
                "Локальные заметки отсутствуют — загружаю базу "
                "из облака {name}…"
            ),
            "banner.merge_wait": "Идёт слияние — ожидаю решения",
            "banner.merge_dialog": "Идёт слияние — выгрузка после решения",
            "banner.merge_conflict": "Обе версии изменены — объединяю заметки…",
            "banner.no_new": "В облаке {name} нет новых заметок",
            "banner.no_token": (
                "{name} не подключён — редактирование заблокировано "
                "(Опции → Синхронизация → Подключить {name}…)"
            ),
            "banner.no_token_push": (
                "{name} не подключён — выгружать некуда "
                "(Опции → Синхронизация)"
            ),
            "banner.no_token_pull": (
                "{name} не подключён — обновлять не с чего"
            ),
            "banner.sync_running": "Синхронизация уже идёт — подожду…",
            "banner.conflict_deferred": (
                "Конфликт отложен — синхронизация приостановлена "
                "(Опции → Синхронизация → Синхронизировать сейчас)"
            ),
            "banner.sync_deferred": (
                "Синхронизация отложена — выберите действие "
                "в Опции → Синхронизация → Синхронизировать сейчас"
            ),
            "banner.token_invalid": (
                "Токен недействителен — подключите {name} заново"
            ),
            "banner.offline_blocked": (
                "Офлайн — редактирование заблокировано ({reason})"
            ),
            "banner.offline_blocked_retry": (
                "Офлайн — редактирование заблокировано ({reason}); "
                "связь проверяется автоматически"
            ),
            "banner.push_fail": (
                "Нет связи с {name} — правки сохранены локально, "
                "повторю автоматически ({reason})"
            ),
            "banner.local_save_failed_push": (
                "Не удалось сохранить локально — выгрузка отменена"
            ),
            "banner.local_save_failed_pull": (
                "Не удалось сохранить локально — обновление отменено"
            ),
            "banner.remote_changed": (
                "В облаке {name} есть чужие правки — не затираю их; "
                "конфликт разрешится при следующем запуске"
            ),
            "banner.exit_upload_fail": (
                "Не удалось выгрузить — заметки сохранены локально и "
                "досинхронизируются при следующем запуске"
            ),
            "banner.update_downloaded": (
                "Обновлено из облака {name}: скачано {changed}, удалено "
                "{deleted}; ожидаю выгрузку"
            ),
            "banner.update_local_kept": (
                "Обновлено из облака {name}: локальные версии сохранены; "
                "ожидаю выгрузку"
            ),
            "banner.update_local_saved": (
                "Обновлено из облака {name}: локальные версии сохранены"
            ),
            # ---- Диалоги из note_app_v58.py (разделы, заметки, диск) ----
            "msg.save.title": "Ошибка сохранения",
            "msg.save.msg": "Не удалось сохранить:\n{file}",
            "msg.section.new": "Новый раздел",
            "msg.section.prompt": "Название раздела:",
            "msg.section.rename": "Новое название:",
            "msg.section.exists.msg": "Раздел «{name}» уже существует.",
            "msg.section.similar.title": "Похожий раздел",
            "msg.section.similar_create.msg": (
                "Уже есть раздел «{other}» — на экране он выглядит точно "
                "так же, как «{name}» (названия различаются только "
                "алфавитом: латиница или кириллица).\n\nВсё равно создать "
                "отдельный раздел?"
            ),
            "msg.section.similar_rename.msg": (
                "Есть раздел «{other}», который на экране выглядит как "
                "«{name}» (отличаются только алфавитом). Всё равно "
                "переименовать?"
            ),
            "msg.section.delete_question.msg": (
                "Удалить раздел «{name}» со всеми заметками?"
            ),
            "msg.section.delete_fail.msg": (
                "Раздел не удалён — не записан файл:\n{file}"
            ),
            "msg.note.new": "Новая заметка",
            "msg.note.prompt": "Заголовок заметки:",
            "msg.note.rename": "Новый заголовок:",
            # v60 UX: диалог переименования/переноса заметки в другой раздел
            "dlg.note.rename.title": "Переименовать / переместить заметку",
            "dlg.note.section_lbl": "Раздел:",
            "msg.note.exists.msg": "Заметка «{name}» уже есть.",
            "msg.note.exists_in_section.msg": (
                "Заметка «{name}» уже есть в этом разделе."
            ),
            "msg.note.similar.title": "Похожая заметка",
            "msg.note.similar_create.msg": (
                "В этом разделе уже есть заметка «{other}» — на экране она "
                "выглядит точно так же, как «{name}» (названия различаются "
                "только алфавитом: латиница или кириллица).\n\nВсё равно "
                "создать отдельную заметку?"
            ),
            "msg.note.similar_rename.msg": (
                "Есть заметка «{other}», которая на экране выглядит как "
                "«{name}» (отличаются только алфавитом). Всё равно "
                "переименовать?"
            ),
            "msg.note.delete_question.msg": "Удалить заметку «{name}»?",
            "msg.note.rename_fail.msg": "Переименование не выполнено:\n{file}",
            "msg.note.delete_fail.msg": (
                "Заметка не удалена — не записан файл:\n{file}"
            ),
            "msg.invalid_name.title": "Недопустимое имя",
            "msg.invalid_name.msg": "Имя не может состоять только из пробелов.",
            "msg.duplicate.title": "Есть такое",
            "msg.need_section.title": "Сначала раздел",
            "msg.need_section.msg": "Выберите или создайте раздел.",
            "msg.autostart.title": "Автозапуск",
            "msg.autostart.fallback": (
                "Не удалось записать автозапуск в реестр."
            ),
            # правка 29.12.2026: заголовок диалога ошибки токена — активное
            # облако через {name} (msg.disk.* используется при любом провайдере)
            "msg.disk.title": "{name}",
            "msg.disk.token_expired.msg": (
                "Токен не принят сервером (истёк или отозван).\n"
                "Ввести новый токен сейчас?"
            ),
            "msg.disk.token_ok": "Ввести",
            "msg.disconnect.title": "Отключение {name}",
            "msg.disconnect.msg": (
                "Отключить {name}? Заметки останутся локально, но "
                "редактирование будет заблокировано до повторного "
                "подключения."
            ),
            "msg.disconnect.ok": "Отключить",
            "msg.close_save.title": "Сохранение",
            "msg.close_save.msg": (
                "Не удалось записать notes_data.json — правки этого сеанса "
                "не сохранятся на диске."
            ),
            "msg.btn.create": "Создать",
            "msg.btn.rename": "Переименовать",
            # ---- Облако и синхронизация (шаг 3.1: мульти-облако) ----
            "cloud.yandex": "Яндекс Диск",
            "cloud.gdrive": "Google Drive",
            "cloud.menu_title": "Облако и синхронизация",
            "cloud.current_fmt": "Активное облако: {name}",
            "cloud.switch_to_yandex": "Переключить на Яндекс Диск",
            "cloud.switch_to_gdrive": "Переключить на Google Drive",
            "cloud.switch_title": "Смена облачного хранилища",
            "cloud.switch_confirm": (
                "Переключить синхронизацию на {name}?\n\n"
                "Локальные заметки сохранятся. История синхронизации с "
                "прежним облаком будет сброшена, затем откроется окно "
                "подключения."
            ),
            "cloud.connect_item": "Подключить {name}…",
            "cloud.reconnect_item": "Переподключить {name}…",
            # ---- Очистка прежнего облака (шаг 3.4b; правка 29.12.2026:
            #      финальная формулировка про резервную копию и токен) ----
            "cloud.cleanup_title": "Копия в прежнем облаке ({name})",
            "cloud.cleanup_after_switch_msg": (
                "Новое облако подключено. В прежнем облаке ({name}) "
                "осталась резервная копия. Удалить её с сервера {name} "
                "и забыть токен входа, или оставить копию в облаке "
                "и сохранить токен {name}?"
            ),
            "cloud.disconnect_msg": (
                "Отключить синхронизацию с {name}?\n\n"
                "Удалить также файл заметок из облака?"
            ),
            "cloud.btn_keep": "Оставить в облаке",
            "cloud.btn_delete_remote": "Очистить в облаке",
            "cloud.cleanup_err": (
                "Локальный вход очищен, но удалить файл из {name} не удалось: {err}"
            ),
            # ---- E2E-шифрование в облаке (шаг 4.3) ----
            "e2e.menu_enable": "Включить шифрование облака…",
            "e2e.menu_disable": "Отключить шифрование облака…",
            "e2e.setup_title": "Шифрование заметок в облаке",
            "e2e.setup_desc": (
                "Задайте мастер-пароль для шифрования заметок в облаке "
                "(формат NPPK1). На этом ПК пароль сохранится в защищённом "
                "хранилище Windows. Запомните его — без пароля открыть "
                "заметки на другом устройстве невозможно."
            ),
            "e2e.pwd_lbl": "Мастер-пароль:",
            "e2e.pwd_confirm_lbl": "Подтвердите пароль:",
            "e2e.show_pwd": "Показать пароль",
            "e2e.pwd_short": "Пароль должен содержать минимум 4 символа.",
            "e2e.pwd_mismatch": "Введённые пароли не совпадают.",
            "e2e.unlock_title": "Требуется мастер-пароль",
            "e2e.unlock_desc": (
                "Заметки в облаке зашифрованы. Введите мастер-пароль для "
                "расшифровки:"
            ),
            "e2e.invalid_pwd": "Неверный мастер-пароль. Попробуйте ещё раз.",
            "e2e.disable_title": "Отключение шифрования",
            "e2e.disable_confirm": (
                "Отключить шифрование в облаке?\n\n"
                "Заметки будут выгружены в открытом виде (notes_data.json), "
                "а зашифрованный файл удалён из облака."
            ),
            "e2e.enabled_ok": "Шифрование облака включено.",
            "e2e.disabled_ok": "Шифрование облака отключено.",
            "wizard.choose_cloud": "Выберите облачное хранилище:",
            # ---- Подключение Google Drive (шаг 3.1) ----
            "gdrive.connect_title": "Подключение Google Drive",
            "gdrive.connect_desc": (
                "Заметки будут храниться в скрытой папке приложения на "
                "вашем Google Диске (appDataFolder)."
            ),
            "gdrive.btn_browser": "Войти через Google…",
            "gdrive.waiting_browser": "Ожидание подтверждения в браузере…",
            "gdrive.client_id_lbl": "Google Client ID (Desktop):",
            "gdrive.client_secret_lbl": "Client Secret (если требуется):",
            "gdrive.no_client_id": "Укажите Google Client ID для подключения.",
            "gdrive.auth_ok": "Google Drive успешно подключён.",
            "gdrive.auth_err": "Ошибка авторизации Google: {err}",
        },
    },
    "en": {
        "name": "English",
        "strings": {
            # ---- Window title ----
            "app.title": "NotesPPK",
            # ---- «Options» menu (cascades and commands) ----
            "menu.options": "Options",
            "menu.sync": "Sync",
            "menu.sort": "Sort",
            "menu.startup_note": "Startup note",
            "menu.theme": "Theme",
            "menu.windows": "Windows",
            "menu.about": "About...",
            # ---- Note import (v60) ----
            "menu.import": "Import Notes…",
            "dlg.import.title": "Import Notes",
            "dlg.import.desc": (
                "Select Evernote (.enex), .txt or .md files to import "
                "into NotesPPK."
            ),
            "dlg.import.files_lbl": "Files:",
            "dlg.import.btn.files": "Choose files…",
            "dlg.import.mode_lbl": "Import destination:",
            "dlg.import.mode.current": "Into current section",
            "dlg.import.mode.file_name": "Create section by file name",
            "dlg.import.mode.custom": "Into currently selected section",
            "dlg.import.custom_lbl": "Section name:",
            "dlg.import.chk_tags": "Add Evernote tags to note text",
            "dlg.import.btn.import": "Import",
            "dlg.import.no_files": (
                "Select files to import first (.enex, .txt, .md)."
            ),
            "dlg.import.no_custom": (
                "Enter a section name for the import."
            ),
            "dlg.import.ok": "Notes imported: {count}",
            "dlg.import.nothing": (
                "No notes imported: files are empty or unsupported."
            ),
            "dlg.import.err_title": "Import error",
            "dlg.import.err_msg": (
                "Failed to read the file:\n{path}\n\n"
                "The remaining files will be processed."
            ),
            # ---- Language (Plan v58, Step 1B) ----
            "menu.language": "Language",
            "menu.language_custom": "Custom language…",
            "dlg.custom_lang.title": "Custom language",
            "dlg.custom_lang.message": (
                "See the localization.json file in the NotesPPK data folder "
                "(%LOCALAPPDATA%\\NotesPPK) to add your own language."
            ),
            # ---- System tray (win_integration.py) ----
            "tray.open": "Open NotesPPK",
            # fixed 29.12.2026: active provider via {name}
            "tray.sync": "Sync with {name}",
            "tray.exit": "Exit",
            # ---- Localization recovery (ported from LauncherPPK) ----
            "loc.error.title": "Localization problem",
            "loc.error.msg": (
                "The localization.json file is corrupted or contains "
                "invalid data.\n\nRestore the default localization "
                "(Русский / English) or exit?"
            ),
            "loc.restore_long": "Restore default localization",
            "loc.exit": "Exit",
            "loc.restored": (
                "Default localization restored. Backup of the corrupted "
                "file: {name}"
            ),
            # ---- Common dialog buttons (Step 1B, dialogs.py) ----
            "dlg.btn.ok": "OK",
            "dlg.btn.cancel": "Cancel",
            "dlg.btn.delete": "Delete",
            "dlg.btn.close": "Close",
            "dlg.btn.later": "Later",
            "dlg.btn.defer": "Defer (decide later)",
            # ---- Delete confirmation (ask_delete) ----
            "dlg.delete.title": "Delete",
            # ---- About window (show_about) ----
            "dlg.about.title": "About",
            "dlg.about.version": "NotesPPK {version}",
            "dlg.about.release_date": "Release date: {date}",
            "dlg.about.description": (
                "Desktop note cataloger with cloud sync"
            ),
            "dlg.about.author": "Author: {author}",
            "dlg.about.site": "Website: {site}",
            "dlg.about.license": "License: {license}",
            # ---- Sync update summary (ask_summary) ----
            # fixed 29.12.2026: provider name passed via {name} in all
            # comparison/conflict dialogs
            "dlg.summary.title": "Update from {name}",
            "dlg.summary.header": (
                "The update will affect {n_all} notes, of which {n_conf} "
                "have conflicts."
            ),
            "dlg.summary.header_del": (
                "\nPlanned deletions: {n_del} — including \"delete/edit\" "
                "conflicts."
            ),
            "dlg.summary.footer": "\nNon-conflicting notes update right away.",
            "dlg.summary.hint": (
                "Keep local — your versions will overwrite {name}.\n"
                "Defer (decide later) — change nothing now; decide later\n"
                "(Options → Sync → Sync now)."
            ),
            "dlg.summary.btn.each": "Review conflicts one by one",
            "dlg.summary.btn.local": "Keep local (overwrite {name})",
            # ---- Version conflict of one note (ask_conflict) ----
            "dlg.conflict.title": "Version conflict",
            "dlg.conflict.text": (
                "The note \"{title}\" was changed both on {name} and "
                "locally."
            ),
            "dlg.conflict.dates": (
                "   on {name}:  changed {remote}\n"
                "   locally:   changed {local} (your edits)"
            ),
            "dlg.conflict.question": "Which version should be kept?",
            "dlg.conflict.btn.remote": "Take the version from {name}",
            "dlg.conflict.btn.local": "Keep yours (overwrite {name})",
            "dlg.conflict.hint1": (
                "Take from {name} — the local text will be replaced; "
                "your edit will not be lost: it is kept in backups."
            ),
            "dlg.conflict.hint2": (
                "Keep yours (overwrite {name}) — the version on "
                "{name} will be replaced by yours and uploaded on the "
                "next sync."
            ),
            # ---- "Delete/edit" conflict (ask_delete_conflict) ----
            "dlg.dconflict.title": "Conflict: note and deletion",
            "dlg.dconflict.text_here": (
                "The note \"{title}\" was deleted here, but it was changed "
                "on {name}."
            ),
            "dlg.dconflict.text_there": (
                "The note \"{title}\" was deleted on {name}, but it "
                "was changed here."
            ),
            "dlg.dconflict.btn.restore": "Restore the note",
            "dlg.dconflict.btn.keep": "Keep here",
            "dlg.dconflict.hint1_restore": (
                "Restore — the note will keep its version from {name}."
            ),
            "dlg.dconflict.hint2_restore": (
                "Delete — the note will also be deleted here; the {name} "
                "edit will not be saved."
            ),
            "dlg.dconflict.hint1_keep": (
                "Keep — your version will remain and be uploaded to "
                "{name}."
            ),
            "dlg.dconflict.hint2_keep": (
                "Delete — the note will disappear from this computer too "
                "(as on {name})."
            ),
            "dlg.defer.hint": (
                "Defer (decide later) — change nothing now; the question will "
                "appear again at the next sync check."
            ),
            # ---- First comparison with the cloud (ask_no_baseline) ----
            "dlg.no_baseline.title": "First comparison with {name}",
            "dlg.no_baseline.text": (
                "{name} already has notes, but the local database has "
                "never been compared with it.\n\nWhich version should be kept?"
            ),
            "dlg.no_baseline.hint1": (
                "Download from {name} — the local database will be "
                "replaced by the cloud one (the current one is saved to .bak)."
            ),
            "dlg.no_baseline.hint2": (
                "Send local — the cloud database on {name} will be "
                "overwritten by your local one."
            ),
            "dlg.no_baseline.hint3": (
                "Defer — sync will be paused without changing any data "
                "(retry: Options → Sync)."
            ),
            "dlg.no_baseline.btn.download": (
                "Download from {name} (replace local)"
            ),
            "dlg.no_baseline.btn.upload": (
                "Send local (overwrite {name})"
            ),
            "dlg.no_baseline.btn.defer": "Defer (don't change data)",
            # ---- Yandex.Disk connection (connect_dialog) ----
            # (the words "Yandex.Disk" stay here on purpose: this dialog
            #  belongs to the Yandex Disk provider itself)
            "dlg.connect.title": "Connect Yandex.Disk",
            "dlg.connect.instructions": (
                "Step 1. Click the button below, sign in at the Yandex.Disk "
                "Polygon and copy the OAuth token.\n"
                "Step 2. Paste the token into the field below and click "
                "\"Connect\"."
            ),
            "dlg.connect.btn.get_token": "Get token on Yandex.Disk…",
            "dlg.connect.btn.connect": "Connect",
            "dlg.connect.empty_title": "Empty token",
            "dlg.connect.empty_msg": (
                "Paste the token obtained at the Yandex.Disk Polygon "
                "(yandex.ru/dev/disk/poligon)."
            ),
            "dlg.connect.error_title": "Error",
            "dlg.connect.save_error": "Failed to save the token:\n{error}",
            # ---- First-run wizard (first_run_wizard) ----
            # fixed 29.12.2026: neutral wording — the wizard offers both
            # providers, no Yandex.Disk hardcode
            "dlg.first_run.title": "Welcome to NotesPPK",
            "dlg.first_run.msg": (
                "Welcome to NotesPPK!\n\n"
                "Notes are stored locally on your computer and automatically "
                "synced with your chosen cloud (the /NotesPPK folder)."
            ),
            "dlg.first_run.bullet1": (
                "• If you already have notes in the cloud, connect your "
                "account — they will be downloaded automatically."
            ),
            "dlg.first_run.bullet2": (
                "• If you run the program for the first time, connecting to "
                "the cloud will create the database and unlock editing."
            ),
            "dlg.first_run.btn.connect": "Connect…",
            # ---- Windows autostart (win_integration.py) ----
            "win.autostart.reg_error": "Failed to open the registry key: {error}",
            "win.autostart.write_error": "Registry write error: {error}",
            # ==== Step 1B, portion 2: main window (note_app_v58.py) ====
            # ---- "Sync" submenu ----
            # fixed 29.12.2026: active cloud via {name}; "Yandex Disk" stays
            # only in connect/switch/disconnect items for a concrete provider
            "menu.sync.connect": "Connect {name}…",
            "menu.sync.now": "Sync now",
            "menu.sync.pull": "Refresh from {name}",
            "menu.sync.disconnect": "Disconnect {name}",
            # ---- "Sort" submenu ----
            "menu.sort.alpha": "By name",
            "menu.sort.mtime": "By modified date",
            "menu.sort.alpha_fwd": "By name (A → Z)",
            "menu.sort.alpha_rev": "By name (Z → A)",
            "menu.sort.mtime_new": "By modified date (newest first)",
            "menu.sort.mtime_old": "By modified date (oldest first)",
            # ---- "Startup note" submenu ----
            "menu.startup.none": "No selection",
            "menu.startup.oldest": "First (oldest by date)",
            "menu.startup.newest": "Last (newest by date)",
            "menu.startup.popular": "Popular (edited most in a week)",
            # ---- "Theme" submenu ----
            "menu.theme.standard": "Standard Windows",
            "menu.theme.day": "Bright Day",
            "menu.theme.night": "Night",
            # ---- "Windows" submenu ----
            "menu.windows.tray": "Minimize and close to tray",
            "menu.windows.remember_pos": "Remember window position",
            "menu.windows.autostart": "Start with Windows",
            "menu.windows.start_minimized": "Start minimized",
            # ---- Column headers and search field ----
            "ui.col.sections": "Sections",
            "ui.col.notes": "Notes",
            "ui.search.placeholder": "Search…",
            "ui.search.counter": "Notes · {found} of {total}",
            "ui.search.section_hit": "📁 [Section] {name}",
            # ---- Section and note buttons ----
            "ui.btn.new_section": "＋ New section",
            "ui.btn.new_note": "＋ New note",
            "ui.btn.rename": "✎ Rename",
            "ui.btn.delete": "🗑 Delete",
            # ---- Sync button tooltip ----
            "hint.sync_now": "Sync now",
            # ---- Bottom status bar ----
            "status.ready": "Ready",
            "status.section": "Section: {section}",
            "status.note_modified": "{section} → {note}  •  modified",
            # ---- Top status banner (sync) ----
            "banner.synced": "Synced",
            "banner.synced_ok": "✔ Synced",
            "banner.synced_first": "✔ Synced (first upload completed)",
            "banner.synced_pull": "Synced (notes updated from cloud {name})",
            "banner.syncing": "Syncing…",
            "banner.pending": "Waiting for sync",
            "banner.checking": "Comparing with {name}…",
            "banner.uploading": "Uploading to {name}…",
            "banner.downloading": "Downloading from {name}…",
            "banner.download_notes": "Downloading notes from {name}…",
            "banner.download_empty_local": (
                "Local notes are missing — loading the database from "
                "cloud {name}…"
            ),
            "banner.merge_wait": "Merge in progress — waiting for a decision",
            "banner.merge_dialog": "Merge in progress — upload after the decision",
            "banner.merge_conflict": "Both versions changed — merging notes…",
            "banner.no_new": "No new notes in cloud {name}",
            "banner.no_token": (
                "{name} is not connected — editing is blocked "
                "(Options → Sync → Connect {name}…)"
            ),
            "banner.no_token_push": (
                "{name} is not connected — nothing to upload to "
                "(Options → Sync)"
            ),
            "banner.no_token_pull": (
                "{name} is not connected — nothing to refresh from"
            ),
            "banner.sync_running": "Sync already running — please wait…",
            "banner.conflict_deferred": (
                "Conflict deferred — sync paused "
                "(Options → Sync → Sync now)"
            ),
            "banner.sync_deferred": (
                "Sync deferred — choose an action in "
                "Options → Sync → Sync now"
            ),
            "banner.token_invalid": (
                "Token is invalid — reconnect {name}"
            ),
            "banner.offline_blocked": (
                "Offline — editing is blocked ({reason})"
            ),
            "banner.offline_blocked_retry": (
                "Offline — editing is blocked ({reason}); connectivity is "
                "rechecked automatically"
            ),
            "banner.push_fail": (
                "No connection to {name} — edits are saved locally, I "
                "will retry automatically ({reason})"
            ),
            "banner.local_save_failed_push": (
                "Failed to save locally — upload canceled"
            ),
            "banner.local_save_failed_pull": (
                "Failed to save locally — update canceled"
            ),
            "banner.remote_changed": (
                "Cloud {name} has other people's edits — not overwriting "
                "them; the conflict will be resolved on the next launch"
            ),
            "banner.exit_upload_fail": (
                "Upload failed — notes are saved locally and will sync at "
                "the next launch"
            ),
            "banner.update_downloaded": (
                "Updated from cloud {name}: downloaded {changed}, deleted "
                "{deleted}; waiting for upload"
            ),
            "banner.update_local_kept": (
                "Updated from cloud {name}: local versions kept; waiting "
                "for upload"
            ),
            "banner.update_local_saved": (
                "Updated from cloud {name}: local versions kept"
            ),
            # ---- Dialogs from note_app_v58.py (sections, notes, disk) ----
            "msg.save.title": "Save error",
            "msg.save.msg": "Failed to save:\n{file}",
            "msg.section.new": "New section",
            "msg.section.prompt": "Section name:",
            "msg.section.rename": "New name:",
            "msg.section.exists.msg": "The section \"{name}\" already exists.",
            "msg.section.similar.title": "Similar section",
            "msg.section.similar_create.msg": (
                "There is already a section \"{other}\" — on screen it "
                "looks exactly the same as \"{name}\" (the names differ "
                "only in alphabet: Latin or Cyrillic).\n\nCreate a "
                "separate section anyway?"
            ),
            "msg.section.similar_rename.msg": (
                "There is a section \"{other}\" that looks like \"{name}\" "
                "on screen (they differ only in alphabet). Rename anyway?"
            ),
            "msg.section.delete_question.msg": (
                "Delete the section \"{name}\" with all its notes?"
            ),
            "msg.section.delete_fail.msg": (
                "Section not deleted — file not written:\n{file}"
            ),
            "msg.note.new": "New note",
            "msg.note.prompt": "Note title:",
            "msg.note.rename": "New title:",
            # v60 UX: rename/move-note dialog
            "dlg.note.rename.title": "Rename / Move Note",
            "dlg.note.section_lbl": "Section:",
            "msg.note.exists.msg": "The note \"{name}\" already exists.",
            "msg.note.exists_in_section.msg": (
                "The note \"{name}\" already exists in this section."
            ),
            "msg.note.similar.title": "Similar note",
            "msg.note.similar_create.msg": (
                "This section already has a note \"{other}\" — on screen "
                "it looks exactly the same as \"{name}\" (the names differ "
                "only in alphabet: Latin or Cyrillic).\n\nCreate a "
                "separate note anyway?"
            ),
            "msg.note.similar_rename.msg": (
                "There is a note \"{other}\" that looks like \"{name}\" on "
                "screen (they differ only in alphabet). Rename anyway?"
            ),
            "msg.note.delete_question.msg": "Delete the note \"{name}\"?",
            "msg.note.rename_fail.msg": "Rename not performed:\n{file}",
            "msg.note.delete_fail.msg": (
                "Note not deleted — file not written:\n{file}"
            ),
            "msg.invalid_name.title": "Invalid name",
            "msg.invalid_name.msg": "The name cannot consist of spaces only.",
            "msg.duplicate.title": "Already exists",
            "msg.need_section.title": "Section first",
            "msg.need_section.msg": "Select or create a section.",
            "msg.autostart.title": "Autostart",
            "msg.autostart.fallback": (
                "Failed to write autostart to the registry."
            ),
            # fixed 29.12.2026: token-error dialog title — active cloud via
            # {name} (msg.disk.* is used for any provider)
            "msg.disk.title": "{name}",
            "msg.disk.token_expired.msg": (
                "The token was rejected by the server (expired or "
                "revoked).\nEnter a new token now?"
            ),
            "msg.disk.token_ok": "Enter",
            "msg.disconnect.title": "Disconnect {name}",
            "msg.disconnect.msg": (
                "Disconnect {name}? Notes will remain local, but "
                "editing will be blocked until you reconnect."
            ),
            "msg.disconnect.ok": "Disconnect",
            "msg.close_save.title": "Save",
            "msg.close_save.msg": (
                "Failed to write notes_data.json — edits from this "
                "session will not be saved to disk."
            ),
            "msg.btn.create": "Create",
            "msg.btn.rename": "Rename",
            # ---- Cloud & sync (step 3.1: multi-cloud) ----
            "cloud.yandex": "Yandex Disk",
            "cloud.gdrive": "Google Drive",
            "cloud.menu_title": "Cloud & Sync",
            "cloud.current_fmt": "Active cloud: {name}",
            "cloud.switch_to_yandex": "Switch to Yandex Disk",
            "cloud.switch_to_gdrive": "Switch to Google Drive",
            "cloud.switch_title": "Switch Cloud Storage",
            "cloud.switch_confirm": (
                "Switch sync to {name}?\n\n"
                "Local notes will be kept. Sync state for the previous "
                "cloud will be reset, then the connection dialog will "
                "open."
            ),
            "cloud.connect_item": "Connect {name}…",
            "cloud.reconnect_item": "Reconnect {name}…",
            # ---- Previous cloud cleanup (step 3.4b; fixed 29.12.2026:
            #      final wording about the backup copy and token) ----
            "cloud.cleanup_title": "Backup in Previous Cloud ({name})",
            "cloud.cleanup_after_switch_msg": (
                "New cloud connected. A backup remains in your previous "
                "cloud ({name}). Remove it from {name} server and forget "
                "sign-in token, or keep the copy in the cloud and save "
                "{name} token?"
            ),
            "cloud.disconnect_msg": (
                "Disconnect sync from {name}?\n\n"
                "Also delete the notes file from the cloud?"
            ),
            "cloud.btn_keep": "Keep in Cloud",
            "cloud.btn_delete_remote": "Clear in Cloud",
            "cloud.cleanup_err": (
                "Local login cleared, but failed to delete file from {name}: {err}"
            ),
            # ---- Cloud encryption (step 4.3) ----
            "e2e.menu_enable": "Enable Cloud Encryption…",
            "e2e.menu_disable": "Disable Cloud Encryption…",
            "e2e.setup_title": "Cloud Notes Encryption",
            "e2e.setup_desc": (
                "Set a master password to encrypt notes in the cloud "
                "(NPPK1 format). On this PC it is stored in Windows "
                "protected storage. Remember it — notes cannot be "
                "decrypted on another device without it."
            ),
            "e2e.pwd_lbl": "Master password:",
            "e2e.pwd_confirm_lbl": "Confirm password:",
            "e2e.show_pwd": "Show password",
            "e2e.pwd_short": "Password must be at least 4 characters.",
            "e2e.pwd_mismatch": "Passwords do not match.",
            "e2e.unlock_title": "Master Password Required",
            "e2e.unlock_desc": (
                "Cloud notes are encrypted. Enter the master password "
                "to decrypt:"
            ),
            "e2e.invalid_pwd": "Incorrect master password. Please try again.",
            "e2e.disable_title": "Disable Encryption",
            "e2e.disable_confirm": (
                "Disable cloud encryption?\n\n"
                "Notes will be uploaded unencrypted (notes_data.json), "
                "and the encrypted file will be deleted from the cloud."
            ),
            "e2e.enabled_ok": "Cloud encryption enabled.",
            "e2e.disabled_ok": "Cloud encryption disabled.",
            "wizard.choose_cloud": "Choose cloud storage:",
            # ---- Google Drive connection (step 3.1) ----
            "gdrive.connect_title": "Connect Google Drive",
            "gdrive.connect_desc": (
                "Notes will be stored in a hidden app folder on your "
                "Google Drive (appDataFolder)."
            ),
            "gdrive.btn_browser": "Sign in with Google…",
            "gdrive.waiting_browser": "Waiting for browser authorization…",
            "gdrive.client_id_lbl": "Google Client ID (Desktop):",
            "gdrive.client_secret_lbl": "Client Secret (if required):",
            "gdrive.no_client_id": "Enter Google Client ID to connect.",
            "gdrive.auth_ok": "Google Drive connected successfully.",
            "gdrive.auth_err": "Google authorization error: {err}",
        },
    },
}


# ---------- пути и запись файла локализации ----------

def get_localization_path() -> str:
    """Полный путь к localization.json в DATA_DIR (v58, шаг 1А: адаптация
    под NotesPPK — %LOCALAPPDATA%\\NotesPPK или рядом с программой в
    portable-режиме; в LauncherPPK файл лежал рядом с exe)."""
    return os.path.join(DATA_DIR, LOCALIZATION_FILENAME)


def get_localization_backup_path() -> str:
    """Полный путь к резервной копии localization.json.bak в DATA_DIR."""
    return os.path.join(DATA_DIR, LOCALIZATION_BACKUP_FILENAME)
def build_default_localization_payload() -> Dict[str, Any]:
    """Формирует эталонное содержимое localization.json из
    BUILTIN_LOCALIZATIONS + служебный ключ "_help"."""
    payload: Dict[str, Any] = {"_help": list(LOCALIZATION_HELP)}
    for code, block in BUILTIN_LOCALIZATIONS.items():
        payload[code] = {
            "name": block["name"],
            "strings": dict(block["strings"]),
        }
    return payload


def _write_default_localization(path: str) -> None:
    """Атомарно записывает эталонный localization.json из
    BUILTIN_LOCALIZATIONS (каталог DATA_DIR создаётся заранее)."""
    ensure_data_dir()  # v58: DATA_DIR может не существовать при первом запуске
    tmp_path = f"{path}.{os.getpid()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(build_default_localization_payload(), f,
                  ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)  # атомарная замена целевого файла


def restore_default_localization(path: Optional[str] = None) -> Tuple[bool, str]:
    """Восстанавливает стандартную локализацию из BUILTIN_LOCALIZATIONS.

    Повреждённый (или любой текущий) localization.json сохраняется в
    резервную копию localization.json.bak (старый .bak перезаписывается),
    после чего записывается чистый эталонный файл.

    Возвращает (True, имя_резервной_копии) при успехе либо
    (False, текст_ошибки) при сбое записи.
    """
    loc_path = path or get_localization_path()
    backup_name = LOCALIZATION_BACKUP_FILENAME
    try:
        ensure_data_dir()
        if os.path.isfile(loc_path) and os.path.getsize(loc_path) > 0:
            # резервная копия — рядом с восстанавливаемым файлом
            # (copy2 перезаписывает существующий .bak)
            backup_path = os.path.join(
                os.path.dirname(os.path.abspath(loc_path)), backup_name)
            shutil.copy2(loc_path, backup_path)
        _write_default_localization(loc_path)
        return True, backup_name
    except OSError as exc:
        return False, f"Не удалось восстановить localization.json:\n{exc}"
    except Exception as exc:
        return False, f"Ошибка восстановления локализации:\n{exc}"
# ---------- менеджер локализации ----------

class LocalizationManager:
    """Менеджер локализации NotesPPK (перенос LocalizationManager из
    LauncherPPK core_v18.py).

    Загружает localization.json из DATA_DIR. Если файла нет — автоматически
    создаёт его из BUILTIN_LOCALIZATIONS. Если файл повреждён (ошибка JSON,
    неверная корневая структура, отсутствуют оба базовых словаря ru/en или
    нет ни одного валидного языкового блока) — свойство load_error содержит
    описание ошибки, приложение не падает: в память загружается встроенный
    эталонный словарь как резерв.

    Поддерживает пользовательские языковые блоки вида
    {"name": "...", "strings": {...}} — не более MAX_LANGUAGES языков.
    Слишком длинные переводы автоматически обрезаются по лимитам
    MAX_SHORT_TEXT_LEN / MAX_LONG_TEXT_LEN с многоточием «…»."""

    def __init__(self) -> None:
        self.languages: Dict[str, Dict[str, str]] = {}
        self.language_names: Dict[str, str] = {}
        self.current: str = DEFAULT_LANGUAGE
        self.load_error: Optional[str] = None
        self.file_created: bool = False

    def load(self, path: Optional[str] = None) -> Optional[str]:
        """Загружает localization.json; при успехе возвращает None, иначе —
        текст ошибки загрузки (без исключения; в память загружается
        встроенный эталонный словарь)."""
        self.load_error = None
        self.file_created = False
        loc_path = path or get_localization_path()

        if not os.path.isfile(loc_path):
            # Файл отсутствует — создаём эталонный localization.json
            try:
                _write_default_localization(loc_path)
                self.file_created = True
            except OSError:
                pass  # Записать файл не удалось — работаем на встроенном словаре
            self._apply_builtin_to_memory()
            self.current = detect_system_language()
            return None

        try:
            with open(loc_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as exc:
            return self._fail(
                f"некорректный синтаксис JSON (строка {exc.lineno}, "
                f"позиция {exc.colno})"
            )
        except UnicodeDecodeError:
            return self._fail("неверная кодировка (ожидался UTF-8)")
        except OSError as exc:
            return self._fail(f"не удалось прочитать файл:\n{exc}")
        if not isinstance(data, dict):
            return self._fail("корневой элемент JSON не является объектом")

        languages, names = self._parse_language_blocks(data)
        if not languages:
            return self._fail("в файле нет ни одного валидного языка")
        if (DEFAULT_LANGUAGE not in languages
                and FALLBACK_LANGUAGE not in languages):
            return self._fail("в файле отсутствуют оба базовых словаря (ru и en)")

        # Автодополнение недостающих встроенных ключей — защита интерфейса
        # от «сырых» ключей tr() при устаревшем localization.json
        self._merge_missing_builtin_keys(languages)

        self.languages = languages
        self.language_names = names
        self.set_language(self.current)
        return None

    @staticmethod
    def _merge_missing_builtin_keys(languages: Dict[str, Dict[str, str]]) -> None:
        """Дополняет языковые блоки, загруженные из файла, недостающими
        встроенными ключами (с обрезкой по лимитам длины). Существующие
        значения пользователя НИКОГДА не перезаписываются."""
        for code, builtin_block in BUILTIN_LOCALIZATIONS.items():
            strings = languages.get(code)
            if strings is None:
                continue
            for key, value in builtin_block["strings"].items():
                if key not in strings:
                    strings[key] = _clamp_translation(key, value)

    def _fail(self, reason: str) -> str:
        """Фиксирует ошибку загрузки и подгружает встроенный словарь."""
        self.load_error = reason
        self._apply_builtin_to_memory()
        self.set_language(self.current)
        return reason

    def _apply_builtin_to_memory(self) -> None:
        """Загружает BUILTIN_LOCALIZATIONS в память (резерв при ошибке файла)."""
        languages: Dict[str, Dict[str, str]] = {}
        names: Dict[str, str] = {}
        for code, block in BUILTIN_LOCALIZATIONS.items():
            languages[code] = {
                key: _clamp_translation(key, value)
                for key, value in block["strings"].items()
            }
            names[code] = block["name"]
        self.languages = languages
        self.language_names = names
    @staticmethod
    def _parse_language_blocks(
        data: Dict[str, Any],
    ) -> Tuple[Dict[str, Dict[str, str]], Dict[str, str]]:
        """Извлекает валидные языковые блоки {"name": "...", "strings": {...}}
        (не более MAX_LANGUAGES). Служебные ключи верхнего уровня (начинаются
        с "_", например "_help") не считаются языками."""
        languages: Dict[str, Dict[str, str]] = {}
        names: Dict[str, str] = {}
        for code, block in data.items():
            if len(languages) >= MAX_LANGUAGES:
                break
            if not isinstance(code, str) or not (2 <= len(code) <= 8):
                continue
            if code.startswith("_"):
                continue
            if not isinstance(block, dict):
                continue
            raw_strings = block.get("strings")
            if not isinstance(raw_strings, dict) or not raw_strings:
                continue
            strings: Dict[str, str] = {}
            for key, value in raw_strings.items():
                if not isinstance(key, str) or not key or not isinstance(value, str):
                    continue
                strings[key] = _clamp_translation(key, value)
            if not strings:
                continue
            languages[code] = strings
            raw_name = block.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                names[code] = raw_name.strip()[:MAX_SHORT_TEXT_LEN]
            else:
                names[code] = code
        return languages, names

    def set_language(self, code: str) -> str:
        """Устанавливает активный язык; при неизвестном коде выполняется
        fallback: en -> ru -> первый доступный язык. Возвращает код
        фактически установленного языка."""
        if isinstance(code, str) and code in self.languages:
            self.current = code
        elif FALLBACK_LANGUAGE in self.languages:
            self.current = FALLBACK_LANGUAGE
        elif DEFAULT_LANGUAGE in self.languages:
            self.current = DEFAULT_LANGUAGE
        elif self.languages:
            self.current = next(iter(self.languages))
        else:
            self.current = DEFAULT_LANGUAGE
        return self.current

    def get_language_name(self, code: str) -> str:
        """Отображаемое название языка (например, «Русский»)."""
        return self.language_names.get(code, code)

    def available_languages(self) -> List[str]:
        """Коды доступных языков в порядке загрузки."""
        return list(self.languages.keys())

    def tr(self, key: str, **kwargs: Any) -> str:
        """Переводит ключ: активный язык -> en -> ru -> сам ключ. При
        передаче kwargs — безопасная подстановка через .format()."""
        for lang in (self.current, FALLBACK_LANGUAGE, DEFAULT_LANGUAGE):
            strings = self.languages.get(lang)
            if not strings:
                continue
            text = strings.get(key)
            if isinstance(text, str):
                return _apply_translation_format(text, kwargs)
        return key
# ---------- модальный диалог восстановления локализации ----------

def show_recovery_dialog(root: tk.Misc, pal: Dict[str, str]) -> bool:
    """Темизированный диалог повреждённого localization.json (перенос
    _show_localization_recovery_dialog из LauncherPPK main_v18.py).

    Показывается при старте, если LocalizationManager.load() вернул ошибку.
    Тексты берутся из встроенного эталонного словаря ru, поэтому диалог
    корректен даже при полностью повреждённом localization.json.
    Иконка — ICON_FILE главного окна; перекраска — в активную тему (pal).

    Возвращает True — «Восстановить стандартную локализацию»,
    False — «Выход» (крестик и Esc эквивалентны выходу).
    """
    texts = BUILTIN_LOCALIZATIONS[DEFAULT_LANGUAGE]["strings"]
    result = {"restore": False}

    win = tk.Toplevel(root)
    win.withdraw()
    win.title(texts["loc.error.title"])
    win.resizable(False, False)
    win.transient(root)
    try:
        win.iconbitmap(ICON_FILE)   # иконка как у главного окна
    except (tk.TclError, OSError):
        pass

    tk.Label(win, text=texts["loc.error.msg"], font=("Segoe UI", 9),
             justify="left", wraplength=340, anchor="w").pack(
        fill="x", padx=16, pady=(14, 4))

    btn_bar = tk.Frame(win)
    btn_bar.pack(fill="x", padx=16, pady=(8, 14))

    def on_exit(_e=None) -> str:
        result["restore"] = False
        try:
            win.grab_release()
        except Exception:
            pass
        win.destroy()
        return "break"

    def on_restore(_e=None) -> str:
        result["restore"] = True
        try:
            win.grab_release()
        except Exception:
            pass
        win.destroy()
        return "break"

    # Порядок кнопок (правило .clinerules): при side="right" первым
    # упакованным встаёт крайним справа — сначала «Выход», затем
    # акцентная кнопка восстановления слева от неё
    tk.Button(btn_bar, text=texts["loc.exit"], width=11,
              command=on_exit).pack(side="right")
    tk.Button(btn_bar, text=texts["loc.restore_long"],
              font=("Segoe UI", 9, "bold"),
              command=on_restore).pack(side="right", padx=(0, 8))

    win.bind("<Escape>", on_exit)
    win.protocol("WM_DELETE_WINDOW", on_exit)

    # Перекраска в активную тему NotesPPK (собственная реализация:
    # dialogs.py импортировать нельзя — появится цикл при переводе
    # диалогов на tr() этого модуля)
    def _paint(w: tk.Misc) -> None:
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
        try:
            children = w.winfo_children()
        except tk.TclError:
            children = []
        for c in children:
            _paint(c)

    win.update_idletasks()
    _paint(win)
    w = win.winfo_reqwidth()
    h = win.winfo_reqheight()
    x = root.winfo_x() + max(0, (root.winfo_width() - w) // 2)
    y = root.winfo_y() + max(0, (root.winfo_height() - h) // 2)
    win.geometry(f"+{x}+{y}")
    win.grab_set()
    win.focus_set()
    root.wait_window(win)
    root.focus_set()
    return result["restore"]