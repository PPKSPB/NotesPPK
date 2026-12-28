# ARCHITECTURE.md — Архитектура проекта NotesPPK (актуально на v59)

Краткая карта модулей, слоёв зависимостей и контрактов данных. Используется ИИ-агентами и супервизором для быстрой навигации по коду.

## 1. Слои и граф зависимостей

Проект состоит из **9 модулей** на Python 3.8+ (строго стандартная библиотека + Tkinter).
Правило зависимостей: **строго сверху вниз (`UI → L2 → L1 → L0`)**. Нижние уровни не импортируют верхние; циклические импорты запрещены.

```text
[UI] note_app_v60.py (Точка входа, главное окно, редактор, поиск, очередь событий)
  ├── [UI] dialogs.py (Модальные диалоги на Toplevel, перекраска, горячие клавиши)
  ├── [L1] win_integration.py (Системный трей, Single Instance, автозапуск, мониторы)
  └── [L2] localization.py (LocalizationManager, ru/en + пользовательские языки)
        └── [L1/L2] sync.py (CloudProvider, YandexDiskProvider, GoogleDriveProvider, слияние)
              ├── [L2] gdrive_oauth.py (OAuth 2.0 PKCE S256, локальный HTTP-сервер 127.0.0.1)
              ├── [L2] e2e_crypto.py (Шифрование NPPK1, PBKDF2-HMAC-SHA256 + CTR + MAC)
              ├── [L2] importer.py (Опционально, v60: импорт Evernote .enex и .txt/.md)
              └── [L1] storage.py (Файлы, атомарная запись, бэкапы, DPAPI, миграция)
                    └── [L0] config.py (Пути, константы, таймеры, темы THEMES)
```

---

## 2. Назначение модулей

*   **`config.py` (Уровень L0):** импортирует только `os`, `sys`. Содержит `APP_VERSION`, пути (`BASE_DIR`, `DATA_DIR`, `IS_PORTABLE`), хелперы PyInstaller (`get_base_dir()`, `get_resource_dir()`), настройки облаков, размеры окна, таймеры (`IDLE_PUSH_MS`, `IMMEDIATE_PUSH_MS`, `REQUEST_TIMEOUT`) и словарь тем `THEMES`.
*   **`storage.py` (Уровень L1):** вся работа с диском и JSON. Атомарная запись (`.tmp` с PID + `fsync` + `os.replace`), кольцо бэкапов (`.bak` → `.bak3`), суточные снимки `snapshots/`, шифрование секретов через Windows DPAPI (`dpapi_protect` / `dpapi_unprotect`, префикс `DPAPI1:`). *Запрещён импорт `tkinter` и `urllib`.*
*   **`sync.py` (Уровень L1/L2):** абстрактный `CloudProvider` (`get_meta`, `download`, `upload`, `delete`), реализации `YandexDiskProvider` и `GoogleDriveProvider`, трёхстороннее слияние (`plan_merge`, `_merge_apply`) по `notes_baseline` и `sections_baseline`, сценарии `run_start_sync`, `run_pull`, `run_push`. *Запрещён импорт `tkinter`.*
*   **`gdrive_oauth.py` (Уровень L2):** поток OAuth 2.0 PKCE (S256) для Google Drive с поднятием одноразового `http.server` на `127.0.0.1` и автообновлением `access_token`. *Запрещён импорт `tkinter`.*
*   **`e2e_crypto.py` (Уровень L2):** сквозное шифрование формата `NPPK1` (Encrypt-then-MAC: `магия(5) | salt(16) | nonce(16) | шифротекст | tag(32)`), совместимое с `javax.crypto` на Android 11. *Запрещён импорт `tkinter`.*
*   **`localization.py` (Уровень L2):** `LocalizationManager`, автоопределение языка ОС (`GetUserDefaultUILanguage`), встроенные словари `ru`/`en`, автодополнение ключей при обновлении, диалог восстановления повреждённого `localization.json`. *Запрещён импорт `dialogs.py` и точки входа.*
*   **`win_integration.py` (Уровень L1):** интеграция с Windows 10 (`ctypes`, `winreg`): трей (`Shell_NotifyIconW` с 64-bit указателями), Single Instance (`CreateMutexW` + `CreateEventW`), автозапуск в реестре, `clamp_window_to_monitors()`.
*   **`dialogs.py` (Уровень UI):** все модальные окна на `Toplevel` (`ask_name`, `ask_delete`, `ask_summary`, `ask_conflict`, `ask_delete_conflict`, `connect_dialog`, `first_run_wizard`, `e2e_setup_dialog`, `e2e_unlock_dialog`, `import_notes_dialog`, `show_message`, `ask_confirm`). Не импортирует класс `NotesApp`; получает палитру, данные и коллбэки через аргументы.
*   **`importer.py` (Уровень L2, v60 — опциональный):** импорт заметок из Evernote (`.enex`, XML/ENML через `xml.etree.ElementTree` + `html.parser`) и простых файлов `.txt`/`.md` (UTF-8 с fallback на cp1251). Публичные функции `parse_import_file()` и `merge_imported_notes()`; строго стандартная библиотека, импорт `tkinter` запрещён.
*   **`note_app_v60.py` (Уровень UI, точка входа):** главный класс `NotesApp`, 3-колоночный интерфейс (`ttk` на базе единого стиля `clam`), стек Undo/Redo (глубина 200), глобальный поиск, дебаунсеры, обработка очереди событий от фоновых потоков.

---

## 3. Хранение данных (`DATA_DIR`)

По умолчанию `DATA_DIR = %LOCALAPPDATA%\NotesPPK`. При наличии `portable.flag` рядом с программой — `DATA_DIR = BASE_DIR`.

*   `notes_data.json` — база заметок (`[{"name", "modified", "notes": [{"title", "text", "modified", "edit_sessions"}]}]`).
*   `app_settings.json` — настройки UI, тема, язык, геометрия окна, выбранный облачный провайдер.
*   `notes_sync.json` / `notes_sync_gdrive.json` — раздельные состояния синхронизации (`notes_baseline`, `sections_baseline`, `remote_etag`).
*   `yd_token.json`, `gdrive_token.json`, `e2e_key.json` — секреты, зашифрованные Windows DPAPI (`DPAPI1:...`).
*   `localization.json` — словари интерфейса (встроенные + пользовательские).

---

## 4. Правила при добавлении нового кода

1.  **Новая бизнес-логика / парсеры / импорт (например, импорт из Evernote):** выносить в отдельный модуль уровня `L1/L2` без импорта `tkinter`, чтобы его можно было покрыть CLI-тестами.
2.  **Новые строки интерфейса:** обязательно добавлять сразу в оба встроенных словаря (`ru` и `en`) в `localization.py`.
3.  **Новая версия точки входа:** переименовывать через `git mv note_app_vNN.py note_app_vMM.py` с обновлением `APP_VERSION` в `config.py` и `NotesPPK.spec`.
